# Decisions

Why this repository looks the way it does. Short on purpose: the skills say *what* to do, this says
*why*, so that a future session does not re-propose something already rejected.

| # | Decision | Why |
| --- | --- | --- |
| D1 | Two hosts may run the orchestrator; no coordinator lease. Correctness comes from atomic claims (`mkdir`), not a lock. | The user works from dpc and the laptop, and does not want to arbitrate between them. |
| D2 | Broad autonomy within caps; hard-gated actions need the user. | It has to make progress while nobody is watching. |
| D3 | No MLflow dependency. | Training already has a system of record; two would disagree. Files at known paths + kiseki is enough. |
| D4 | Kiseki may be reshaped. | It is the hub for runs, not a fixed product; on-disk files stay the source of truth. |
| D5 | Narrative lives in project files; kiseki stores runs and links by experiment id. | A results store is not a notebook. |
| D6 | Project workspaces exist only on dpc. | One copy, no sync. The laptop attaches. |
| D7 | Do not inherit remote-agent mechanics (pods, devspaces, messaging, commit policy). | That repository predates the current runtime; only its methodology is portable. |
| D8 | Hard gates: device flash/reboot/firmware, shared code or main branch, other people's jobs or shared infra. | Irreversible, or someone else's problem. Everything else is fair game. |
| D9 | The orchestrator runs on dpc; the laptop is a client. | One filesystem, no remote-file abstraction. |
| D10 | Unattended deletion is limited to failed attempts and exact duplicates. | Disk is cheap; a deleted run is an unreproducible hole. |
| D11 | Caps are configuration, default `-1` (no cap). | Start without limits, add numbers when experience says which one matters. |
| D12 | Topology is flat: dpc reaches both Thors, the Ada box and the Slurm login directly; kiseki is local to dpc. | No jump host, no transport hop for results. |
| D13 | Skill-first, no library. No CLI, no scheduler, no run engine: the agent is the runtime, the spec is the input, the run directory is the output. | The user edits prose faster than code; a library would re-implement kiseki; caps were `-1`, so enforcement had no user. Supersedes D2's "enforced by the runner". Lineage: `autoresearch`. |
| D14 | One operating mode: unattended, with interruptions. No separate interactive or overnight skill. | A skill's body only loads when its description matches; an always-applicable rule cannot sit behind a conditional pointer. |
| D15 | Always on. No start or end time, no autonomy modes, no wall-clock caps on the project or the run. | It runs when it is started and keeps going; time of day is not part of the model. |

## Rejected, with the reason

- **A Python package or `ro` CLI** — maintenance surface with no user; the spec plus an executor is
  the same guarantee for less code (D13).
- **MLflow** — see D3.
- **A scheduler or lease service** — `mkdir` is atomic and free (D1).
- **Per-attempt directory trees** — one run directory per execution was enough.
- **`queue-only` / `ask` autonomy modes, and a separate overnight mode** — the session is always
  autonomous; a mode switch is one more thing to get wrong (D14, D15).
- **A templating engine for commands** — a command with placeholders is a command nobody ran.
- **A cap enforcer** — deferred until a cap other than `-1` is actually set.

## Facts that still bind

- `kiseki ingest <dir>` names the run after the **basename** of the ingested directory, so stage a
  uniquely named directory (`<project>_<EXP>_<stamp>`) under a temp parent and ingest the parent.
- Kiseki has a generic extractor reading `kiseki.json` (`tool`, `started`, `params`, `metrics`,
  `tags`). It has no `tag` or `compare` CLI yet.
- `autoware-ml` creates MLflow runs as its own record. We ignore them and read files instead.
- The reproducibility rules that matter are: literal commands in the spec, a pinned commit, and
  `provenance.json`. Everything else is convenience.
