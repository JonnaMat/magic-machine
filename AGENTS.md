# AGENTS.md

Portable entry point for agents that do not read `skills/*/SKILL.md` automatically. If your agent
supports skills or slash commands, use those instead; this file is the minimum.

## What this repository is

Instructions and templates for running research as an orchestrator + cold executors, with the state
in plain files. Read `skills/research-orchestrator/SKILL.md` first; it is the protocol.

## The protocol in twelve lines

1. Read `~/.config/research-orchestrator/env.toml` for hosts, resources, paths, caps, model roles.
2. Get the live picture with `scripts/status.sh`; do not load history to answer "what is running".
3. Every user message becomes a change to a project file before you act.
4. No variant without a measured baseline on the same resource and method.
5. One experiment = one `experiments/<ID>.yaml` with the hypothesis it tests, literal commands, and
   a falsifiable `expect:`.
6. Claim the resource (`mkdir ~/research/.state/resources/<id>`) and the run directory before launch.
7. Dispatch a cold executor with a self-contained brief; it runs the commands verbatim and writes
   `status.json`, `log`, `metrics.json`, `provenance.json`, and the artifacts.
8. A report is a claim: read `metrics.json` and the artifact yourself.
9. Record the row in `results.tsv` (`keep` / `discard` / `crash`) and the meaning in `findings.md`.
10. For code experiments, keep = commit, discard = revert. Never leave the tree ambiguous.
11. Ask before: flashing/rebooting a device, shared code or main-branch changes, other people's jobs
    or shared infra. Everything else: act, then report.
12. Park decisions in `state/decisions/` and keep working; never stall on a question.

## Locations

```
~/research/<project>/project.toml        objective, metric, baseline, target
~/research/<project>/results.tsv         the experiment log; append only
~/research/<project>/findings.md         what the evidence means, labelled
~/research/<project>/hypotheses/         one falsifiable statement per file
~/research/<project>/experiments/        one YAML per experiment
~/research/<project>/runs/<stamp>/       one directory per execution (log, metrics, artifacts)
~/research/.state/resources/<id>/        exclusive resource claim
```
