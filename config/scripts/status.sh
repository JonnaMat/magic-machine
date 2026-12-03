#!/bin/sh
# Fleet status: one row per run, plus resource claims. Read-only.
#
#   status.sh             the table
#   status.sh --json      the same as JSON
#   status.sh --only DIR  only the runs of DIR, a project directory or one run directory
#   status.sh --wait      block until a listed run changes state or stalls, then print the table
#
# STATE marks: `running*` lost its runner, `done!` has no metrics, `done(G)` broke a guard of its
# spec (a check with role guard that does not hold), `done(R)` shared its resource with another
# user during the stages (a resource check that does not hold).
#
# Runs come from kiseki (`kiseki ls tool=magic-machine kind=experiment`); projects and
# claims from $MM_PROJECTS (default ~/research). Needs python3 and kiseki on PATH.

set -eu

PROJECTS="${MM_PROJECTS:-$HOME/research}"

if [ "${1:-}" = "--wait" ]; then
    shift
    list_states() {
        sh "$0" "$@" --json | python3 -c '
import json, sys
fleet = json.load(sys.stdin)
for run in fleet["runs"]:
    print(run["run"], run["state"], run["stalled"])
for claim in fleet["claims"]:
    print(claim["resource"], claim["stale"])
'
    }
    first=$(list_states "$@")
    while [ "$(list_states "$@")" = "$first" ] && printf '%s\n' "$first" | grep -q ' running False$'; do
        sleep 30
    done
fi

exec python3 - "$PROJECTS" "$@" <<'PY'
import datetime, glob, json, os, re, socket, subprocess, sys

try:
    import tomllib          # python >= 3.11
except ImportError:
    tomllib = None

root = os.path.expanduser(sys.argv[1])
argv = sys.argv[2:]
as_json = "--json" in argv
only = os.path.realpath(argv[argv.index("--only") + 1]) if "--only" in argv else None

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

def read_command(pid):
    try:
        with open("/proc/%s/cmdline" % pid, "rb") as fh:
            return fh.read()
    except OSError:
        return b""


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
        pid_checkable = (bool(fields.get("pid")) and fields.get("host") == host
                         and os.path.isdir("/proc"))
        # dead: the runner exited, or its pid now belongs to another program
        pid_dead = pid_checkable and b"run.py" not in read_command(fields["pid"])
        claims.append({
            "resource": os.path.basename(path),
            "holder": holder,
            "fields": fields,
            "age_s": None if secs is None else int(secs),
            "age": human(secs),
            # a live runner keeps its claim however long it runs (a Slurm job may queue for days)
            "stale": pid_dead or (not pid_checkable and secs is not None and secs > 12 * 3600),
            "pid_dead": pid_dead,
        })

names = {os.path.basename(p["dir"]): p["name"] for p in projects}
# a runner holds its resource's claim until it has written the final state
holders = {c["resource"]: c["fields"].get("run") for c in claims if not c["pid_dead"]}
listed = subprocess.run(
    ["kiseki", "ls", "tool=magic-machine", "kind=experiment", "--json",
     "--limit", "1000000"],
    capture_output=True, text=True)
if listed.returncode:
    sys.exit(listed.stderr)
for row in json.loads(listed.stdout):
    params = row["params"]
    resource = params.get("resource")
    state = "done" if row["status"] == "ok" else row["status"]
    secs = age_of(row["ended"] or row["started"])
    alive = resource in holders and holders[resource] in (None, row["raw"])
    try:
        with open(os.path.join(row["raw"], "kiseki.json")) as record:
            checks = json.load(record).get("checks") or []
    except (OSError, ValueError):
        checks = []
    broken = [c["metric"] for c in checks if c.get("role") == "guard" and c.get("holds") is False]
    shared = any(c.get("role") == "resource" and c.get("holds") is False for c in checks)
    runs.append({
        "project": names.get(params.get("project"), params.get("project")),
        "experiment": params.get("experiment"),
        "attempt": params.get("attempt"),
        "resource": resource,
        "state": state,
        "stage": params.get("stage"),
        "age_s": None if secs is None else int(secs),
        "age": human(secs),
        "metrics": row["metrics"],
        "kiseki": row["id"],
        "run": row["raw"],
        "stalled": state == "running" and not alive,
        "missing_metrics": state == "done" and not row["metrics"],
        "guards_broken": broken if state == "done" else [],
        "resource_shared": state == "done" and shared,
    })

if only:
    project = next((p["name"] for p in projects if os.path.realpath(p["dir"]) == only), None)
    runs = [r for r in runs if r["project"] == project or os.path.realpath(r["run"]) == only]
    kept = {r["run"] for r in runs}
    claims = [c for c in claims if c["fields"].get("run") in kept]
    projects = [p for p in projects
                if p["name"] in {r["project"] for r in runs} or os.path.realpath(p["dir"]) == only]
runs.sort(key=lambda r: r["age_s"] if r["age_s"] is not None else -1)
totals = {
    "projects": len(projects),
    "running": sum(1 for r in runs if r["state"] == "running"),
    "done": sum(1 for r in runs if r["state"] == "done"),
    "failed": sum(1 for r in runs if r["state"] == "failed"),
    "abandoned": sum(1 for r in runs if r["state"] == "abandoned"),
    "stalled": sum(1 for r in runs if r["stalled"]),
    "guards_broken": sum(1 for r in runs if r["guards_broken"]),
    "claims": len(claims),
}

if as_json:
    json.dump({
        "generated": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "root": root,
        "projects": projects,
        "runs": runs,
        "claims": claims,
        "totals": totals,
    }, sys.stdout, indent=2)
    sys.stdout.write("\n")
    raise SystemExit(0)

print("root: %s   generated: %s" % (root, now.strftime("%Y-%m-%dT%H:%M:%SZ")))
print("")

if not projects and not only:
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
        state = (r["state"] + ("*" if r["stalled"] else "") + ("!" if r["missing_metrics"] else "")
                 + ("(G)" if r["guards_broken"] else "") + ("(R)" if r["resource_shared"] else ""))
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
print("running=%d done=%d failed=%d abandoned=%d stalled=%d guards_broken=%d claims=%d" % (
    totals["running"], totals["done"], totals["failed"], totals["abandoned"], totals["stalled"],
    totals["guards_broken"], totals["claims"]))
PY
