# runs/

One directory per attempt, written by `scripts/run.py` and never edited afterwards:

```
2026-11-16T03-12-EXP-007-a01/
  status.json        progress and final state; the only file status.sh reads
  log                stdout/stderr, appended stage by stage
  metrics.json       the object the spec's `metrics` command printed
  progress.jsonl     one line per reading of the spec's `progress` command, if it has one
  provenance.json    commit, dirty state, file hashes, versions, GPU
  runner/            run.py, hooks.py and the spec as they were at launch
  <artifacts>        whatever the stages wrote
```

The name is `<stamp>-<experiment>-<attempt>`. The experiment id is how you find every run of one
design; the attempt (`a01`, `a02`) is a retry after a transient failure, not a new design. A retry
gets a new directory and leaves the failed one in place — a deleted run is an unreproducible hole.

`status.json` keys are in `skills/experiment/SKILL.md`, step 3. Do not edit a run to make it look
better; a failed attempt that is still readable is the point.
