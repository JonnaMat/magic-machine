# <project>

One research question, its evidence, and every run that produced it.

## Who writes what

| Path | Written by | Your job |
| --- | --- | --- |
| `project.toml` | **you** | state the objective, the metrics and their targets, the guards, the gates |
| `state/decisions/` | orchestrator | **answer these** — they are the only thing blocking it |
| `notes/` | you and orchestrator | working notes; what holds beyond a run goes into `facts` |
| `ideas.md` | you and orchestrator | add an idea whenever you have one |
| `hypotheses/` | orchestrator | read; refuted ones stay |
| `experiments/` | orchestrator | read; immutable once run |
| `results.tsv` | orchestrator | read only — append-only |
| `findings.md` | orchestrator | read — this is the evidence |
| `runs/` | `scripts/run.py` | don't touch |
| `work/` | the experiments' stages | don't touch: checkpoints the attempts of one experiment share |
| `reports/` | orchestrator | read |

`state/decisions/`, `notes/` and `reports/` appear the first time something is written into them.
`experiments/` and `runs/` are here from the start with a note on how they are named, because they
are the two things you will look at most: one spec per design, one directory per attempt.

Everything else is evidence and working state. If you find yourself editing it, the method is
leaking into your hands — tell the orchestrator what to change instead.

## Rules

- `results.tsv` and `findings.md` are append-only. Correct a wrong row with a new row.
- No variant without a measured baseline on the same resource, method and versions.
- One experiment answers one question, and says what result would refute it.
- This directory is **not** a git repository. Code experiments run in a worktree of the tool's repo.
