# experiments/

One file per experiment: `EXP-001.yaml`, `EXP-002.yaml`, … The number is the reference used
everywhere else — `results.tsv`, `findings.md`, kiseki, the run directory names — so never renumber
one or reuse a number.

A spec is immutable once it has run. To change the design, write the next number and set
`parents: [EXP-00N]` so the lineage is visible.

The spec's shape (keys, `expect`, stages, artifacts) is in `skills/experiment/SKILL.md`. It lives
there and not here on purpose: two copies of a format drift, and the skill is the copy that is
actually executed.
