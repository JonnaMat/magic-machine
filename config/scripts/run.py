#!/usr/bin/env python3
"""Run one experiment spec, detached: claim, provenance, stages, metrics, kiseki record, release.

    run.py <project>/experiments/<EXP>.yaml [attempt] [--smoke]

The run directory is created in kiseki's store (`kiseki start`); its kiseki.json is the run's
state, which kiseki reads again whenever runs are listed. Prints the run directory and returns
at once; the run continues without the caller.
Exit 3: the resource is claimed or in use. Exit 4: kiseki did not create the run directory.
The machine-specific steps are the functions of hooks.py next to env.toml.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import glob
import importlib.util
import json
import math
import operator
import os
import re
import shutil
import signal
import socket
import string
import subprocess
import sys
import time
import traceback
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

import yaml

SCRIPTS = Path(__file__).resolve().parent
ENV = Path(os.environ.get("RO_ENV") or "~/.config/research-orchestrator/env.toml")
HOOKS = ENV.expanduser().with_name("hooks.py")
SMOKE_TIMEOUT = "5m"
TOOL = "research-orchestrator"
POLL_SECONDS = 60
SECONDS_PER_UNIT = {"s": 1, "m": 60, "h": 3600}
RELATIONS: dict[str, Callable[[float, float], bool]] = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "==": operator.eq,
    "!=": operator.ne,
}


def make_timestamp() -> str:
    """Return the local time as an ISO string with its UTC offset."""
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def load_hooks() -> ModuleType:
    """Import hooks.py from the directory that holds env.toml."""
    module_spec = importlib.util.spec_from_file_location("hooks", HOOKS)
    assert module_spec and module_spec.loader
    hooks = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(hooks)
    return hooks


def check_condition(condition: dict[str, Any], metrics: dict[str, float]) -> bool | None:
    """Return whether the metric meets the condition, or None when it was not measured."""
    if condition["metric"] not in metrics:
        return None
    return RELATIONS[condition["relation"]](metrics[condition["metric"]], condition["value"])


def list_links(spec: dict[str, Any], attempt: str, project: str) -> list[dict[str, Any]]:
    """Return an attempt's links in kiseki: its tool runs, its parents, the attempt it retries."""
    target = {"tool": TOOL, "param.project": project}
    tool_runs = {"tag": [project, spec["id"]], "tool!": TOOL}
    links: list[dict[str, Any]] = [
        {"rel": "ran", "inverse": "run by", "to": tool_runs},
    ]
    links += [
        {"rel": "child of", "inverse": "parent of", "to": {**target, "param.experiment": parent}}
        for parent in spec.get("parents", [])
    ]
    numbered = re.fullmatch(r"(\D*)(\d+)", attempt)
    if numbered and int(numbered[2]) > 1:
        previous = f"{numbered[1]}{int(numbered[2]) - 1:0{len(numbered[2])}d}"
        retried = {**target, "param.experiment": spec["id"], "param.attempt": previous}
        links.append({"rel": "retry of", "inverse": "retried by", "to": retried})
    return links


class Abandoned(Exception):
    """A rule under the spec's `progress.abandon_if` matched."""


