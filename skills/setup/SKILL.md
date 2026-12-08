---
name: setup
description: Find out the environment by command, ask the user only what cannot be read, and write the environment configuration for the research orchestrator (hosts, devices, cluster, tools, kiseki, paths, budgets, model roles), then verify it with real commands and a smoke test. Use on a new machine, after infrastructure changes, or when the orchestrator cannot reach a host.
---

# Setup

Find out first, ask what is left, write the files, verify. The skills contain no hostnames and no
paths; everything machine-specific lives in one config file. Never write secrets into it.

## When setup has run before

If `env.toml`, `hooks.py` or an adapter already exists, this is an update, not a fresh start:

- Read the existing files first. They are the starting point: probe again, and ask only where a
  probe contradicts them or something is new.
- `env.toml` is the human's once it exists: never write it. Show each change as the lines to add
  or replace, and let them apply it.
- `scripts/` is this machine's copy of `config/scripts/`, outside git. When `config/scripts/`
  changed since, show `diff -ru config/scripts scripts` and let the human say what to take.
- Change `hooks.py` and adapters in place and show the diff before you write. Never copy an
  example over an existing file, and never replace an implemented `hooks.py`.
- Keep what the human told an earlier run (the rules in `rules.md`, caps) until they take it
  back. An `env.toml` that still has `invalid_run` or `prefer` predates `rules.md`: move them
  there, one dated line each, and show the human the lines to delete from `env.toml`. An entry you cannot trace to the human is a question to them, not a deletion.
- For each tool, find the commit of the adapter's last verified run: on its **Last verified** line,
  else in that run's provenance, else ask. Pulling a checkout is a change on a main branch: ask
  first, and pull only with `--ff-only` while no run is running and no result awaits its
  confirmation. If what a spec runs changed since the verified commit (`git log`, the diff), update
  `hooks.py`, `facts.md` and the adapter's commands and `Writes:` paths, and put `UNVERIFIED at <new
  commit>: <what changed>` at the top of the adapter. When a run at the new commit has executed a
  changed command, remove its part and set **Last verified** to that run (date, host, commit, run).
  If kiseki has an extractor for the tool, check it still reads the output files: one it no longer
  reads is a kiseki fix, filed as `rules.md` lets you or shown to the human, never a workaround in a
  spec. In the report, name the project tools that read a changed file (do not edit them). - Create
  no new project, and repeat the smoke test only for a resource or tool that changed.  ## 1. Find
  out by command, then ask the rest  A question is the last resort. Ask only what no command on this
  machine can answer, say what you ran before you ask, and never ask for a value you could read.
  One question comes before any probing: show the hosts in `~/.ssh/config` and ask which are in
  scope and which must not be touched at all. Connect only to the ones named in scope.  Then read,
  without asking:  ```bash hostname; . /etc/os-release && echo "$PRETTY_NAME"; nproc; free -g | sed
  -n 2p; df -h ~ nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader git
  rev-parse --show-toplevel          # where this repo is checked out python3 -c 'import yaml'
  # scripts/run.py needs PyYAML ```  - **Each host in scope**, over `ssh -o BatchMode=yes -o
  ConnectTimeout=5`: OS, GPUs, who is logged in, what holds the GPU, and the files or packages that
  carry its versions (driver, inference runtime, firmware). Try the usual sources and keep the
  command that answers: one becomes `list_resource_users`, the other `probe_resource`. -
  **Scheduler.** If a host answers `sinfo`: partitions, time limits, GPU types, and the partition
  the user's own job scripts name.
- **A device that is its own one-node Slurm cluster** (not a shared cluster): besides the checks
  above, its `list_resource_users` counts anyone's running job there, and its `trace_resource` all
  but the job the run's own tool holds, told apart by the name the tool gives its job and the
  account it runs under on the device; if other people share that account, ask the human how to tell
  their jobs apart. If the tool holds the node from start to end, the partition's time limit caps
  that stretch: write the limit in its adapter.
- **Tools.** The git checkouts under the source directory (remote, branch, commit). In each, the
  README, the entry scripts and the outputs of earlier runs give the commands and artifact paths
  the adapters need.
- **Kiseki.** `command -v kiseki`, a running container or compose project of that name, and the
  store path it mounts. It is required: `scripts/run.py` creates every run in its store
  (`kiseki start`) and `scripts/status.sh` lists the runs from it.
- **Runtime.** The permission mode and settings this session runs under, and the model ids it
  offers.

Show what you found as a filled-in draft of `env.toml` and `hooks.py`. Then ask, in one group, only
what is left:

1. Which hosts are shared with other people, and whether any is open only on request.
2. What makes a measurement invalid on each target, for `rules.md`. Write down what the human
   names, nothing else.
3. For each tool, whether the command you found is the one they run, and what it needs that the
   checkout does not show.
4. Caps, or `-1` for none.
5. What holds for every project: `prefer` for `rules.md`, `[references]` for `env.toml`, and
   facts, which go into `~/research/facts.md`, one dated line each.
6. Under which permission mode the session runs while nobody is there to approve a command.

## 2. Write the config

Target: `~/.config/magic-machine/env.toml` (honour `$MM_ENV` if set). Only on a first run,
once the human has confirmed the draft: copy `config/env.example.toml` and delete everything that
is not true for this machine — the file is the schema, so there is no example here to drift from
it.

Keep it short. If a value is unknown, leave it at its `-1` / empty default and list it as an open
question — do not invent a plausible value that will be trusted later.

On a first run, also copy `config/rules.example.md` to `<paths.projects>/rules.md`. Its "Invalid
run" section holds the example's general entries and what the human named for their targets,
"Prefer" what they named for every project; add none of your own. Its gates (`Act alone`, `Ask
first`, `Never`) stay as the example has them, `<you>` replaced by the GitHub owner the human
gives when you ask (without one, drop the lines that name `<you>`), until the human changes them.

On a first run, copy `config/hooks.example.py` next to it as `hooks.py` and implement its two
functions from the commands that answered in step 1, one case per resource in `env.toml`; an
unknown resource raises. `scripts/run.py` calls both before every launch and refuses to start
while one still raises `NotImplementedError`.
The optional `trace_resource` samples load, clocks, temperatures and foreign users while a stage
runs; implement it for a shared device, where another user can start during a run.

Propose the permissions the unattended session needs — the repo's scripts, ssh to the hosts in
`env.toml`, the tool repos, writes under the projects root — and a deny for edits of `env.toml`
(Claude Code: `Edit(<absolute path of env.toml>)`). Write them to the runtime's settings only on
a yes.

## 3. Verify with commands, not with assumptions

Run these and paste the real output into the summary:

```bash
for h in <every ssh host>; do
  ssh -o BatchMode=yes -o ConnectTimeout=5 "$h" 'hostname; uname -sr' || echo "FAIL $h"
