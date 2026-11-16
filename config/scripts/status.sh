#!/bin/sh
# Fleet status: one row per run, plus resource claims. Read-only.
#
#   status.sh                 human table
#   status.sh --json          machine-readable (what a watcher reads)
#   status.sh --stale-min 45  minutes after which a running run is "stalled"
#   status.sh --wait          block until a run changes state or stalls, then print the table
#   status.sh --run DIR       only the run in DIR (repeatable); with --wait, wait for it alone
#   status.sh --project NAME  only that project's runs (repeatable); with --wait, likewise
#
# Reads $RO_PROJECTS (default ~/research). No dependencies beyond python3.

set -eu

PROJECTS="${RO_PROJECTS:-$HOME/research}"

if [ "${1:-}" = "--wait" ]; then
    shift
    list_states() {
        sh "$0" "$@" --json | python3 -c '
import json, sys
fleet = json.load(sys.stdin)
listed = {run["run"] for run in fleet["runs"]}
for run in fleet["runs"]:
    print(run["run"], run["state"], run["stalled"])
for claim in fleet["claims"]:
    if not fleet["filtered"] or claim["fields"].get("run") in listed:
        print(claim["resource"], claim["stale"])
'
    }
    sh "$0" "$@" --json > /dev/null
    first=$(list_states "$@")
    while [ "$(list_states "$@")" = "$first" ] && printf '%s\n' "$first" | grep -q ' running False$'; do
        sleep 30
    done
fi

exec python3 - "$PROJECTS" "$@" <<'PY'
import datetime, glob, json, os, re, socket, sys

try:
    import tomllib          # python >= 3.11
except ImportError:
    tomllib = None

root = os.path.expanduser(sys.argv[1])
argv = sys.argv[2:]
as_json = "--json" in argv
stale_min = 45
if "--stale-min" in argv:
    stale_min = int(argv[argv.index("--stale-min") + 1])


def read_values(flag):
    return [value for name, value in zip(argv, argv[1:]) if name == flag]


only_projects = read_values("--project")
only_runs = {os.path.realpath(os.path.expanduser(path)) for path in read_values("--run")}

UTC = datetime.timezone.utc
now = datetime.datetime.now(UTC)


def parse_ts(value):
    if not value:
        return None
    try:
        d = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def age_of(ts):
    d = parse_ts(ts)
    return None if d is None else (now - d).total_seconds()


