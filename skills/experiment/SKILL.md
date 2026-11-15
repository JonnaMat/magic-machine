---
name: experiment
description: Author one declarative experiment and execute it verbatim: claim the resource, run the stages, collect artifacts, write metrics plus provenance, ingest into kiseki, and record keep/discard/crash. Use when a decision is ready to become a run, or when dispatching/executing an experiment.
---

# Experiment

One experiment answers one question. If you cannot write the result that would change your mind,
do not create it.

## Author the spec

`~/research/<project>/experiments/EXP-001.yaml`:

```yaml
schema: 1
id: EXP-001
project: quant-awq
hypothesis: H-003
question: Does 4-bit AWQ keep encoder p50 latency under 18 ms on Thor?
kind: benchmark                 # benchmark | training | export | analysis | system
resource: thor-1                # a name from env.toml
parents: [EXP-000]              # optional lineage
expect: {metric: gpu_compute_ms.p50, relation: "<=", value: 18.0}

# Optional kill switch for a hung command, not a budget.
# timeout: 45m
stages:
  - name: build
    run: |
      cd ~/src/trt-bench && ./build.sh --config ptv3 --precision int4_awq --out "$RUN/build"
    artifacts: ["build/build.log"]
  - name: bench
    run: |
      cd ~/src/trt-bench && ./bench.sh --config ptv3 --level opt --engine "$RUN"/build/*.engine --out "$RUN/bench"
    artifacts: ["bench/bench.log", "bench/*.times.json"]
    metrics: |
      python3 - <<'PY'
      import json, glob, statistics
      rows = json.load(open(sorted(glob.glob("bench/*.times.json"))[-1]))
      print(json.dumps({"gpu_compute_ms.p50": statistics.median(r["computeMs"] for r in rows)}))
      PY
```

The command lines above are shaped like the real ones; the real ones come from `adapters/<tool>.md`.
A stage may reference only `$RUN`, `$EXP`, `$RESOURCE`, `$ATTEMPT` — the executor exports those.

Rules:

- **Literal commands.** No placeholders, no "adapt as needed". The executor runs them verbatim.
- **`metrics` prints one JSON object of scalar numbers.** It runs after the stage succeeds, with the
  run directory as its working directory, so it can read what the stage left under `$RUN`. Keys
  use dots: `latency_ms.p50`, `map`, `peak_vram_gb`.
- **`artifacts` are globs** that must resolve to at least one file after the stage, or the stage
  failed. Small files only: engines, checkpoints and datasets stay where they are and are referenced
  by path and hash in the note.
- **`expect` is required for anything called an experiment.** Relation is one of `< <= > >= == !=`.
  A run without it (baseline, canary, diagnostic) cannot produce a verdict.
- **`hypothesis:` names the statement this tests.** Omit it only for a baseline or a canary. A spec
  that tests nothing in particular is a way of avoiding a decision.
- One spec = one attempt history. If the design changes, write `EXP-002` with `parents: [EXP-001]`.

## Execute (executor)

Work in this order. Do not improvise commands; if a command is wrong, stop and report it.

```bash
ROOT=~/research/<project>                  # env.toml: paths.projects
STATE="${RO_PROJECTS:-$HOME/research}/.state/resources"
EXP=EXP-001
RESOURCE=thor-1
ATTEMPT=a01
STAMP=$(date +%Y-%m-%dT%H-%M)
RUN="$ROOT/runs/${STAMP}-${EXP}-${ATTEMPT}"
export RUN EXP RESOURCE ATTEMPT            # the only variables a stage command may use

# 1. claim the resource (atomic; fails loudly if busy)
mkdir -p "$STATE"
if ! mkdir "$STATE/$RESOURCE" 2>/dev/null; then
  echo "BUSY: $RESOURCE held by $(cat "$STATE/$RESOURCE/holder" 2>/dev/null)"; exit 3
fi
printf 'exp=%s run=%s host=%s pid=%s at=%s\n' "$EXP" "$RUN" "$(hostname)" "$$" "$(date -Is)" \
  > "$STATE/$RESOURCE/holder"

# 2. claim the run directory (mkdir is the lock)
mkdir "$RUN" || { echo "RUN EXISTS: $RUN"; rmdir "$STATE/$RESOURCE"; exit 4; }
```

3. Write `status.json` before the first stage, state `running`, `attempt: a01`. It is the only
   progress signal anyone else can see, so keep it exact:

