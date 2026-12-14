---
name: experiment
description: Author one declarative experiment and execute it verbatim: claim the resource, run the stages, collect artifacts, write metrics plus provenance, ingest into kiseki, and record keep/discard/crash. Use when a decision is ready to become a run, or when dispatching/executing an experiment.
---

# Experiment

One experiment answers one question. If you cannot write the result that would change your mind,
do not create it.

## Author the spec

A spec is a record in kiseki, like a hypothesis: kind `spec`, the YAML a file in the record's
directory. Create the record with one command (the hypothesis `-` for a baseline, canary or
diagnostic; the question in single quotes, an apostrophe as `'\''`):

```bash
dir=$(python3 - <project> EXP-001 H-003 '<the question>' <<'EOF'
import json, pathlib, subprocess, sys
project, experiment, hypothesis, question = sys.argv[1:]  # checked before anything is created
params = {"project": project, "experiment": experiment}
links = []
if hypothesis != "-":
    params["hypothesis"] = hypothesis
    tested = {"tool": "magic-machine", "kind": "hypothesis",
              "param.project": project, "param.hypothesis": hypothesis}
    links.append({"rel": "tests", "to": tested})
started = subprocess.run(["kiseki", "start", "magic-machine", f"{project}_{experiment}"],
                         capture_output=True, text=True, check=True)
directory = pathlib.Path(started.stdout.split()[-1])
record = json.loads((directory / "kiseki.json").read_text())  # keeps kiseki's `started`
record |= {"kind": "spec", "status": "ok", "name": f"{experiment} — {question}",
           "build": f"{project}-{experiment}",
           "notes": question, "params": params, "tags": [project, experiment], "links": links}
(directory / "kiseki.json").write_text(json.dumps(record, indent=2) + "\n")
print(directory)
EOF
)
```

Then write the spec into that directory, `$dir/EXP-001.yaml`. A failure before the record exists
creates nothing; one after it leaves a record to `kiseki rm` before the next try. kiseki lists specs
later (kind `spec`, tag `<project>`); in its JSON `raw` is each one's directory.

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
provenance: {repos: [~/src/trt-bench, ~/models/encoder.onnx]}  # git state; files, dirs: sha256

# Optional kill switch for a hung command, not a budget.
# timeout: 45m

# For a stage measured in hours: what to watch while it runs, and the reading that ends it.
# progress:
#   every: 10m
#   run: python3 ~/src/<tool>/tools/last_eval.py "$WORK/train.log"   # {"step": 5000, "miou": 0.3}
#   abandon_if:
#     - {metric: miou, relation: "<", value: 0.35, from: {metric: step, value: 5000}}

# The same pipeline at its smallest size; `run.py --smoke` runs it first, 5-minute limit.
smoke: |
  cd ~/src/trt-bench && ./bench.sh --config ptv3 --level min --out "$RUN/smoke"
ingest: ["$WORK/artifacts"]     # tool trees kiseki takes in after the last stage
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
  use dots: `latency_ms.p50`, `map`, `peak_vram_gb`. A number a tool's kiseki record already has
  keeps that record's key and adds nothing new: trt-bench's GPU time is `gpu_compute_ms.mean`
  (the record in kiseki lists its keys). When the spec reports it at several levels or
  variants, name them after the key, `gpu_compute_ms_max.mean` and `gpu_compute_ms_min.mean`,
  not `max.mean`.
- **`artifacts` are globs**, relative to the run directory or under `$WORK`, that must resolve to
  at least one file after the stage, or the stage failed. The run directory holds small files
  only: a tool's own output tree goes to `$WORK/artifacts/` (step 6 hands it to kiseki), and
  engines, checkpoints and datasets stay where they are, referenced by path and hash in the note.
- **`ingest` lists the tool trees kiseki takes in after the last stage** (`ingest:
  ["$WORK/artifacts", "$WORK/ref"]`): the runner copies each into kiseki tagged with the project,
  the experiment and the attempt, the tags the run's `ran` link looks for. A missing directory
  or a failing ingest fails the run. Name every tree a stage writes for kiseki, a second fetched
  one included.
- **`expect` is required for anything called an experiment.** Relation is one of `< <= > >= == !=`.
  A run without it (baseline, canary, diagnostic) cannot produce a verdict.
