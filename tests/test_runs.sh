#!/bin/bash
# End-to-end test of config/scripts/run.py and status.sh: six small experiments on a scratch
# projects root, their records in a scratch kiseki store. Nothing outside a temporary directory
# is written.
#
#   tests/test_runs.sh
#
# Needs kiseki on PATH and a python3 with PyYAML (or PYTHON="uv run --with pyyaml python").
# Takes about two minutes: status.sh --wait polls every 30 s and the runner reads a spec's
# progress after 60 s.
set -u
repo=$(cd "$(dirname "$0")/.." && pwd)
python=${PYTHON:-python3}
real_kiseki=$(command -v kiseki) || { echo "kiseki is not on PATH"; exit 2; }
scratch=$(mktemp -d)
trap 'pkill -f "[s]leep 297"; rm -rf "$scratch"' EXIT

mkdir -p "$scratch/bin" "$scratch/research/demo/experiments" "$scratch/config" "$scratch/store"
printf '#!/bin/sh\nexec %s --root %s "$@"\n' "$real_kiseki" "$scratch/store" > "$scratch/bin/kiseki"
chmod +x "$scratch/bin/kiseki"
export PATH="$scratch/bin:$PATH" RO_PROJECTS="$scratch/research" RO_ENV="$scratch/config/env.toml"
cat > "$scratch/config/hooks.py" << 'EOF'
def list_resource_users(resource):
    return []


def probe_resource(resource):
    return {"gpu": "scratch"}
EOF
printf 'name = "demo"\n' > "$scratch/research/demo/project.toml"

write_spec() {  # write_spec ID RESOURCE: the spec's other lines come on stdin
    { printf 'id: %s\nresource: %s\n' "$1" "$2"; cat; } > "$scratch/research/demo/experiments/$1.yaml"
}
write_spec EXP-001 gpu-a << 'EOF'
expect: {metric: latency_ms, relation: "<=", value: 18.0}
guards:
  - {metric: accuracy, relation: ">=", value: 0.9}
stages:
  - name: build
    run: sleep 2; echo built > out.txt
    artifacts: [out.txt]
  - name: bench
    run: sleep 2
    metrics: |
      echo '{"latency_ms": 17.5}'
EOF
write_spec EXP-002 gpu-b << 'EOF'
stages:
  - name: build
    run: exit 7
EOF
write_spec EXP-003 gpu-c << 'EOF'
stages:
  - name: train
    run: sleep 297
EOF
write_spec EXP-004 gpu-d << 'EOF'
smoke: echo smoke ran > smoke.txt
stages:
  - name: build
    run: sleep 1
EOF
write_spec EXP-005 gpu-e << 'EOF'
smoke: exit 5
stages:
  - name: build
    run: sleep 1
EOF
write_spec EXP-006 gpu-f << 'EOF'
progress:
  every: 1s
  run: |
    echo '{"loss": 9.5, "epoch": 2}'
  abandon_if:
    - {metric: loss, relation: ">", value: 5.0, from: {metric: epoch, value: 1}}
stages:
  - name: train
    run: sleep 200
EOF

failures=0
check() {  # check LABEL ACTUAL EXPECTED
    if [ "$2" = "$3" ]; then
        echo "ok    $1"
    else
        echo "FAIL  $1: got '$2', expected '$3'"
        failures=$((failures + 1))
    fi
}
launch() {  # launch ID [--smoke]: prints the run directory
    $python "$repo/config/scripts/run.py" "$scratch/research/demo/experiments/$1.yaml" "${@:2}"
}
status() { sh "$repo/config/scripts/status.sh" "$@"; }
show() {  # show ID EXPRESSION: a Python expression over `run`, the experiment's record in kiseki
    kiseki show "$(kiseki ls tool=research-orchestrator "param.experiment=$1" --json \
        | python3 -c 'import json, sys; print(json.load(sys.stdin)[0]["id"])')" \
        | python3 -c 'import json, sys; run = json.load(sys.stdin); print(eval(sys.argv[1]))' "$2"
}
read_fleet() {  # read_fleet EXPRESSION [status.sh options]: an expression over status.sh --json
    status --json "${@:2}" \
        | python3 -c 'import json, sys; fleet = json.load(sys.stdin); print(eval(sys.argv[1]))' "$1"
}
read_state() {  # read_state ID: the experiment's "state stalled" in status.sh
    read_fleet "' '.join(str(run[key]) for run in fleet['runs'] if run['experiment'] == '$1' for key in ('state', 'stalled'))"
}

run1=$(launch EXP-001); check "EXP-001 launches" $? 0
launch EXP-002 > /dev/null; check "EXP-002 launches" $? 0
run3=$(launch EXP-003); check "EXP-003 launches" $? 0
run4=$(launch EXP-004 --smoke); check "EXP-004 launches with --smoke" $? 0
launch EXP-005 --smoke > /dev/null; check "EXP-005 launches with --smoke" $? 0
run6=$(launch EXP-006); check "EXP-006 launches" $? 0
launch EXP-003 a02 > /dev/null; check "a held resource refuses a second launch" $? 3
sleep 3
check "a running run is listed, not stalled" "$(read_state EXP-003)" "running False"

status --wait --only "$run1" > /dev/null
check "--wait --only returns when that run is done" "$(read_state EXP-001)" "done False"
check "a finished run is ok in kiseki, with its metric" \
    "$(show EXP-001 'run["status"], run["metrics"]["latency_ms"]')" "('ok', 17.5)"
check "expect holds and the unmeasured guard is recorded" \
    "$(show EXP-001 '[(check["role"], check["holds"]) for check in run["checks"]]')" \
    "[('expect', True), ('guard', None)]"
check "a failing stage ends failed with the failure in notes" \
    "$(show EXP-002 'run["status"], run["params"]["stage"], run["notes"]')" \
    "('failed', 'build', 'stage build: exit 7')"
check "a passing smoke is followed by the stages" \
    "$(show EXP-004 'run["status"]') $(ls "$run4" | grep -c smoke.txt)" "ok 1"
check "a failing smoke ends the run at stage smoke" \
    "$(show EXP-005 'run["status"], run["params"]["stage"], run["notes"]')" \
    "('failed', 'smoke', 'smoke: exit 5')"
check "--only a project lists its six runs" \
    "$(read_fleet 'len(fleet["runs"])' --only "$scratch/research/demo")" 6
check "--only a run lists it and the claim it holds" \
    "$(read_fleet 'len(fleet["runs"]), [claim["resource"] for claim in fleet["claims"]]' --only "$run3")" \
    "(1, ['gpu-c'])"

touch -d "13 hours ago" "$scratch/research/.state/resources/gpu-c"
check "a claim older than 12 h does not stall a live run" "$(read_state EXP-003)" "running False"
kill -9 "$(sed -n 's/.*pid=\([0-9]*\).*/\1/p' "$scratch/research/.state/resources/gpu-c/holder")"
sleep 1
check "a run whose runner died is stalled" "$(read_state EXP-003)" "running True"

status --wait --only "$run6" > /dev/null
check "a progress rule abandons the run and keeps the reading" \
    "$(show EXP-006 'run["status"], run["notes"], run["metrics"]["progress.loss"]')" \
    "('abandoned', 'abandoned: loss = 9.5 > 5.0', 9.5)"
check "only the dead runner's claim is left" "$(ls "$scratch/research/.state/resources")" "gpu-c"

echo
if [ "$failures" -eq 0 ]; then echo "all passed"; else echo "$failures failed"; fi
exit "$failures"