@dataclasses.dataclass
class Run:
    """One attempt of one experiment spec and its record in kiseki."""

    spec: dict[str, Any]
    attempt: str
    project: Path
    directory: Path
    smoke: bool
    environment: dict[str, str] = dataclasses.field(init=False)
    record: dict[str, Any] = dataclasses.field(init=False)
    next_poll: float = dataclasses.field(init=False, default=0.0)

    def __post_init__(self) -> None:
        self.environment = dict(
            os.environ,
            RUN=str(self.directory),
            EXP=self.spec["id"],
            RESOURCE=self.spec["resource"],
            ATTEMPT=self.attempt,
            WORK=str(self.project / "work" / self.spec["id"]),
        )
        self.record = {
            **json.loads((self.directory / "kiseki.json").read_text()),
            "kind": "experiment",
            "ended": None,
            "params": {
                "project": self.project.name,
                "experiment": self.spec["id"],
                "attempt": self.attempt,
                "resource": self.spec["resource"],
            },
            "metrics": {},
            "checks": [],
            "tags": [self.project.name, self.spec["id"]],
            "links": list_links(self.spec, self.attempt, self.project.name),
            "notes": "",
        }

    def write_record(self, **changes: Any) -> None:
        """Update kiseki.json atomically; kiseki reads it again when runs are listed."""
        self.record.update(changes)
        temporary = self.directory / "kiseki.json.tmp"
        temporary.write_text(json.dumps(self.record, indent=2) + "\n")
        temporary.replace(self.directory / "kiseki.json")

    def poll_progress(self) -> None:
        """Record what the progress command prints; raise Abandoned when a rule matches."""
        progress = self.spec.get("progress")
        if not progress or time.monotonic() < self.next_poll:
            return
        every = float(progress["every"][:-1]) * SECONDS_PER_UNIT[progress["every"][-1]]
        self.next_poll = time.monotonic() + every
        measured = self.read_metrics(progress["run"])
        if measured is None:
            return
        with (self.directory / "progress.jsonl").open("a") as stream:
            stream.write(json.dumps({"at": make_timestamp(), **measured}) + "\n")
        self.record["metrics"].update({f"progress.{key}": value for key, value in measured.items()})
        self.write_record()
        for rule in progress.get("abandon_if", []):
            start = rule.get("from")
            if start and measured.get(start["metric"], -math.inf) < start["value"]:
                continue
            if check_condition(rule, measured):
                value = measured[rule["metric"]]
                raise Abandoned(f"{rule['metric']} = {value} {rule['relation']} {rule['value']}")

    def run_command(self, command: str, timeout: str | None, watch: bool = False) -> int:
        """Run a command in the run directory and return its exit code, 124 when it timed out."""
        argv = ["bash", "-c", command]
        if timeout:
            argv = ["timeout", str(timeout), *argv]
        process = subprocess.Popen(
            argv, cwd=self.directory, env=self.environment, start_new_session=True
        )
        try:
            while True:
                try:
                    return process.wait(timeout=POLL_SECONDS)
                except subprocess.TimeoutExpired:
                    if watch:
                        self.poll_progress()
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)

    def read_metrics(self, command: str) -> dict[str, float] | None:
        """Return the JSON object of numbers the metrics command prints, or None."""
        process = subprocess.Popen(
            ["bash", "-c", command],
            cwd=self.directory,
            env=self.environment,
            stdout=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            output, _ = process.communicate()
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
        try:
            parsed = json.loads(output)
        except ValueError:
            return None
        if not isinstance(parsed, dict):
            return None
        for value in parsed.values():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None
            if not math.isfinite(value):
                return None
        return parsed

    def execute(self, versions: dict[str, str]) -> tuple[int, str | None]:
        """Write provenance, run the smoke test and the stages; return exit code and failure."""
        repos = (self.spec.get("provenance") or {}).get("repos", [])
        subprocess.run(
            ["sh", str(SCRIPTS / "provenance.sh"), str(self.directory), *repos], check=True
        )
        provenance_path = self.directory / "provenance.json"
        provenance = json.loads(provenance_path.read_text())
        provenance["resource"] = versions
        provenance_path.write_text(json.dumps(provenance, indent=2) + "\n")
        self.write_record(
            host={"name": self.spec["resource"], **versions},
            provenance=[
                {
                    "role": name,
                    "repo": repo["remote"],
                    "branch": repo["branch"],
                    "sha": repo["commit"],
                    "dirty": repo["dirty"],
                }
                for name, repo in provenance["repos"].items()
            ],
        )

        if self.smoke:
            self.record["params"]["stage"] = "smoke"
            self.write_record()
            print("== smoke", flush=True)
            code = self.run_command(self.spec["smoke"], SMOKE_TIMEOUT)
            if code:
                return code, f"smoke: exit {code}"

        metrics: dict[str, float] = {}
        for stage in self.spec["stages"]:
            name = stage["name"]
            self.record["params"]["stage"] = name
            self.write_record()
            print(f"== stage {name}", flush=True)
            code = self.run_command(stage["run"], self.spec.get("timeout"), watch=True)
            if code:
                return code, f"stage {name}: exit {code}"
            for pattern in stage.get("artifacts", []):
                expanded = string.Template(pattern).safe_substitute(self.environment)
                if not glob.glob(str(self.directory / expanded)):
                    return 1, f"stage {name}: no file matches artifact {pattern}"
            if stage.get("metrics"):
                parsed = self.read_metrics(stage["metrics"])
                if parsed is None:
                    return 1, f"stage {name}: metrics is not one JSON object of numbers"
                metrics.update(parsed)
        (self.directory / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
        conditions = [("expect", self.spec["expect"])] if self.spec.get("expect") else []
        conditions += [("guard", guard) for guard in self.spec.get("guards", [])]
        checks = [
            {
                "role": role,
                **condition,
                "measured": metrics.get(condition["metric"]),
                "holds": check_condition(condition, metrics),
            }
            for role, condition in conditions
        ]
        self.record["metrics"].update(metrics)
        self.write_record(checks=checks)
        return 0, None


def supervise(run: Run, versions: dict[str, str], claim: Path) -> int:
    """Detach, execute the run, record how it ended and release the claim."""
    code: int | None
    failure: str | None
    state, note = "failed", ""
    try:
        os.setsid()
        (claim / "holder").write_text(
            f"exp={run.spec['id']} run={run.directory} host={socket.gethostname()} "
            f"pid={os.getpid()} at={make_timestamp()}\n"
        )
        log = os.open(run.directory / "log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
        os.dup2(log, 1)
        os.dup2(log, 2)
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
        code, failure = run.execute(versions)
        state = "failed" if code else "ok"
    except Abandoned as rule:
        state, code, failure, note = "abandoned", None, None, f"abandoned: {rule}"
        print(note, flush=True)
    except SystemExit:
        code, failure = 143, "runner killed"
    except Exception as error:
        traceback.print_exc()
        code, failure = 1, f"{type(error).__name__}: {error}"
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    run.write_record(status=state, ended=make_timestamp(), notes=failure or note)
    shutil.rmtree(claim, ignore_errors=True)
    return code or 0


def main() -> int:
    """Claim the resource and the run directory, then hand the run to a detached child."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("spec", type=Path, help="<project>/experiments/<EXP>.yaml")
    parser.add_argument("attempt", nargs="?", default="a01")
    parser.add_argument("--smoke", action="store_true", help="run the spec's smoke first")
    args = parser.parse_args()

    spec_path = args.spec.expanduser().resolve()
    spec = yaml.safe_load(spec_path.read_text())
    resource = spec["resource"]
    project = spec_path.parent.parent
    stamp = datetime.datetime.now().strftime("%Y-%m-%dT%H-%M")
    name = f"{project.name}_{spec['id']}_{args.attempt}_{stamp}"
    if args.smoke and not spec.get("smoke"):
        parser.error("--smoke: the spec has no smoke command")
    hooks = load_hooks()

    projects = Path(os.environ.get("RO_PROJECTS") or "~/research").expanduser()
    claim = projects / ".state" / "resources" / resource
    claim.parent.mkdir(parents=True, exist_ok=True)
    try:
        claim.mkdir()
    except FileExistsError:
        holder = claim / "holder"
        held_by = holder.read_text().strip() if holder.is_file() else "(no holder)"
        print(f"BUSY: {resource} held by {held_by}")
        return 3

    claimed = False
    try:
        users = hooks.list_resource_users(resource)
        if users:
            print(f"BUSY: {resource} in use by {'; '.join(users)}")
            return 3
        versions = hooks.probe_resource(resource)
        started = subprocess.run(
            ["kiseki", "start", TOOL, name], capture_output=True, text=True, check=False
        )
        if started.returncode:
            print(f"KISEKI: {started.stderr.strip()}")
            return 4
        run = Run(spec, args.attempt, project, Path(started.stdout.strip()), args.smoke)
        (run.directory / "runner").mkdir()
        Path(run.environment["WORK"]).mkdir(parents=True, exist_ok=True)
        for source in (Path(__file__), HOOKS, spec_path):
            shutil.copy2(source, run.directory / "runner")
        run.write_record()
        claimed = True
    finally:
        if not claimed:
            claim.rmdir()

    if os.fork():
        print(run.directory)
        return 0
    return supervise(run, versions, claim)


if __name__ == "__main__":
    sys.exit(main())