- **`guards` are what a result must also meet**: another operating point that must not get
  worse, an accuracy floor. Same shape as `expect`, literal numbers taken from the baseline
  run. The runner writes each comparison into `kiseki.json` as `checks`. A guard whose metric
  this run does not print stays `holds: null`, and a linked experiment (`parents:`) has to
  measure it.
- **`$WORK` is `<project>/work/<EXP>/`, shared by every attempt of one experiment.** Checkpoints
  and whatever else a retry should pick up go there. A stage that can be cancelled or outlive a
  scheduler's time limit is written to resume from it.
- **`progress` is for stages measured in hours.** Its command prints one JSON object of numbers;
  the runner records it every `every` (`progress.jsonl`, and `progress.<key>` metrics in
  `kiseki.json`). An `abandon_if` rule that matches, from its `from` point on, ends the run as
  `abandoned`. Write the rule before the run: it is `expect` for a run not worth finishing. A
  stage that submits to a scheduler cancels its job when it is terminated.
- **`hypothesis:` names the statement this tests.** Omit it only for a baseline or a canary. A spec
  that tests nothing in particular is a way of avoiding a decision. The record carries it as
  `params.hypothesis` and a `tests` link to the hypothesis record, so filtering kiseki
  on the params `project` and `hypothesis` lists the hypothesis, its specs and every run that
  tested it.
- One spec = one attempt history. If the design changes, write `EXP-002` with `parents: [EXP-001]`.

## Execute (executor)

One command launches the run. It returns at once with the run directory; the stages run in a
detached process that outlives this session:

```bash
scripts/run.py <spec directory>/EXP-001.yaml          # a01, a retry a02, ...: the attempt
                                                      # after the highest in kiseki
scripts/run.py <spec directory>/EXP-001.yaml --smoke  # smoke first
```

Exit 3 means the resource is claimed or in use (the holder is printed); exit 4 means kiseki
did not create the run directory (it prints why). Do not improvise commands; if a command is
wrong, stop and report it.

What the runner does, in order:

1. Claims the resource (`mkdir <projects>/.state/resources/<resource>`, atomic), then asks
   `hooks.py` (next to `env.toml`) what else is using it and which versions it runs. A resource
   is any name `hooks.py` answers for; of `[resources]` in `env.toml` the runner reads only
   `kind`, and acts only on `kind = "cpu"`: a CPU-only resource on a host that also has a GPU
   resource (`ws-cpu` next to `ws`). Its claim is its own, so it runs beside a GPU run there.
   For it the runner asks the optional `hooks.list_cpu_users` instead of `list_resource_users`
   (without it, nothing but the claim is checked), records `probe_resource`'s versions or, if
   that raises `NotImplementedError`, none, does not call `trace_resource`, so the run gets no
   `resource` check, runs the stages with `CUDA_VISIBLE_DEVICES` empty, and records
   `resource_kind: cpu` in `params` (the kind needs Python 3.11 or later for `tomllib`). ssh does
   not pass `CUDA_VISIBLE_DEVICES` on: a stage on an ssh host sets it itself,
   `ssh ws 'export CUDA_VISIBLE_DEVICES=; <commands>'`. Never give a cpu resource a stage that
   needs the GPU, or a number that other CPU load can change (a CPU latency benchmark).
