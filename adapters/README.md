# Adapters

An adapter is a **reference card**, not code and not a template engine. For one tool it records the
commands that actually work, the artifact each command produces, and how to get a number out of that
artifact.

Why they exist: the orchestrator is forbidden from inventing commands. When it writes an
`experiment.yaml` stage, the command must come from somewhere real — the adapter is that somewhere.
The spec still contains the literal command; the adapter is where it was copied from.

```
adapters/
  _template.md     copy this
  trt-bench.md     one per tool
  autoware-ml.md
```

Your adapters stay on your machine: `.gitignore` keeps everything in this folder out of git
except this file and the template.

## Rules

- **Written from a run, not from documentation.** Every command in an adapter must have been
  executed on the target host at least once, and the adapter says when. The exception: a command
  setup changed after a tool update, listed under `UNVERIFIED at <commit>` at the top until a run
  at that commit has executed it.
- **Literal.** Real paths, real flags. No `$PRECISION` placeholders. If a step must be byte-identical
  every time, put it in a script inside the tool's repo and reference the script path.
- **State the artifact.** The file the command writes is what `metrics:` reads. An adapter without
  an artifact path is useless.
- **State what invalidates a measurement.** Busy device, wrong clocks, different TRT, different
  driver. Those go in `~/research/rules.md` ("Invalid run") too.
- **Update on change.** When a flag or path changes, edit the adapter in the same session. A stale
  adapter produces a crashed run.

## Adding a tool

1. Ask the human to run the command they already use, on the real host, with a real model.
2. Copy `_template.md` to `<tool>.md` and fill it in from that output.
3. Add the tool's repo and hosts to `env.toml: tools:`.
4. Prove it: run the command once through `skills/experiment/SKILL.md` with a cold executor, and
   paste the run path and the tool's commit into the adapter's `Last verified` line.
