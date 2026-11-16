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
guards:                         # must also hold; usually the project's [[guard]] entries
  - {metric: gpu_compute_ms_min.p50, relation: "<=", value: 2.3}
provenance: {repos: [~/src/trt-bench]}   # git state recorded in provenance.json

# Optional kill switch for a hung command, not a budget.
# timeout: 45m

# For a stage measured in hours: what to watch while it runs, and the reading that ends it.
# progress:
#   every: 10m
#   run: python3 ~/src/<tool>/tools/last_eval.py "$WORK/train.log"   # {"step": 5000, "miou": 0.3}
#   abandon_if:
#     - {metric: miou, relation: "<", value: 0.35, from: {metric: step, value: 5000}}

# Training measured in hours or days: a chunked stage (see "Chunked training" below).
#  - name: train
#    run: |    # one bounded chunk, e.g. one Slurm job of 2000 steps that resumes from $WORK
#      ~/src/<tool>/train.sh --resume-from-latest "$WORK/ckpt" --until-step $((CHUNK * 2000))
#    chunks:
#      max: 20                                   # over all attempts
#      timeout: 3h                               # per chunk; over it is a crash, as any timeout
#      eval: python3 ~/src/<tool>/tools/quick_eval.py "$WORK/ckpt/last.ckpt"   # {"step": .., "miou": ..}
#      done_if: [{metric: step, relation: ">=", value: 40000}]
#      abandon_if:
#        - {metric: miou, relation: "<", value: 0.6, from: {metric: step, value: 6000}}

# The same pipeline at its smallest size; `run.py --smoke` runs it first, 5-minute limit.
smoke: |
  cd ~/src/trt-bench && ./bench.sh --config ptv3 --level min --out "$RUN/smoke"