def human(sec):
    if sec is None:
        return "-"
    sec = max(int(sec), 0)
    if sec < 90:
        return "%ds" % sec
    if sec < 5400:
        return "%dm" % (sec // 60)
    if sec < 172800:
        return "%.1fh" % (sec / 3600)
    return "%dd" % (sec // 86400)


projects, runs, claims = [], [], []

if os.path.isdir(root):
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name)
        if name.startswith(".") or not os.path.isdir(path):
            continue
        spec = os.path.join(path, "project.toml")
        if not os.path.isfile(spec):
            continue
        try:
            with open(spec, "rb") as fh:
                meta = tomllib.load(fh) if tomllib else {}
        except (OSError, ValueError):
            meta = {}
        metric = (meta.get("metric") or [{}])[0]
        declared = meta.get("name") or name
        projects.append({
            "name": declared,
            "dir": path,
            "metric": metric.get("name"),
            "target": metric.get("target"),
            "baseline": metric.get("baseline"),
        })

        for status_path in glob.glob(os.path.join(path, "runs", "*", "status.json")):
            try:
                data = json.load(open(status_path, encoding="utf-8"))
            except (OSError, ValueError):
                data = {"state": "unreadable"}
            run_dir = os.path.dirname(status_path)
            base = os.path.basename(run_dir)
            found = re.search(r"(EXP-[A-Za-z0-9]+)", base)
            secs = age_of(data.get("updated") or data.get("started"))
            state = data.get("state", "?")
            metrics = data.get("metrics") or {}
            if not isinstance(metrics, dict):
                metrics = {}
            runs.append({
                "project": declared,
                "experiment": data.get("experiment") or (found.group(1) if found else "?"),
                "attempt": data.get("attempt"),
                "resource": data.get("resource"),
                "state": state,
                "stage": data.get("stage"),
                "age_s": None if secs is None else int(secs),
                "age": human(secs),
                "metrics": metrics,
                "kiseki": data.get("kiseki"),
                "run": data.get("run") or run_dir,
                "stalled": state == "running" and secs is not None and secs > stale_min * 60,
                "missing_metrics": state == "done" and not metrics,
            })

claims_dir = os.path.join(root, ".state", "resources")
if os.path.isdir(claims_dir):
    host = socket.gethostname()
    for path in sorted(glob.glob(os.path.join(claims_dir, "*"))):
        if not os.path.isdir(path):
            continue
        holder_path = os.path.join(path, "holder")
        holder = open(holder_path, encoding="utf-8", errors="replace").read().strip() if os.path.isfile(holder_path) else ""
        fields = dict(re.findall(r"(\w+)=(\S+)", holder))
        secs = age_of(datetime.datetime.fromtimestamp(os.path.getmtime(path), UTC).isoformat())
        pid_dead = (bool(fields.get("pid")) and fields.get("host") == host
                    and os.path.isdir("/proc") and not os.path.exists("/proc/" + str(fields["pid"])))
        claims.append({
            "resource": os.path.basename(path),
            "holder": holder,
            "fields": fields,
            "age_s": None if secs is None else int(secs),
            "age": human(secs),
            "stale": pid_dead or (secs is not None and secs > 12 * 3600),
        })

if only_projects:
    runs = [r for r in runs if r["project"] in only_projects]
if only_runs:
    unknown = only_runs - {os.path.realpath(r["run"]) for r in runs}
    if unknown:
        sys.exit("no run in %s" % ", ".join(sorted(unknown)))
    runs = [r for r in runs if os.path.realpath(r["run"]) in only_runs]

runs.sort(key=lambda r: r["age_s"] if r["age_s"] is not None else -1)
totals = {
    "projects": len(projects),
    "running": sum(1 for r in runs if r["state"] == "running"),
    "done": sum(1 for r in runs if r["state"] == "done"),
    "failed": sum(1 for r in runs if r["state"] == "failed"),
    "abandoned": sum(1 for r in runs if r["state"] == "abandoned"),
    "stalled": sum(1 for r in runs if r["stalled"]),
    "claims": len(claims),
}

if as_json:
    json.dump({
        "generated": now.isoformat(timespec="seconds"),
        "root": root,
        "filtered": bool(only_projects or only_runs),
        "projects": projects,
        "runs": runs,
        "claims": claims,
        "totals": totals,
    }, sys.stdout, indent=2)
    sys.stdout.write("\n")
    raise SystemExit(0)

print("root: %s   generated: %s" % (root, now.astimezone().isoformat(timespec="seconds")))
print("")

if not projects:
    print("no projects under %s (create one: cp -r templates/project %s/<name>)" % (root, root))
else:
    header = "%-20s %-9s %-9s %-9s %-7s %-10s %-28s %-8s" % (
        "PROJECT", "EXP", "RESOURCE", "STATE", "AGE", "STAGE", "METRIC", "KISEKI")
    print(header)
    print("-" * len(header))
    for r in runs:
        proj = next((p for p in projects if p["name"] == r["project"]), None)
        key = proj["metric"] if proj and proj["metric"] else None
        if r["metrics"] and key in r["metrics"]:
            metric = "%s=%s" % (key, r["metrics"][key])
        elif r["metrics"]:
            k = sorted(r["metrics"])[0]
            metric = "%s=%s" % (k, r["metrics"][k])
        else:
            metric = "-"
        state = r["state"] + ("*" if r["stalled"] else "") + ("!" if r["missing_metrics"] else "")
        print("%-20s %-9s %-9s %-9s %-7s %-10s %-28s %s" % (
            r["project"][:20], (r["experiment"] or "?")[:9], (r["resource"] or "?")[:9],
            state[:9], r["age"], (r["stage"] or "-")[:10], metric, r["kiseki"] or "-"))
    if not runs:
        print("(no runs yet)")

    print("")
    for p in projects:
        print("project %-18s metric=%-18s target=%s baseline=%s" % (
            p["name"][:18], p["metric"] or "-", p["target"] or "-", p["baseline"] or "-"))

print("")
if claims:
    for c in claims:
        print("claim %-10s %-6s %s%s" % (c["resource"], c["age"], c["holder"] or "(no holder)", "  STALE" if c["stale"] else ""))
else:
    print("claims: none")

print("")
print("running=%d done=%d failed=%d abandoned=%d stalled=%d claims=%d" % (
    totals["running"], totals["done"], totals["failed"], totals["abandoned"], totals["stalled"],
    totals["claims"]))
PY