2. Creates the run in kiseki: `kiseki start magic-machine <name>` prints its directory
   (`$RUN`), named `<project>_<EXP>_<attempt>_<stamp>`. Copies `run.py`, `hooks.py` and the spec
   into its `runner/` as they were at launch and writes `kiseki.json` there, status `running`.
   kiseki reads that file again whenever runs are listed, so the record in kiseki is the
   run's state from launch on, and the only progress signal anyone else can see (every field:
   `kiseki schema magic-machine`).
   `build` is shared by the spec record and every attempt of it, so kiseki's runs table shows them
   as one group (ids restart per project, so it names the project too). `status` is one of
   `running | ok | failed | abandoned`; `scripts/status.sh` shows `ok` as
   `done`. The runner holds its resource's claim until the final status is written, so a
   `running` run whose claim is gone, or held by a process that is dead, has lost its runner
   (`running*` in the table). A `done` run that broke a guard of its spec shows as `done(G)`.
   `links` name the runs this one relates to: it is an `attempt of` its spec record, `ran` the
   tool runs ingested with its project, experiment and attempt as tags (step 6), is `child of` every
   experiment in the spec's `parents`, a `retry of` the attempt before it, and `tests` the spec's
   hypothesis. These are kiseki's link types; it shows them on both runs' pages, there as
   `attempts`, `run by`, `parent of`, `retried by` and `tested by`. On the first launch the
   spec record gets `link_columns`, the columns of the Links table on its page (id, status,
   resource, decision, verdict and the `expect` and `guards` metrics), unless it sets its own or
   has no such metric.
   `scripts/status.sh` reads the experiment records from kiseki and
   the claims; nothing else is consulted to answer "what is running". Besides `kiseki.json`
   the run directory holds `run.log` (stdout and stderr, stage by stage), `progress.jsonl` if
   the spec has `progress`, `runner/` and whatever the stages wrote. A retry is a new run and
   leaves the failed one in place.
