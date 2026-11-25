# magic-machine

A research lead for deep-learning model and system optimization, written as Claude Code skills
and agents. It turns an objective into falsifiable hypotheses and one declarative experiment at a
time, has a cold executor run it, verifies the numbers against the artifacts and records what they
mean, unattended for hours while the human drops in.

No framework and no daemon: a project is a few Markdown, TOML and YAML files, and every run,
its decision and every hypothesis is a record in [kiseki](https://github.com/JonnaMat/kiseki)
(`kiseki` on `PATH`).

## Design rules

1. **The human edits the instructions; the agent edits the experiment.** Anything
   machine-specific is configuration, not prose.
2. **One experiment, one metric, one falsifiable threshold.**
3. **The executor runs the spec's commands; it does not invent them.**
4. **The artifact is the truth.** A number is read from `kiseki.json`, not from a report.
5. **Reversible.** Keep = commit, discard = revert; nothing important lives only in a
   conversation.

## Install

```bash
git clone <this repo> ~/src/magic-machine
cd ~/src/magic-machine
mkdir -p scripts && cp -n config/scripts/* scripts/ && chmod +x scripts/*   # local copy, gitignored
mkdir -p ~/.claude/skills ~/.claude/agents

for s in magic-machine experiment setup; do
  ln -sfn "$PWD/skills/$s" ~/.claude/skills/"$s"
done
for a in executor verifier staff-researcher; do
  ln -sf "$PWD/agents/$a.md" ~/.claude/agents/"$a.md"
done
```

Then, in an agent session on the machine that will host the work: `Read skills/setup/SKILL.md
and set this machine up.` It writes `env.toml` and `hooks.py` under
`~/.config/research-orchestrator/` and proves the loop with a smoke test.

## Tests

```bash
python3 -m pytest tests    # needs pytest and PyYAML
```

## First project

```bash
cp -r templates/project ~/research/my-project
mkdir -p ~/research/my-project/{notes,state/decisions}
$EDITOR ~/research/my-project/project.toml      # objective, metric, target
cd ~/research && claude
```

```
/magic-machine Project: my-project. Run the pre-flight, then keep going unattended.
```
