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
- the resource's versions, clocks or power mode differ from the baseline's
- an output artifact is missing or the metrics cannot be extracted

## Act alone

What the orchestrator may do without asking, beyond reading, analysing, specs, launches within
the caps and the project's own files. Where a line here overlaps `Ask first` or `Never`, it wins.

- for a repository under `github.com/<you>`: make the change on a branch named as that repository
  names its own, push that branch and open a pull request for the human to review; never a commit
  on its default branch
- for `<you>/kiseki` and `<you>/magic-machine`: open issues, and squash-merge your own
  small pull request (no new command, record field or page element) once its tests pass and a
  fresh review of its latest diff finds nothing

## Ask first

- flashing or rebooting a device, or changing its firmware or OS
- changes to shared code or anything on a main branch
- another person's jobs or shared infrastructure
- deleting anything an experiment, finding or decision references

## Never, unless the human types it in this session

- `git push`, or a commit on a repository's default branch, except the pull-request branch of
  `Act alone`

## Prefer

How to order the work in every project, before the orchestrator's own tie-breakers.

<!-- - 2026-11-18 (human): changes that need no retraining before changes that do -->
