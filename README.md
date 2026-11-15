# research-orchestrator

A research lead for deep-learning model and system optimization, written as **skills and files**.
It decides what is worth investigating, turns that into one declarative experiment, dispatches
execution to a cold subagent, verifies the numbers against the artifact, and records what it means —
while running unattended for hours, with the human dropping in. 

No framework, no daemon, no database. The state is Markdown, YAML, TSV and a run directory.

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
chmod +x scripts/*.sh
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

That interview writes `~/.config/research-orchestrator/env.toml` and proves the loop with a smoke
test. Nothing else is installed.

## First project

```bash
cp -r templates/project ~/research/my-project
mkdir -p ~/research/my-project/{reports,notes,state/decisions}
$EDITOR ~/research/my-project/project.toml      # objective, metric, target
# then write experiments/EXP-001.yaml using the example in skills/experiment/SKILL.md
```

Then run `scripts/status.sh` and start the orchestrator skill.

## Layout

```
skills/
  research-orchestrator/   the lead: prioritise, dispatch, verify, record, keep going unattended, report
  experiment/              author one spec; the execution protocol; keep/discard
  setup/                   environment interview -> env.toml + smoke test
agents/                    executor, verifier, watcher (model chosen per role in env.toml)
templates/project/         the only thing you copy: `cp -r templates/project ~/research/<name>`
scripts/                   status.sh (fleet table), provenance.sh (provenance.json)
adapters/                  reference cards: known-good command lines per tool
config/env.example.toml    the environment schema
docs/                      decisions.md: why, and what was rejected
```

## What this deliberately does not do

- It does not have a scheduler. Claims are `mkdir`; a busy resource reports its holder.
- It does not have a runner library. The experiment spec is the runner's input and the executor is
  an agent. If a step must be byte-identical every time, put it in a script referenced by the spec.
- It does not model training runs differently from benchmarks. A run is a directory with numbers,
  provenance and (optionally) a kiseki record.
- It does not use MLflow.
- It does not have an interactive mode and an unattended mode. There is one: it runs, and you
  interrupt it (D14).