3. Records provenance in `kiseki.json`: one `provenance` entry per path in the spec's
   `provenance.repos` (a repository's commit, branch and dirty files; a file's or a
   directory's sha256), one for the machine that launched the run (`runner`), one per stage with its
   command, and the resource with the versions from `hooks.py` as `host`. So kiseki's
   comparison of a run with its baseline lists what differs between the two, and a pinned model
   or input needs no hash file of its own.
4. With `--smoke`, runs the spec's `smoke` first under a 5-minute limit; a failure ends the run
   there. Then runs each stage with `bash -c` from the run directory, output appended to
   `$RUN/run.log`, under the spec's `timeout` if it sets one (exit 124 = killed), checks the stage's
   `artifacts` globs — an empty glob is a failed stage, even if the command exited 0 — and runs
   its `metrics`.
5. Writes into `kiseki.json` the metrics, the `checks` of `expect` and `guards` and the final
   status (`ok`, `failed` or `abandoned`; the failure or the rule as a `messages` entry that
   points at its section of `run.log`), and releases the claim, also when a stage fails or the
   runner is killed.

Wait for the end with `scripts/status.sh --wait --only <run directory>`: it blocks until that run
changes state or stalls, then prints its row. If your shell tool has a time limit, wrap it
(`timeout 9m ...`, exit 124 = still running) and repeat. The run does not need you: if you must
stop before it ends, report the run path and `state: running`.

Once the run is `done`:

6. The run itself is in kiseki already. A tool kiseki has an extractor for (`trt-bench`,
   `pilot-auto-system-bench`) also gets its own records, straight from the tool's artifacts
   folder. The stage leaves the tool's tree in `$WORK/artifacts/` (`<branch>/...` as the tool
   writes it, engines included), not in the run directory, and its `metrics` read from there.
   When the spec lists it under `ingest`, the runner has taken it in already (section `ingest` of
   `run.log`): report the ids it printed. A spec without `ingest`: ingest that tree
   (`~/research/<project>/work/<EXP>/artifacts`) into kiseki as a copy, tagged with the project,
   the experiment and the attempt, which is what the run's `ran` link looks for (`kiseki ingest
   --help`), naming the tool when kiseki does not detect it, and report every id it prints (one per
   bench or replay). A line `skip ...` means nothing was taken in: report it. Listing the
   experiment's tag then shows the run and one row per bench or replay.

7. Report: run path, stage exit codes, metrics, kiseki id, provenance gaps. **No interpretation.**

## Record (orchestrator, after verification)

The decision goes into the run's own record, so kiseki answers what has been tried. One
command with the run's directory (`raw` in kiseki's JSON listing), the decision, the verdict and
a one-line note in single quotes (an apostrophe as `'\''`):

```bash
python3 - <run directory> keep supported 'AWQ 4-bit, opt level' <<'EOF'
import json, pathlib, sys
path = pathlib.Path(sys.argv[1]) / "kiseki.json"
decision, verdict, note = sys.argv[2:]
record = json.loads(path.read_text())
record["params"].update(decision=decision, verdict=verdict)
record["notes"] = f"{record.get('notes') or ''}\n\n{note}".strip()
temporary = path.with_name("kiseki.json.tmp")
temporary.write_text(json.dumps(record, indent=2) + "\n")
temporary.replace(path)
EOF
```

The decision is `keep`, `discard`, `crash` or `pending`. The verdict is `supported`, `refuted`
or `inconclusive`; a run whose spec had no `expect` (baseline, canary, diagnostic) is
`no-verdict` and is not a finding. Read both from `checks`; a check nobody could measure is
`inconclusive`. When `expect` fails the run is `discard`, `refuted`. When it holds, the gain
over the baseline (the difference in the direction the project metric is better) against the
baseline's `spread` decides:

- gain ≤ spread: `discard`, `inconclusive`; the change is inside the noise.
- gain ≤ 2 × spread, or the value is the best of several variants or search trials: `pending`.
  Write a confirmation spec, a copy with a new id, `parents:` the original, the picked value
  fixed and a fresh `$WORK` and seed. It runs the baseline and the variant alternately in one
  run, three times each (A B A B A B), so drift since the baseline was measured (clocks,
  temperature, a rebuilt dependency) hits both; its `metrics` print the variant's median as the
  metric and the baseline's as `<name>.control`, and its gain is taken over `<name>.control`.
  When kiseki ingests each measurement as a record of its own, `kiseki compare <filters> --by
  <field> --control <baseline value>` prints the delta and whether the two groups separate.
  Its result settles both runs, and is never confirmed again: `expect` holds with a gain beyond
  the spread, both `keep`, `supported`; otherwise the original becomes `discard`,
  `inconclusive`.
- larger: `keep`, `supported`.

A guard that does not hold makes the run `discard` whatever the gain. A metric without a
`spread`, or an `expect` with `==` / `!=`, is read from `checks` as it is. A hypothesis whose
record was created after the run that tested it gets no verdict from that run. When you overrule
`checks` (the device was contended, the engine was the wrong one), say why in the note. A guard
nobody has measured yet makes the decision `pending`; the linked experiment that measures it
settles both, so record the pending run again then. An `abandoned` run is `discard` with verdict
`refuted`, the rule in the note. A run's `verdict` and a hypothesis's share a name: filter with
`kind=`.

Then one entry in `findings.md`, labelled (`FACT` / `OBSERVATION` / `INTERPRETATION` / `HYPOTHESIS`),
with the run id. Update the hypothesis: its Status line and `params.verdict` (if that is `upstream`,
leave it and update `params.verdict_before_upstream`).

## Keep / discard / crash

- **Code experiments** run in a worktree of the tool's repo at a pinned commit, on a branch named
  as that repo names its own: `exp/<topic>` for an experiment, `feat/<topic>` or `fix/<topic>`
  for a change meant to stay. Keep = commit the change with the metric in the message. Discard =
  revert to the baseline commit. Never leave the tree ambiguous between runs. Pushing it is a gate
  in `rules.md`.
- **Configuration experiments** (precision, graph flags, pruning ratios) need no git state; the spec
  plus provenance is the state.
- **Crash:** fix only obvious breakage (typo, missing import) and rerun once. A design that cannot
  run is recorded as `crash` with a note; do not nurse it for hours.

## Retry and failure triage

- Transient (node failure, ssh drop, device reboot): retry once, new run directory (`-a02`),
  same spec.
- Out of memory, on the GPU or the host, is not transient: the same model and batch run out
  again on the same kind of device. Treat it as a wrong spec (below).
- Repeatable, the machinery is broken (the runner, `hooks.py`, a script the spec calls, a missing
  dependency or path): the executor fixes it, reports the diff and launches the next attempt; two
  fixes at most.
- Repeatable, the spec is wrong (a command, a config, a parameter): **do not retry**. Report the
  failing line and the last 30 log lines to the orchestrator; the spec needs a change.
- Timeout: killed at `timeout` → `state: failed`, exit 124, no metrics. Report it as such.
- Cancelled or out of time on a stage that resumes from `$WORK`: launch the next attempt. It
  continues where the last one stopped and does not count as a failure.
- Never quietly relax a limit, change a parameter, or run "just one more" variant. That is a new
  experiment and the orchestrator's decision.
