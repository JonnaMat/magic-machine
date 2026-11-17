# research-orchestrator

A research lead for deep-learning model and system optimization, written as **skills and files**.
It decides what is worth investigating, turns that into one declarative experiment, dispatches
execution to a cold subagent, verifies the numbers against the artifact, and records what it means —
while running unattended for hours, with the human dropping in. 

No framework and no daemon. The state is Markdown, YAML and TSV in the project, and every run's
record and files in [kiseki](https://github.com/JonnaMat/kiseki), which has to be installed
(`kiseki` on `PATH`).

## Design rules

1. **The human edits the instructions; the agent edits the experiment.** Skills are the thing you
   iterate on. Everything machine-specific is configuration, never prose.
2. **One experiment, one metric, one falsifiable threshold.** If you cannot say what result would
   change your mind, it is not an experiment.
3. **The executor runs commands; it does not invent them.** The commands live in the spec.
4. **The artifact is the truth.** A `done` is a claim; the number is read from `metrics.json`.
5. **Flat and reversible.** One TSV per project is the log. For code experiments, keep = commit,
   discard = revert. Nothing important lives only in a conversation.

## Install

```bash
git clone <this repo> ~/src/research-orchestrator
cd ~/src/research-orchestrator
mkdir -p scripts && cp -n config/scripts/* scripts/ && chmod +x scripts/*   # local copy, gitignored
mkdir -p ~/.claude/skills ~/.claude/agents

for s in research-orchestrator experiment setup; do
  ln -sfn "$PWD/skills/$s" ~/.claude/skills/"$s"
done
for a in executor verifier watcher; do
  ln -sf "$PWD/agents/$a.md" ~/.claude/agents/"$a.md"
done
```

Then, in an agent session on the machine that will host the work:

```
Read skills/setup/SKILL.md and set this machine up.
```

It reads what it can from the machine, asks the rest, writes `env.toml` and `hooks.py` under
`~/.config/research-orchestrator/` and proves the loop with a smoke test. Nothing else is
installed.

## First project

```bash
cp -r templates/project ~/research/my-project
mkdir -p ~/research/my-project/{reports,notes,state/decisions}
$EDITOR ~/research/my-project/project.toml      # objective, metric, target
# then write experiments/EXP-001.yaml using the example in skills/experiment/SKILL.md
```

Then start a session in the projects root and hand it the project:

```bash
cd ~/research && claude
```

```
/research-orchestrator Project: my-project. Run the pre-flight, then keep going unattended.
```

## Layout

```
skills/
  research-orchestrator/   the lead: prioritise, dispatch, verify, record, keep going unattended, report
  experiment/              author one spec; the execution protocol; keep/discard
  setup/                   read the machine, ask the rest -> env.toml, hooks.py, smoke test
agents/                    executor, verifier, watcher (model chosen per role in env.toml)
templates/project/         the only thing you copy: `cp -r templates/project ~/research/<name>`
scripts/                   this machine's copy of config/scripts/, gitignored; runs use and fix it
adapters/                  reference cards: known-good command lines per tool
config/                    env.example.toml (the schema), hooks.example.py (machine-specific steps),
                           scripts/ (run.py runner, status.sh fleet table and --wait, provenance.sh)
docs/                      decisions.md: why, and what was rejected
tests/                     test_runs.sh: run.py and status.sh end to end, on a scratch kiseki store
```
