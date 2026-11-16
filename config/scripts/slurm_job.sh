#!/bin/bash
# slurm_job.sh NAME GPUS TIME WORKDIR OUTDIR -- COMMAND...
#
# Run one stage's COMMAND as a Slurm batch job and wait for it, from inside a run.py stage.
#
#   NAME     short job name; the Slurm job is named ro.$RESOURCE.NAME
#   GPUS     GPU count; 0 requests none. The resource's gpu_flag and sbatch_cpu (below) say which
#            sbatch flags either case becomes.
#            Pin nothing here: a node or GPU type belongs in the resource's sbatch flags, if anywhere.
#   TIME     Slurm time limit (e.g. 2-00:00:00)
#   WORKDIR  directory on the cluster the job runs in (a checkout)
#   OUTDIR   local directory for job.sbatch, slurm.log and job.json (usually "$RUN/job")
#   COMMAND  argv, quoted once with printf %q into the batch script and never re-expanded, so
#            Hydra interpolations like '${data_root_path}' reach the program literally.
#
# Taken from env.toml (RO_ENV, default ~/.config/research-orchestrator/env.toml) for $RESOURCE,
# which run.py exports:
#   resources.<RESOURCE>.host       -> hosts.<host>.ssh, the login node to ssh to; a host with
#                                      `local = true` is this machine, and nothing goes over ssh
#   resources.<RESOURCE>.partition  -> sbatch -p
#   resources.<RESOURCE>.jobs_dir   -> where batch scripts and logs live on the cluster; must be
#                                      on a filesystem the compute nodes share with the login node
#                                      (a per-node /home is not), so there is no default.
#                                      RO_SLURM_JOBS_DIR overrides it.
#   resources.<RESOURCE>.gpu_flag   -> the sbatch flag that requests GPUS, {gpus} being the count
#                                      (optional, default "--gres=gpu:{gpus}", which is untyped)
#   resources.<RESOURCE>.sbatch_cpu -> sbatch flags of a job with GPUS 0, a list (optional), for a
#                                      cluster that refuses such a job without --mem or
#                                      --cpus-per-task
#   resources.<RESOURCE>.sbatch     -> extra sbatch flags of every job, a list (optional)
#
# Behaviour:
#   - The job id is kept in $WORK/NAME.jobid: rerunning the stage (an a02 after the runner was
#     killed, or a resumable stage) waits on a job that is still pending or running instead of
#     submitting a second one. That job's batch script is kept in $WORK/NAME.sbatch: a rerun with
#     another command still waits, says so, and gets the script the job runs as job.sbatch.
#   - A poll the cluster does not answer (ssh down, controller busy) is asked again: only squeue
#     answering that the job left the queue ends the wait.
#   - The batch script runs under `bash -l` (the login PATH), logs the node and GPUs, then COMMAND.
#   - Terminating the stage (spec timeout, runner killed) cancels the job.
#   - State and exit code come from sacct, or from scontrol when the accounting database is
#     unreachable (scontrol keeps a finished job for MinJobAge, longer than the 60 s poll).
#   - Exit 0 only if the job ended COMPLETED with exit code 0:0.
#
# hooks.py can tell its slots apart by the job name: a resource is busy while one of the user's
# jobs named ro.<resource>.* is pending or running, e.g.
#   squeue -h -u $USER -t PENDING,RUNNING -o '%i %u %P %j' | awk 'index($4, "ro.<resource>.") == 1'
set -euo pipefail
NAME=$1 GPUS=$2 TIME=$3 WORKDIR=$4 OUT=$5
shift 5
[[ ${1:-} == -- ]] && shift
(($#)) || { echo "slurm_job.sh: no command" >&2; exit 2; }
: "${RESOURCE:?RESOURCE unset (run.py sets it)}" "${WORK:?WORK unset (run.py sets it)}"

read_env() {  # print ssh host (empty: local), partition, jobs_dir, then one sbatch flag per line
  python3 - "$RESOURCE" "$GPUS" <<'PY'
import os, sys
try:
    import tomllib
except ImportError:  # python < 3.11
    import tomli as tomllib
env = tomllib.load(open(os.path.expanduser(
    os.environ.get("RO_ENV") or "~/.config/research-orchestrator/env.toml"), "rb"))
res = env["resources"][sys.argv[1]]
host = env["hosts"][res["host"]]
print("" if host.get("local") else host["ssh"])
print(res.get("partition", ""))
print(res.get("jobs_dir", ""))
gpus = int(sys.argv[2])
if gpus:
    flags = [res.get("gpu_flag", "--gres=gpu:{gpus}").format(gpus=gpus)]
else:
    flags = res.get("sbatch_cpu", [])
for flag in flags + res.get("sbatch", []):
    print(flag)
PY
}
mapfile -t cfg < <(read_env)
((${#cfg[@]} >= 3)) || { echo "slurm_job.sh: cannot read resources.$RESOURCE from env.toml" >&2; exit 2; }
HOST=${cfg[0]} PARTITION=${cfg[1]} JOBS=${cfg[2]}
FLAGS=("${cfg[@]:3}")
if [[ -n $HOST ]]; then
  run_on_login() { ssh -o BatchMode=yes "$HOST" "$@"; }
else
  run_on_login() { bash -c "$*"; }
fi
LOGIN=${HOST:+$HOST:} # scp prefix of a path on the login node
JOBS=${RO_SLURM_JOBS_DIR:-$JOBS}
[[ $JOBS ]] || { echo "slurm_job.sh: set resources.$RESOURCE.jobs_dir in env.toml (a directory shared by login and compute nodes) or RO_SLURM_JOBS_DIR" >&2; exit 2; }
[[ $JOBS != "~"* && $WORKDIR != "~"* ]] || {
  echo "slurm_job.sh: write jobs_dir and WORKDIR without ~, nothing expands it on the cluster" >&2
  exit 2
}
JOBNAME=ro.$RESOURCE.$NAME
STATE=$WORK/$NAME.jobid
SUBMITTED=$WORK/$NAME.sbatch # the batch script of the job in $STATE
mkdir -p "$OUT"
{
  echo '#!/bin/bash -l'
  [[ -z $PARTITION ]] || echo "#SBATCH -p $PARTITION"
  echo "#SBATCH -t $TIME"
  echo "#SBATCH -J $JOBNAME"
  echo "#SBATCH -o $JOBS/$JOBNAME-%j.log"
  for flag in "${FLAGS[@]}"; do echo "#SBATCH $flag"; done
  echo 'set -euo pipefail'
  echo "cd $(printf %q "$WORKDIR")"
  echo 'echo "job $SLURM_JOB_ID node ${SLURMD_NODENAME:-$(hostname)} gpus ${CUDA_VISIBLE_DEVICES:-none}"'
  echo 'command -v nvidia-smi > /dev/null && nvidia-smi --query-gpu=index,name,memory.total --format=csv,noheader || true'
  printf '%q ' "$@"
  echo
} > "$OUT/job.sbatch"

# Print the job's squeue state, nothing once it left the queue; fail when there was no answer.
print_queue_state() {
  local state
  if state=$(run_on_login "squeue -h -j $1 -o %T" 2> "$OUT/squeue.err"); then
    echo "$state"
  else
    grep -q "Invalid job id" "$OUT/squeue.err" # a finished job the controller has dropped
  fi
}

cancel_job() {
  if [[ $JOB =~ ^[0-9]+$ ]]; then
    run_on_login scancel "$JOB" && echo "slurm_job.sh: cancelled $JOB" >&2
  fi
  exit 143
}

JOB=
trap cancel_job TERM INT
if [[ -f $STATE ]]; then
  JOB=$(< "$STATE")
  state=$(print_queue_state "$JOB") || {
    echo "slurm_job.sh: no answer about job $JOB, not submitting again: $(< "$OUT/squeue.err")" >&2
    exit 1
  }
  [[ -n $state ]] || JOB=
fi
if [[ -n $JOB ]]; then
  echo "slurm_job.sh: resuming wait on job $JOB"
  if ! cmp -s "$OUT/job.sbatch" "$SUBMITTED"; then
    echo "slurm_job.sh: job $JOB was submitted with another command; job.sbatch is the one it runs" >&2
    cp "$SUBMITTED" "$OUT/job.sbatch"
  fi
else
  remote=$JOBS/$JOBNAME.$$.sbatch
  run_on_login "mkdir -p $(printf %q "$JOBS")"
  scp -q "$OUT/job.sbatch" "$LOGIN$remote"
  JOB=$(run_on_login "sbatch --parsable $(printf %q "$remote")" 2> "$OUT/sbatch.err") || true
  JOB=${JOB%%;*}
  if [[ ! $JOB =~ ^[0-9]+$ ]]; then
    run_on_login "rm -f $(printf %q "$remote")" || true
    echo "slurm_job.sh: sbatch failed: $JOB $(< "$OUT/sbatch.err")" >&2
    exit 1
  fi
  run_on_login "mv $(printf %q "$remote") $(printf %q "$JOBS/$JOBNAME-$JOB.sbatch")"
  cp "$OUT/job.sbatch" "$SUBMITTED"
  echo "$JOB" > "$STATE"
  echo "slurm_job.sh: submitted job $JOB ($JOBNAME, $GPUS GPU, $TIME)"
fi

while true; do
  if state=$(print_queue_state "$JOB"); then
    [[ -n $state ]] || break
  else
    echo "slurm_job.sh: no answer about job $JOB, asking again: $(< "$OUT/squeue.err")" >&2
  fi
  sleep 60 &
  wait $!
done
trap - TERM INT

scp -q "$LOGIN$JOBS/$JOBNAME-$JOB.log" "$OUT/slurm.log" \
  || echo "slurm_job.sh: could not fetch $JOBS/$JOBNAME-$JOB.log" >&2
acct=$(run_on_login "sacct -j $JOB -X -n -P -o State,ExitCode,Elapsed" 2> /dev/null || true)
[[ -n $acct ]] || acct=$(run_on_login "scontrol show job -o $JOB" 2> /dev/null \
  | sed -nE 's/.*JobState=([^ ]+).* ExitCode=([^ ]+).* RunTime=([^ ]+).*/\1|\2|\3/p' || true)
IFS='|' read -r st ex el <<< "$acct" || true
printf '{"job": %s, "state": "%s", "exit": "%s", "elapsed": "%s", "log": "%s"}\n' \
  "$JOB" "${st:-UNKNOWN}" "${ex:-}" "${el:-}" "$JOBS/$JOBNAME-$JOB.log" > "$OUT/job.json"
cat "$OUT/job.json"
rm -f "$STATE" "$SUBMITTED"
[[ ${st:-} == COMPLETED && ${ex:-} == 0:0 ]]
