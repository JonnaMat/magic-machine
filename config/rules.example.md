# Rules

The human's rules for every project; setup writes this file once as `<paths.projects>/rules.md`
and the orchestrator only reads it. A project's own `prefer` in `project.toml` adds to these, and
the project wins where the two disagree. What is true (costs, quirks, where things are) is not a
rule: it goes into `facts.md`, which sessions write too.

One line each, dated, with who said it: `- 2026-11-18 (human): <rule>`. A sub-bullet may say why.

## Invalid run

A measurement that violates any of these is not a result. Add what the human names for their
targets; nothing is added by guess.

- something else is running on the same resource
- the resource's versions differ from the baseline's
- an output artifact is missing or the metrics cannot be extracted

## Prefer

How to order the work in every project, before the orchestrator's own tie-breakers.

<!-- - 2026-11-18 (human): changes that need no retraining before changes that do -->
