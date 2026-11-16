#!/usr/bin/env python3
"""Run one experiment spec, detached: claim, provenance, stages, metrics, status.json, release.

    run.py <project>/experiments/<EXP>.yaml [attempt] [--smoke]

Prints the run directory and returns at once; the run continues without the caller.
Exit 3: the resource is claimed or in use. Exit 4: the run directory exists.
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
import os
import shutil
import signal
import socket
import subprocess
import sys
import traceback
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml

SCRIPTS = Path(__file__).resolve().parent
ENV = Path(os.environ.get("RO_ENV") or "~/.config/research-orchestrator/env.toml")
HOOKS = ENV.expanduser().with_name("hooks.py")
SMOKE_TIMEOUT = "5m"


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


@dataclasses.dataclass
class Run:
    """One attempt of one experiment spec and its status.json."""

    spec: dict[str, Any]
    attempt: str
    directory: Path
    smoke: bool
    environment: dict[str, str] = dataclasses.field(init=False)
    status: dict[str, Any] = dataclasses.field(init=False)

    def __post_init__(self) -> None:
        self.environment = dict(
            os.environ,
            RUN=str(self.directory),
            EXP=self.spec["id"],
            RESOURCE=self.spec["resource"],
            ATTEMPT=self.attempt,
        )
        self.status = {
            "experiment": self.spec["id"],
            "attempt": self.attempt,
            "project": self.directory.parent.parent.name,
            "resource": self.spec["resource"],
            "run": str(self.directory),
            "state": "running",
            "stage": None,
            "stage_index": 0,
            "stages_total": len(self.spec["stages"]),
            "started": make_timestamp(),
            "updated": None,
            "exit": None,
            "metrics": None,
            "kiseki": None,
            "failure": None,
            "note": "",
        }

    def write_status(self, **changes: Any) -> None:
        """Update status.json atomically; `updated` doubles as the heartbeat."""
        self.status.update(changes, updated=make_timestamp())
        temporary = self.directory / "status.json.tmp"
        temporary.write_text(json.dumps(self.status, indent=2) + "\n")
        temporary.replace(self.directory / "status.json")

    def run_command(self, command: str, timeout: str | None) -> int:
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
                    return process.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    self.write_status()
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

        if self.smoke:
            self.write_status(stage="smoke")
            print("== smoke", flush=True)
            code = self.run_command(self.spec["smoke"], SMOKE_TIMEOUT)
            if code:
                return code, f"smoke: exit {code}"

        metrics: dict[str, float] = {}
        for index, stage in enumerate(self.spec["stages"], 1):
            name = stage["name"]
            self.write_status(stage=name, stage_index=index)
            print(f"== stage {name}", flush=True)
            code = self.run_command(stage["run"], self.spec.get("timeout"))
            if code:
                return code, f"stage {name}: exit {code}"
            for pattern in stage.get("artifacts", []):
                if not glob.glob(str(self.directory / pattern)):
                    return 1, f"stage {name}: no file matches artifact {pattern}"
            if stage.get("metrics"):
                parsed = self.read_metrics(stage["metrics"])
                if parsed is None:
                    return 1, f"stage {name}: metrics is not one JSON object of numbers"
                metrics.update(parsed)
        (self.directory / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
        self.write_status(metrics=metrics or None)
        return 0, None


def supervise(run: Run, versions: dict[str, str], claim: Path) -> int:
    """Detach, execute the run, record how it ended and release the claim."""
    failure: str | None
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
    except SystemExit:
        code, failure = 143, "runner killed"
    except Exception as error:
        traceback.print_exc()
        code, failure = 1, f"{type(error).__name__}: {error}"
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    run.write_status(state="failed" if code else "done", exit=code, failure=failure)
    shutil.rmtree(claim, ignore_errors=True)
    return code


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
    stamp = datetime.datetime.now().strftime("%Y-%m-%dT%H-%M")
    directory = spec_path.parent.parent / "runs" / f"{stamp}-{spec['id']}-{args.attempt}"
    if args.smoke and not spec.get("smoke"):
        parser.error("--smoke: the spec has no smoke command")
    run = Run(spec, args.attempt, directory, args.smoke)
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
        directory.parent.mkdir(exist_ok=True)
        directory.mkdir()
        (directory / "runner").mkdir()
        for source in (Path(__file__), HOOKS, spec_path):
            shutil.copy2(source, directory / "runner")
        run.write_status()
        claimed = True
    except FileExistsError:
        print(f"RUN EXISTS: {directory}")
        return 4
    finally:
        if not claimed:
            claim.rmdir()

    if os.fork():
        print(directory)
        return 0
    return supervise(run, versions, claim)


if __name__ == "__main__":
    sys.exit(main())