stages:
  - name: build
    run: |
      cd ~/src/trt-bench && ./build.sh --config ptv3 --precision int4_awq --out "$WORK/artifacts/build"
    artifacts: ["$WORK/artifacts/build/build.log"]
  - name: bench
    run: |
      cd ~/src/trt-bench && ./bench.sh --config ptv3 --level opt \
        --engine "$WORK"/artifacts/build/*.engine --out "$WORK/artifacts/build/bench"
    artifacts: ["$WORK/artifacts/build/bench/bench.log", "$WORK/artifacts/build/bench/*.times.json"]
    metrics: |
      cd "$WORK/artifacts/build/bench" && python3 - <<'PY'
      import json, glob, statistics
      rows = json.load(open(sorted(glob.glob("*.times.json"))[-1]))
      print(json.dumps({"gpu_compute_ms.p50": statistics.median(r["computeMs"] for r in rows)}))
      PY
```

The command lines above are shaped like the real ones; the real ones come from `adapters/<tool>.md`.
A stage may reference only `$RUN`, `$EXP`, `$RESOURCE`, `$ATTEMPT` and `$WORK` — the runner
exports those.

Rules:

- **Literal commands.** No placeholders, no "adapt as needed". The executor runs them verbatim.
- **`smoke` is required when the stages are expected to take more than ten minutes.** It is the
  same commands at their smallest size (two steps, one batch, the lowest level) and proves config,
  paths, dependencies and device access. It runs only when the launch asks for it (`--smoke`):
  the first time a branch, a tool or a resource is used, and whenever something it depends on
  changed — not on every run. A failure ends the run as `failed` at stage `smoke`, before
  anything expensive starts.
- **`metrics` prints one JSON object of scalar numbers.** It runs after the stage succeeds, with the
  run directory as its working directory, so it can read what the stage left under `$RUN`. Keys
  use dots: `latency_ms.p50`, `map`, `peak_vram_gb`.
- **`artifacts` are globs**, relative to the run directory or under `$WORK`, that must resolve to
  at least one file after the stage, or the stage failed. The run directory holds small files
  only: a tool's own output tree goes to `$WORK/artifacts/` (step 6 hands it to kiseki), and
  engines, checkpoints and datasets stay where they are, referenced by path and hash in the note.
- **`expect` is required for anything called an experiment.** Relation is one of `< <= > >= == !=`.
  A run without it (baseline, canary, diagnostic) cannot produce a verdict.
- **`guards` are what a result must also meet**: another operating point that must not get
  worse, an accuracy floor. Same shape as `expect`, literal numbers taken from the baseline
  run. The runner writes each comparison into `status.json` as `checks`. A guard whose metric
  this run does not print stays `holds: null`, and a linked experiment (`parents:`) has to
  measure it.
- **`$WORK` is `<project>/work/<EXP>/`, shared by every attempt of one experiment.** Checkpoints
  and whatever else a retry should pick up go there. A stage that can be cancelled or outlive a
  scheduler's time limit is written to resume from it.
- **`progress` is for stages measured in hours.** Its command prints one JSON object of numbers;
  the runner records it every `every` (`progress.jsonl`, and `progress` in `status.json`). An
  `abandon_if` rule that matches, from its `from` point on, ends the run as `abandoned`. Write
  the rule before the run: it is `expect` for a run not worth finishing. A stage that submits
  to a scheduler cancels its job when it is terminated.
- **Training is chunked.** A stage that trains for longer than one scheduler job (or longer
  than you would wait before looking at a number) is a `chunks:` stage, after the loop of
  autoresearch (github.com/karpathy/autoresearch): a small fixed budget, evaluate, decide. See
  "Chunked training".
- **`hypothesis:` names the statement this tests.** Omit it only for a baseline or a canary. A spec
  that tests nothing in particular is a way of avoiding a decision.
- One spec = one attempt history. If the design changes, write `EXP-002` with `parents: [EXP-001]`.

## Chunked training

The usual shape of every training or fine-tune stage: train a small fixed budget, evaluate,
then continue in a new job from the checkpoint or end the run. Nothing is lost when a job is
cancelled, preempted or out of time, and a direction that is not working costs one chunk, not
a week.

- **`run` trains one chunk and exits 0.** It resumes from the newest checkpoint under `$WORK`
  when there is one (a fresh start otherwise) and stops at a bound computed from `$CHUNK`
  (1, 2, ...), e.g. an absolute step `$CHUNK * N`. On a scheduler it is one job per chunk
  (`gw_job.sh`-style helpers wait for it). The training must write that checkpoint at the
  chunk's end; most trainers only write on validation or epoch end by default — set a step
  interval that divides the chunk.
- **`eval` runs after every chunk** and prints one JSON object of numbers: at least the progress
  coordinate (`step` or `epoch`) and the quick metric that decides (a limited validation, the
  validation the trainer just logged). Keep it minutes, not hours; the full evaluation is a
  later stage or a separate experiment.
- **`done_if` ends the stage** (any rule matching) and the run goes on to the next stage;
  **`abandon_if` ends the run** as `abandoned`, same rule shape as `progress.abandon_if`. Write
  both before the first chunk. `max` bounds the chunks over all attempts; reaching it without
  `done_if` fails the stage.
- **The chunk log is `$WORK/<stage>.chunks.jsonl`**, shared by all attempts (a copy of this
  attempt's lines is `$RUN/chunks.jsonl`; `status.json` has `chunk` and the last eval under
  `progress`). A new attempt continues at the next chunk; one whose earlier attempt already met
  `done_if` skips the stage and reuses that result.
- **Choose the chunk size** so one chunk fits the scheduler's limit with margin and an eval
  happens at least every few hours. The first chunk doubles as the canary: it shows step time,
  memory and that the checkpoint resumes.

## Execute (executor)

One command launches the run. It returns at once with the run directory; the stages run in a
detached process that outlives this session:

```bash
scripts/run.py ~/research/<project>/experiments/EXP-001.yaml        # a retry adds: a02
scripts/run.py ~/research/<project>/experiments/EXP-001.yaml --smoke        # smoke first
```

Exit 3 means the resource is claimed or in use (the holder is printed); exit 4 means the run
directory exists. Do not improvise commands; if a command is wrong, stop and report it.

What the runner does, in order:

1. Claims the resource (`mkdir <projects>/.state/resources/<resource>`, atomic), then asks
   `hooks.py` (next to `env.toml`) what else is using it and which versions it runs.
2. Creates `runs/<stamp>-<EXP>-<attempt>/`, copies `run.py`, `hooks.py` and the spec into its
   `runner/` as they were at launch, and writes `status.json`, state `running`. It is the only
   progress signal anyone else can see:

```json
{
  "experiment": "EXP-001", "attempt": "a01", "project": "my-project",
  "resource": "thor-1", "run": "/abs/path/to/runs/<stamp>-EXP-001-a01",
  "state": "running", "stage": "build", "stage_index": 1, "stages_total": 2,
  "started": "2026-11-16T03:12:10+01:00", "updated": "2026-11-16T03:12:10+01:00",
  "exit": null, "metrics": null, "checks": null, "progress": null, "chunk": null, "kiseki": null,
  "failure": null, "note": ""
}
```

   `state` is one of `running | done | failed | abandoned`. While a stage runs, `updated` moves
   every minute; a `running` run whose `updated` stands still has lost its runner.
   `scripts/status.sh` reads exactly these keys and tolerates nothing else — no other file is
   consulted to answer "what is running".
3. Writes `provenance.json`: `scripts/provenance.sh` over the spec's `provenance.repos`, plus the
   versions from `hooks.py` under `resource`.
4. With `--smoke`, runs the spec's `smoke` first under a 5-minute limit; a failure ends the run
   there. Then runs each stage with `bash -c` from the run directory, output appended to
   `$RUN/log`, under the spec's `timeout` if it sets one (exit 124 = killed), checks the stage's
   `artifacts` globs — an empty glob is a failed stage, even if the command exited 0 — and runs
   its `metrics`.
5. Writes `metrics.json`, the `checks` of `expect` and `guards`, and the final `status.json`
   (`done`, `failed` with `exit` and `failure`, or `abandoned` with the rule in `note`), and
   releases the claim, also when a stage fails or the runner is killed.

Wait for the end with `scripts/status.sh --wait`: it blocks until a run changes state or stalls,
then prints the table. If your shell tool has a time limit, wrap it (`timeout 9m ...`, exit 124 =
still running) and repeat. The run does not need you: if you must stop before it ends, report the
run path and `state: running`.

Once the run is `done`:

6. Ingest into kiseki (skip if `env.toml: kiseki.enabled` is false) and write the returned id into
   `status.json` as `kiseki`:

```bash
RUN=<the directory run.py printed>
ROOT=$(dirname "$(dirname "$RUN")")
EXP=EXP-001
tool=autoware-ml                   # from the adapter/tool that produced the run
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

   A tool kiseki has an extractor for (`trt-bench`, `ptv3-inference-benchmarks`) is ingested
   by kiseki's own extractor, straight from the tool's artifacts folder: no `kiseki.json`, no
   copy of the run directory, no `push`. The stage leaves the tool's tree in `$WORK/artifacts/`
   (`<branch>/...` as the tool writes it, engines included), not in the run directory, and its
   `metrics` read from there. Step 6 is then one command; write the first id it prints into
   `status.json` as `kiseki` and report every id (one per bench or replay):

```bash
WORK=$ROOT/work/$EXP
kiseki ingest --tool trt-bench --keep --tag <project> --tag "$EXP" "$WORK/artifacts"
#                ^ or --tool ptv3-inference-benchmarks
kiseki ls tag="$EXP"                  # one row per id
```

   `--tag` needs kiseki with JonnaMat/kiseki#13. An installed kiseki without it: ingest without
   `--tag`, then tag each printed id through the running server, which stores the same tags
   (`tags.json`, kept on re-extract):
   `curl -s -X POST -H 'Content-Type: application/json' -d '["<project>","'"$EXP"'"]' http://127.0.0.1:8750/api/runs/<id>/tags`.

7. Report: run path, stage exit codes, metrics, kiseki id, provenance gaps. **No interpretation.**

## Record (orchestrator, after verification)

Append to `results.tsv` — never rewrite, one row per run:

```
2026-11-16T03:12  EXP-001  thor-1  gpu_compute_ms.p50=17.8  21.3  -16%  supported  keep  trt-bench/2026-11-16T031200  AWQ 4-bit, opt level
```

`status` is `keep`, `discard`, `crash` or `pending`. `verdict` is `supported`, `refuted` or
`inconclusive`; a run whose spec had no `expect` (baseline, canary, diagnostic) is `no-verdict`
and is not a finding. Read both from `checks`: `keep` needs `expect` and every guard to hold. A
guard nobody has measured yet makes the row `pending`; the linked experiment that measures it
adds the row that settles both. An `abandoned` run is `refuted` and `discard`, with the rule in
the note.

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
- Repeatable, the machinery is broken (the runner, `hooks.py`, a script the spec calls, a missing
  dependency or path): the executor fixes it, reports the diff and launches the next attempt; two
  fixes at most.
- Repeatable, the spec is wrong (a command, a config, a parameter): **do not retry**. Report the
  failing line and the last 30 log lines to the orchestrator; the spec needs a change.
- Timeout: killed at `timeout` → `state: failed`, exit 124, no metrics. Report it as such.
- Cancelled or out of time on a stage that resumes from `$WORK` (every chunked stage): launch
  the next attempt. It continues where the last one stopped and does not count as a failure.
- A chunk that fails with a repeatable error is a spec or machinery problem as above; a chunk
  that exceeds `chunks.timeout` is a crash, not a reason to raise the limit.
- Never quietly relax a limit, change a parameter, or run "just one more" variant. That is a new
  experiment and the orchestrator's decision.