```json
{
  "experiment": "EXP-001", "attempt": "a01", "project": "my-project",
  "resource": "thor-1", "run": "/abs/path/to/runs/<stamp>-EXP-001-a01",
  "state": "running", "stage": "build", "stage_index": 1, "stages_total": 2,
  "started": "2026-11-16T03:12:10+01:00", "updated": "2026-11-16T03:12:10+01:00",
  "exit": null, "metrics": null, "kiseki": null, "failure": null, "note": ""
}
```

   `state` is one of `running | done | failed`; `metrics` holds the parsed object once step 5 runs;
   `kiseki` holds the id from step 8. `scripts/status.sh` reads exactly these keys and tolerates
   nothing else — no other file is consulted to answer "what is running".
4. For each stage in order: write the stage name into `status.json`, run the command with output to
   `$RUN/log`, from the run directory. If the spec sets `timeout`, wrap the command
   (`timeout <timeout> sh -c '<command>'`; exit 124 = killed). On failure: `state: failed`, keep the
   log, release the claim, stop.
5. Run `metrics` with `$RUN` as the working directory, save stdout to `$RUN/metrics.json`, verify it
   parses as a JSON object of numbers.
6. `scripts/provenance.sh "$RUN" <repos from provenance.repos>` writes `$RUN/provenance.json`.
7. Check every `artifacts` glob resolves to at least one file. An empty glob is a failed stage, even
   if the command exited 0. Leave the files where the stage wrote them (under `$RUN`).
8. Ingest into kiseki (skip if `env.toml: kiseki.enabled` is false):

```bash
tool=trt-bench                     # from the adapter/tool that produced the run
name="$(basename "$ROOT")_${EXP}_$(basename "$RUN" | cut -c1-16)"
parent="$(mktemp -d)"; stage="$parent/$name"; mkdir -p "$stage"
cp -R "$RUN"/. "$stage"/           # run dir is small by construction
cat > "$stage/kiseki.json" <<EOF
{"schema": 1, "tool": "$tool", "kind": "benchmark", "status": "ok",
 "started": "$(date -Is)", "ended": "$(date -Is)", "command": "see $RUN",
 "params": {"experiment": "$EXP", "project": "<project>"},
 "metrics": $(cat "$RUN/metrics.json"),
 "tags": ["<project>", "$EXP"],
 "notes": "see $RUN"}
EOF
kiseki ingest "$parent" --keep     # prints <tool>/<stamp>
rm -rf "$parent"
```

9. Write `status.json` state `done`, `exit: 0`, `kiseki: "<id>"`, `updated`.
10. Release the resource: `rm -rf "$STATE/$RESOURCE"`.
11. Report: run path, stage exit codes, metrics, kiseki id, provenance gaps. **No interpretation.**

`status.json` is the only progress signal the orchestrator and watcher read. Update it at every
stage boundary and before any long command. If you cannot update it, you are not running.

## Record (orchestrator, after verification)

Append to `results.tsv` — never rewrite, one row per run:

```
2026-11-16T03:12  EXP-001  thor-1  gpu_compute_ms.p50=17.8  21.3  -16%  supported  keep  trt-bench/2026-11-16T031200  AWQ 4-bit, opt level
```

`status` is `keep`, `discard` or `crash`. `verdict` is `supported`, `refuted` or `inconclusive`; a
run whose spec had no `expect` (baseline, canary, diagnostic) is `no-verdict` and is not a finding.

Then one entry in `findings.md`, labelled (`FACT` / `OBSERVATION` / `INTERPRETATION` / `HYPOTHESIS`),
with the run id. Update the hypothesis status.

## Keep / discard / crash

- **Code experiments** run in a worktree or branch at a pinned commit. Keep = commit the change with
  the metric in the message. Discard = revert to the baseline commit. Never leave the tree
  ambiguous between runs.
- **Configuration experiments** (precision, graph flags, pruning ratios) need no git state; the spec
  plus provenance is the state.
- **Crash:** fix only obvious breakage (typo, missing import) and rerun once. A design that cannot
  run is a `crash` row and a note; do not nurse it for hours.

## Retry and failure triage

- Transient (OOM flake, node failure, ssh drop, device reboot): retry once, new run directory
  (`-a02`), same spec.
- Repeatable (wrong command, missing dependency, bad config): **do not retry**. Report the failing
  line and the last 30 log lines to the orchestrator; the spec or the environment needs a change.
- Timeout: killed at `timeout` → `state: failed`, exit 124, no metrics. Report it as such.
- Never quietly relax a limit, change a parameter, or run "just one more" variant. That is a new
  experiment and the orchestrator's decision.
