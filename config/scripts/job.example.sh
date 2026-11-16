#!/bin/bash
# job.example.sh: setup copies this to scripts/job.sh and fills in the four functions.
#
#   job.sh NAME OUTDIR [OPTION...] -- COMMAND...
#
# Runs one stage's COMMAND as a job of this machine's scheduler and waits for it, inside a run.py
# stage. OPTIONs go to submit_job untouched; OUTDIR (usually "$RUN/job") is where collect_job
# writes. The functions see RESOURCE and WORK from run.py, plus NAME, OUT, OPTIONS, COMMAND, JOB.
#
# The flow at the bottom is the same for every scheduler:
#   - one job per stage: the id is kept in $WORK/NAME.jobid, and a rerun of the stage waits on a
#     job that is still pending or running instead of submitting another;
#   - terminating the stage (spec timeout, runner killed) cancels the job;
#   - a poll without an answer is asked again, only "ended" ends the wait;
#   - the exit status is collect_job's.
set -euo pipefail
NAME=$1 OUT=$2
shift 2
OPTIONS=()
while (($#)) && [[ $1 != -- ]]; do
  OPTIONS+=("$1")
  shift
done
(($# > 1)) || { echo "job.sh: no command after --" >&2; exit 2; }
shift
COMMAND=("$@")
: "${RESOURCE:?RESOURCE unset (run.py sets it)}" "${WORK:?WORK unset (run.py sets it)}"

fail_unimplemented() {
  echo "job.sh: ${FUNCNAME[1]} is not implemented for this machine" >&2
  return 2
}

# Submit COMMAND with OPTIONS as a job of $RESOURCE and print its id, and nothing else, on stdout.
# Name the job so that list_resource_users in hooks.py can tell it from other people's.
# Slurm: sbatch --parsable <batch script that ends in COMMAND>; the id is the part before ";".
submit_job() { fail_unimplemented; }

# Print a word while job $JOB is pending or running and nothing once it ended. Return non-zero
# when the scheduler gave no answer, so that a dropped connection does not read as "ended".
# Slurm: squeue -h -j "$JOB" -o %T; a failure with "Invalid job id" also means ended.
print_job_state() { fail_unimplemented; }

# Slurm: scancel "$JOB".
cancel_job() { fail_unimplemented; }

# Copy the job's log into "$OUT" and return 0 only when the job succeeded.
# Slurm: the log is the batch script's -o file; state and exit code come from
# sacct -j "$JOB" -X -n -P -o State,ExitCode, or scontrol show job -o "$JOB" without accounting.
collect_job() { fail_unimplemented; }

STATE=$WORK/$NAME.jobid # the job id, then the request it was submitted with
REQUEST=$(printf '%q ' "${OPTIONS[@]}" -- "${COMMAND[@]}")
mkdir -p "$OUT"

stop_job() {
  [[ -z $JOB ]] || { cancel_job && echo "job.sh: cancelled job $JOB" >&2; }
  exit 143
}

JOB=
trap stop_job TERM INT
if [[ -f $STATE ]]; then
  { read -r JOB; IFS= read -r submitted; } < "$STATE"
  state=$(print_job_state) || {
    echo "job.sh: no answer about job $JOB, not submitting again" >&2
    exit 1
  }
  [[ -n $state ]] || JOB=
fi
if [[ -n $JOB ]]; then
  echo "job.sh: resuming wait on job $JOB"
  [[ $submitted == "$REQUEST" ]] || echo "job.sh: job $JOB runs another command: $submitted" >&2
else
  id=$(submit_job) || { echo "job.sh: submit failed" >&2; exit 1; }
  JOB=$id
  printf '%s\n' "$JOB" "$REQUEST" > "$STATE"
  echo "job.sh: submitted job $JOB"
fi

while true; do
  if state=$(print_job_state); then
    [[ -n $state ]] || break
  else
    echo "job.sh: no answer about job $JOB, asking again" >&2
  fi
  sleep 60 &
  wait $!
done
trap - TERM INT

rm -f "$STATE"
collect_job
