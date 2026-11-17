#!/bin/sh
# Write <run-dir>/provenance.json: host, versions, git state per repo, a hash per given file
# and per file of a given directory that is not a repo.
#
#   provenance.sh <run-dir> [repo-or-file ...]
#
# Read-only with respect to the repos; writes exactly one file. Skips whatever it cannot find.

set -eu

if [ "$#" -lt 1 ]; then
    echo "usage: $0 <run-dir> [repo-or-file ...]" >&2
    exit 2
fi

exec python3 - "$@" <<'PY'
import hashlib, json, os, platform, subprocess, sys

run_dir = os.path.abspath(os.path.expanduser(sys.argv[1]))
targets = [os.path.expanduser(p) for p in sys.argv[2:]]

if not os.path.isdir(run_dir):
    sys.exit("no such run directory: %s" % run_dir)


def sh(*cmd):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def git(path):
    top = sh("git", "-C", path, "rev-parse", "--show-toplevel")
    if not top:
        return None
    porcelain = sh("git", "-C", path, "status", "--porcelain", "--untracked-files=no") or ""
    return {
        "root": top,
        "commit": sh("git", "-C", path, "rev-parse", "HEAD"),
        "branch": sh("git", "-C", path, "rev-parse", "--abbrev-ref", "HEAD"),
        "remote": sh("git", "-C", path, "config", "--get", "remote.origin.url"),
        "dirty": bool(porcelain.strip()),
        "dirty_files": porcelain.splitlines()[:25],
        "last_commit": sh("git", "-C", path, "log", "-1", "--format=%h %s"),
    }


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return {"sha256": h.hexdigest(), "bytes": os.path.getsize(path)}


repos, files = {}, {}


def record(path):
    try:
        files[path] = digest(path)
    except OSError as exc:
        files[path] = {"error": str(exc)}


for t in targets:
    if os.path.isdir(t):
        info = git(t)
        if info:
            repos[os.path.basename(info["root"])] = info
        else:
            for folder, _, names in sorted(os.walk(t)):
                for name in sorted(names):
                    record(os.path.join(folder, name))
    elif os.path.isfile(t):
        record(t)
    else:
        files[t] = {"error": "missing"}

env_keys = ["CUDA_VISIBLE_DEVICES", "CUDA_HOME", "TRT_VERSION", "TENSORRT_VERSION",
            "NVIDIA_VISIBLE_DEVICES", "SLURM_JOB_ID", "SLURM_PARTITION_NAME", "OMP_NUM_THREADS"]
env = {k: os.environ[k] for k in env_keys if k in os.environ}

gpu = sh("nvidia-smi", "--query-gpu=name,driver_version,memory.total",
         "--format=csv,noheader") if sh("which", "nvidia-smi") else None

payload = {
    "schema": 1,
    "generated": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
    "host": platform.node(),
    "user": os.environ.get("USER") or os.environ.get("USERNAME"),
    "kernel": platform.platform(),
    "machine": platform.machine(),
    "python": platform.python_version(),
    "cwd": os.getcwd(),
    "gpu": gpu.splitlines() if gpu else None,
    "env": env,
    "repos": repos,
    "files": files,
    "run_dir": run_dir,
}

out = os.path.join(run_dir, "provenance.json")
with open(out, "w", encoding="utf-8") as fh:
    json.dump(payload, fh, indent=2)
    fh.write("\n")

summary = ", ".join("%s@%s%s" % (k, (v.get("commit") or "?")[:8], "+dirty" if v.get("dirty") else "")
                    for k, v in repos.items()) or "no repos"
print("%s  host=%s  %s  %d file(s)" % (out, payload["host"], summary, len(files)))
PY
