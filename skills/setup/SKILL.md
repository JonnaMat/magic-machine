---
name: setup
description: Interview the user and write the environment configuration for the research orchestrator (hosts, devices, cluster, tools, kiseki, paths, budgets, model roles), then verify it with real commands and a smoke test. Use on a new machine, after infrastructure changes, or when the orchestrator cannot reach a host.
---

# Setup

Interview first, write files second, verify third. The skills contain no hostnames and no paths;
everything machine-specific lives in one config file. Never write secrets into it.

## 1. Ask, in this order

Group the questions; do not dump one giant form. Stop as soon as the config is valid.

1. **This host.** Which machine runs the orchestrator (the always-on one), where is this repo
   checked out, and where do projects live? Does another machine attach over ssh?
2. **Compute.** For each target: ssh alias, OS, GPU(s), whether it is exclusive (can someone else
   use it while you benchmark?), and how work starts (`ssh`, `sbatch`, container).
3. **Devices.** Which devices are benchmark targets, which tool runs on each, and what makes a
   measurement invalid (busy device, clocks, thermal state, firmware, contending process)?
4. **Cluster.** Login host, partition, GPU request syntax, time limits, what is visible from the
   login node on shared storage, expected queue latency, fair-share limit to respect.
5. **Tools.** Checkout paths, and **one real command you ran today** for: a build, a benchmark, a
   fine-tune, an export. Adapters are written from those commands, not from guesses. Ask for the
   output file or log the command produces — that is what `metrics:` will read.
6. **Kiseki.** Store path, CLI name, whether `kiseki ingest <dir> --keep` works locally, and whether
   training runs should be ingested or stay local.
7. **Caps.** Any limits, or `-1` for none. Default to `-1`.
8. **Models.** One model id per role: `lead`, `designer`, `implementer`, `analyst`, `verifier`,
   `watcher`, `scout`. Use what the runtime exposes; the role is the portable unit, the model name
   is configuration.

## 2. Write the config

Target: `~/.config/research-orchestrator/env.toml` (honour `$RO_ENV` if set). Copy
`config/env.example.toml` and delete everything that is not true for this machine — the file is the
schema, so there is no example here to drift from it.

Keep it short. If a value is unknown, leave it at its `-1` / empty default and list it as an open
question — do not invent a plausible value that will be trusted later.

## 3. Verify with commands, not with assumptions

Run these and paste the real output into the summary:

```bash
for h in <every ssh host>; do
  ssh -o BatchMode=yes -o ConnectTimeout=5 "$h" 'hostname; uname -sr' || echo "FAIL $h"
done
ssh <device> 'nvidia-smi --query-gpu=name,driver_version --format=csv,noheader'
ssh <device> 'python3 --version; trtexec --version 2>/dev/null | head -1'
kiseki ls --limit 1
touch ~/research/.write-test && rm ~/research/.write-test
scripts/status.sh            # must run with zero projects, without error
```

Record what failed. `ssh` asking for a password, a device that is off, kiseki missing from `PATH`
are setup problems — fix them or write them down; they are not things to discover while unattended.

## 4. Create the first project and prove the loop

```bash
cp -r templates/project ~/research/<project>
mkdir -p ~/research/<project>/{reports,notes,state/decisions}
$EDITOR ~/research/<project>/project.toml          # objective, metric, target
# then write experiments/EXP-001.yaml using the example in skills/experiment/SKILL.md
```

Smoke test, cheapest first — stop at the first failure:

1. `scripts/status.sh` shows the project.
2. `mkdir ~/research/.state/resources/<device>` succeeds, then `rmdir` it. If it fails, read the
   `holder` file and resolve the conflict.
3. A read-only command from the target (`nvidia-smi`, `trtexec --version`, `sinfo`).
4. `scripts/provenance.sh <a-run-dir> <repo>` writes a `provenance.json` with the right commit.
5. The cheapest real run — one build, or one benchmark iteration — dispatched to a **cold executor**
   using `skills/experiment/SKILL.md`, including metrics extraction and kiseki ingest.

Only after (5) is the environment proved. Anything less is a guess.

## 5. Write an adapter per tool

For each tool that appears in experiment specs, write `adapters/<tool>.md` from
`adapters/_template.md`, using the real commands and the real output paths from step 5. That file is
where the next session finds the command it is allowed to put in a spec.

## 6. Finish

- Write `~/research/<project>/notes/env-notes.md`: quirks, credential location, clock/thermal rules,
  gotchas — anything a future session would otherwise rediscover the hard way.
- Report: what was configured, what was verified, what is still unknown, and the exact next step.
- Re-run this skill whenever a host, tool or path changes. It is idempotent: update, do not
  duplicate.
