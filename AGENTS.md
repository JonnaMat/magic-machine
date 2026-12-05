# AGENTS.md

Guidance for coding agents working in `magic-machine`.

## What this repo is

`magic-machine` is a file-based, autonomous hypothesis-driven research system (skills/agents/templates/scripts) for empirical ML/systems optimization.

- `skills/` — skill definitions (`magic-machine`, `experiment`, `setup`).
- `agents/` — role prompts (`staff-researcher`, `executor`, `verifier`).
- `config/` — example env/hooks/rules and `config/scripts/*` runtime helpers.
- `templates/project/` — starter project files copied into a research workspace.
- `adapters/` — optional tracking/tool adapters (e.g. Kiseki).

No package build is required; this repo is mostly Markdown + small Python/Bash helpers.

## Setup / common commands

From repo root:

```bash
mkdir -p scripts && cp -n config/scripts/* scripts/ && chmod +x scripts/*
python -m py_compile config/scripts/run.py config/hooks.example.py
bash -n config/scripts/status.sh
```

Local skill/agent install (Claude Code style):

```bash
mkdir -p ~/.claude/skills ~/.claude/agents
for s in magic-machine experiment setup; do ln -sfn "$PWD/skills/$s" ~/.claude/skills/$s; done
for a in executor verifier staff-researcher; do ln -sf "$PWD/agents/$a.md" ~/.claude/agents/$a.md; done
```

## Working conventions

- Keep changes small and explicit; this repo is prompt/protocol heavy.
- Preserve the core contract: claims require evidence, provenance, comparability, and verification.
- Do not weaken guardrails in `hooks`/`rules`/agent prompts without a clear reason.
- When editing skills/agents, keep language concrete and operational (inputs, outputs, stop conditions).
- Prefer updating `config/scripts/*` and examples together when behavior changes.
- Keep docs consistent (`README.md`, `skills/*/SKILL.md`, templates, adapters).

## Safety / runtime expectations

- `config/hooks.example.py` blocks destructive git commands and enforces executor isolation; keep those protections intact.
- `scripts/run.py` executes project commands; treat command templates as trusted project config.
- Runtime state is expected under a research workspace (`~/research/...`), not in this repo.
- Do not commit secrets or machine-specific tokens; keep real values in local `env.toml`.

## Editing checklist

- If changing project schema/fields, update: `templates/project/*`, `skills/setup/SKILL.md`, `skills/magic-machine/SKILL.md`, and any scripts that read them.
- If changing experiment lifecycle, update: `skills/experiment/SKILL.md`, `agents/executor.md`, `agents/verifier.md`, and `README.md`.
- If changing tracking integration, update `adapters/*.md` and references in skills.
- Validate with lightweight checks (py_compile/bash -n) and keep markdown concise (<200 lines for AGENTS).