done
cd ~/.config/magic-machine && python3 - <<'PY'      # both hooks, every resource
import yaml, hooks                                          # run.py needs PyYAML
for resource in [<every resource>]:
    print(resource, hooks.list_resource_users(resource), hooks.probe_resource(resource))
PY
kiseki ls --limit 1
touch ~/research/.write-test && rm ~/research/.write-test
scripts/status.sh            # must run with zero projects, without error
```

Record what failed. `ssh` asking for a password, a device that is off, kiseki missing from `PATH`
are setup problems — fix them or write them down; they are not things to discover while unattended.

## 4. Create the first project and prove the loop

```bash
cp -r templates/project ~/research/<project>
mkdir -p ~/research/<project>/{notes,state/decisions}
$EDITOR ~/research/<project>/project.toml          # objective, metric, target
# then create the spec EXP-001 as skills/experiment/SKILL.md describes
```

Smoke test, cheapest first — stop at the first failure:

1. `scripts/status.sh` shows the project.
2. `mkdir ~/research/.state/resources/<device>` succeeds, then `rmdir` it. If it fails, read the
   `holder` file and resolve the conflict.
3. A read-only command from the target (`nvidia-smi`, `trtexec --version`, `sinfo`).
4. The cheapest real run — one build, or one benchmark iteration — dispatched to a **cold executor**
   using `skills/experiment/SKILL.md`, including metrics extraction and kiseki ingest. Run it in
   the session as it will run unattended: no permission prompt may appear, and a
   `scripts/status.sh --wait` started in the background must call the session back at the end.
5. End the session and start a new one in the projects root. It must find the protocol and that
   run without being told.

Only after (5) is the environment proved. Anything less is a guess.

## 5. Write an adapter per tool

For each tool that appears in experiment specs, write `adapters/<tool>.md` from
`adapters/_template.md`, using the real commands and the real output paths from step 5. That file is
where the next session finds the command it is allowed to put in a spec.

## 6. Finish

- Write what a future session would otherwise rediscover the hard way — quirks, where credentials
  live, gotchas — into `~/research/facts.md`, one dated line each.
- Report: what was configured, what was verified, what is still unknown, and the exact next step.
- Re-run this skill whenever a host, tool or path changes; "When setup has run before" says how.
