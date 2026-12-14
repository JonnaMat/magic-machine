#!/usr/bin/env python3
"""Run one experiment spec, detached: claim, provenance, stages, metrics, kiseki record, release.

    run.py <spec directory>/<EXP>.yaml [attempt] [--smoke]

Without an attempt, the run is the one after the experiment's highest attempt in kiseki (a01
for the first).

The run directory is created in kiseki's store (`kiseki start`); its kiseki.json is the run's
state, which kiseki reads again whenever runs are listed, and run.log its output. Prints the run
directory and returns at once; the run continues without the caller.
Exit 3: the resource is claimed or in use. Exit 4: kiseki did not create the run directory.
The machine-specific steps are the functions of hooks.py next to env.toml.
A resource whose env.toml entry has `kind = "cpu"` gets no GPU checks: see list_users.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime
import functools
import glob
import hashlib
import importlib.util
import json
import math
import operator
import os
import platform
import re
import shutil
import signal
import socket
import string
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

import yaml

try:
    import tomllib  # python >= 3.11; without it every resource is treated as a GPU one
except ImportError:
    tomllib = None

ENV = Path(os.environ.get("MM_ENV") or "~/.config/magic-machine/env.toml")
HOOKS = ENV.expanduser().with_name("hooks.py")
LOG = "run.log"
SMOKE_TIMEOUT = "5m"
TOOL = "magic-machine"
ENV_KEYS = (
    "CUDA_VISIBLE_DEVICES",
    "CUDA_HOME",
    "TRT_VERSION",
    "TENSORRT_VERSION",
    "NVIDIA_VISIBLE_DEVICES",
    "SLURM_JOB_ID",
    "SLURM_PARTITION_NAME",
    "OMP_NUM_THREADS",
)
POLL_SECONDS = 60
STOP_GRACE_SECONDS = 120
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
    """Return the current time in UTC as an ISO string ending in Z."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_output(*command: str) -> str:
    """Return what a command prints, empty when it is missing, fails or takes over 30 s."""
    try:
        process = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return process.stdout.strip() if process.returncode == 0 else ""


def hash_file(path: Path) -> str:
    """Return the hex sha256 of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def describe_repo(path: Path) -> dict[str, Any]:
    """Return a repo's git state as a provenance entry."""
    git = functools.partial(read_output, "git", "-C", str(path))
    entry: dict[str, Any] = {"role": path.name, "path": str(path)}
    sha = git("rev-parse", "HEAD")
    if not sha:
        return {**entry, "error": "git could not read the repository"}
    changed = git("status", "--porcelain", "--untracked-files=no").splitlines()
    return {
        **entry,
        "repo": git("config", "--get", "remote.origin.url"),
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "sha": sha,
        "subject": git("log", "-1", "--format=%s"),
        "dirty": bool(changed),
        "dirty_files": changed[:25],
    }


def describe_path(written: str) -> dict[str, Any]:
    """Return a provenance entry: a repo's git state, or the sha256 of a file or directory."""
    path = Path(written).expanduser().resolve()
    entry: dict[str, Any] = {"role": written, "path": str(path)}
    try:
        if (path / ".git").exists():
            return describe_repo(path)
        if path.is_file():
            return {**entry, "sha256": hash_file(path), "bytes": path.stat().st_size}
        if path.is_dir():
            files = sorted(
                (
                    item.relative_to(path).as_posix()
                    for item in path.rglob("*")
                    if item.is_file() and not item.is_symlink()
                ),
                key=str.encode,
            )
            listing = "".join(f"{hash_file(path / name)}  {name}\n" for name in files)
            return {
                **entry,
                "sha256": hashlib.sha256(listing.encode()).hexdigest(),
                "files": len(files),
            }
    except OSError as error:
        return {**entry, "error": str(error)}
    return {**entry, "error": "missing"}


def describe_runner(environment: dict[str, str]) -> dict[str, Any]:
    """Return the machine that launched the run, and the stages' environment, as provenance."""
    gpu = read_output(
        "nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"
    )
    return {
        "role": "runner",
        "host": socket.gethostname(),
        "user": os.environ.get("USER", ""),
        "kernel": platform.platform(),
        "python": platform.python_version(),
        "cwd": os.getcwd(),
        **({"gpu": "; ".join(gpu.splitlines())} if gpu else {}),
        **{key: environment[key] for key in ENV_KEYS if key in environment},
    }


def load_hooks() -> ModuleType:
    """Import hooks.py from the directory that holds env.toml."""
    module_spec = importlib.util.spec_from_file_location("hooks", HOOKS)
    assert module_spec and module_spec.loader
    hooks = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(hooks)
    return hooks


def read_resource_kind(resource: str) -> str | None:
    """Return the resource's `kind` in env.toml, or None when env.toml does not declare one."""
    if tomllib is None:
        if ENV.expanduser().is_file():
            print("run.py: no tomllib (python < 3.11): resource kinds in env.toml are ignored",
                  file=sys.stderr)
        return None
    try:
        with ENV.expanduser().open("rb") as stream:
            resources = tomllib.load(stream).get("resources")
    except (OSError, ValueError):
        return None
    declared = resources.get(resource) if isinstance(resources, dict) else None
    kind = declared.get("kind") if isinstance(declared, dict) else None
    return str(kind) if kind else None


def list_users(hooks: ModuleType, resource: str, kind: str | None) -> list[str]:
    """Return what else is using the resource now, one line each, from hooks.py.

    A `cpu` resource shares its host with a GPU resource, whose check list_resource_users lists
    GPU work a cpu run does not conflict with. It is asked the optional hooks.list_cpu_users
    instead; without one, only its own claim keeps a second cpu run off it.
    """
    if kind != "cpu":
        return hooks.list_resource_users(resource)
    list_cpu_users = getattr(hooks, "list_cpu_users", None)
    return list_cpu_users(resource) if list_cpu_users else []


def probe_versions(hooks: ModuleType, resource: str, kind: str | None) -> dict[str, str]:
    """Return hooks.probe_resource; for a `cpu` resource it has no case for, say so instead."""
    try:
        return hooks.probe_resource(resource)
    except NotImplementedError as error:
        if kind != "cpu":
            raise
        return {"probe": f"none: {error}"}


def check_condition(condition: dict[str, Any], metrics: dict[str, float]) -> bool | None:
    """Return whether the metric meets the condition, or None when it was not measured."""
    if condition["metric"] not in metrics:
        return None
    return RELATIONS[condition["relation"]](metrics[condition["metric"]], condition["value"])


def list_links(spec: dict[str, Any], attempt: str, project: str) -> list[dict[str, Any]]:
    """Return an attempt's links in kiseki: spec, tool runs, parents, retry, hypothesis."""
    target = {"tool": TOOL, "param.project": project}
    links: list[dict[str, Any]] = [
        {"rel": "attempt of", "to": {**target, "kind": "spec", "param.experiment": spec["id"]}},
        {"rel": "ran", "to": {"tag": [project, spec["id"], attempt]}},
    ]
    if spec.get("hypothesis"):
        tested = {**target, "kind": "hypothesis", "param.hypothesis": spec["hypothesis"]}
        links.append({"rel": "tests", "to": tested})
    links += [
        {"rel": "child of", "to": {**target, "kind": "experiment", "param.experiment": parent}}
        for parent in spec.get("parents") or []
    ]
    numbered = re.fullmatch(r"(\D*)(\d+)", attempt)
    if numbered and int(numbered[2]) > 1:
        previous = f"{numbered[1]}{int(numbered[2]) - 1:0{len(numbered[2])}d}"
        retried = {**target, "param.experiment": spec["id"], "param.attempt": previous}
        links.append({"rel": "retry of", "to": retried})
    return links


def set_spec_link_columns(spec_path: Path, spec: dict[str, Any]) -> None:
    """Give the spec's record, if it has none, the Links columns that compare its attempts."""
    path = spec_path.with_name("kiseki.json")
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError):
        return
    if not isinstance(record, dict) or record.get("kind") != "spec" or record.get("link_columns"):
        return
    conditions = [spec["expect"]] if spec.get("expect") else []
    conditions += spec.get("guards") or []
    metrics = [condition.get("metric") for condition in conditions]
    columns = dict.fromkeys(f"metric:{metric}" for metric in metrics if metric)
    if not columns:
        return
    first = ["id", "status", "param:resource", "param:decision", "param:verdict"]
    record["link_columns"] = [*first, *columns]
    temporary = path.with_name(f"kiseki.json.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(record, indent=2) + "\n")
    temporary.replace(path)


def name_next_attempt(project: str, experiment: str) -> str:
    """Return the attempt after the highest one the experiment has in kiseki, a01 for the first."""
    listed = subprocess.run(
        ["kiseki", "ls", f"tool={TOOL}", "kind=experiment", f"param.project={project}",
         f"param.experiment={experiment}", "--json", "--limit", "0"],
        capture_output=True, text=True, check=True,
    )
    numbers = [
        int(numbered[1])
        for row in json.loads(listed.stdout)
        if (numbered := re.fullmatch(r"\D*(\d+)", str(row["params"].get("attempt") or "")))
    ]
    return f"a{max(numbers, default=0) + 1:02d}"


def kill_group(process: subprocess.Popen[Any]) -> None:
    """SIGKILL a command's process group and wait, up to 10 s, until it is gone."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    deadline = time.monotonic() + 10
    try:
        process.wait(timeout=10)
        while time.monotonic() < deadline:
            os.killpg(process.pid, 0)
            time.sleep(0.1)
    except (subprocess.TimeoutExpired, ProcessLookupError, PermissionError):
        pass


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
    hooks: ModuleType | None = None
    kind: str | None = None
    foreign: list[str] = dataclasses.field(init=False, default_factory=list)
    tracing: threading.Event = dataclasses.field(init=False, default_factory=threading.Event)
    environment: dict[str, str] = dataclasses.field(init=False)
    record: dict[str, Any] = dataclasses.field(init=False)
    next_poll: float = dataclasses.field(init=False, default=0.0)
    section: int = dataclasses.field(init=False, default=1)
    stop_signal: int | None = dataclasses.field(init=False, default=None)
    stop_deadline: float | None = dataclasses.field(init=False, default=None)

    def __post_init__(self) -> None:
        self.environment = dict(
            os.environ,
            RUN=str(self.directory),
            EXP=self.spec["id"],
            RESOURCE=self.spec["resource"],
            ATTEMPT=self.attempt,
            WORK=str(self.project / "work" / self.spec["id"]),
        )
        if self.kind == "cpu":
            # No CUDA context: a GPU run on the same host would see it as a foreign user.
            self.environment["CUDA_VISIBLE_DEVICES"] = ""
        self.record = {
            **json.loads((self.directory / "kiseki.json").read_text()),
            "kind": "experiment",
            "name": f"{self.spec['id']} {self.attempt}",
            "build": f"{self.project.name}-{self.spec['id']}",
            "ended": None,
            "params": {
                "project": self.project.name,
                "experiment": self.spec["id"],
                "attempt": self.attempt,
                "resource": self.spec["resource"],
                **({"resource_kind": self.kind} if self.kind == "cpu" else {}),
                **({"hypothesis": self.spec["hypothesis"]} if self.spec.get("hypothesis") else {}),
            },
            "metrics": {},
            "checks": [],
            "tags": [self.project.name, self.spec["id"]],
            "links": list_links(self.spec, self.attempt, self.project.name),
            "messages": [],
            "notes": (self.spec.get("question") or "").strip(),
        }

    def start_section(self, title: str) -> None:
        """Print a section header into run.log and remember the line it is on."""
        lines, last = 0, b"\n"
        if (self.directory / LOG).is_file():
            with (self.directory / LOG).open("rb") as stream:
                for chunk in iter(lambda: stream.read(1 << 20), b""):
                    lines, last = lines + chunk.count(b"\n"), chunk[-1:]
        if last != b"\n":
            print(flush=True)
            lines += 1
        self.section = lines + 1
        print(f"== {title}", flush=True)

    def write_record(self, **changes: Any) -> None:
        """Update kiseki.json atomically; kiseki reads it again when runs are listed."""
        self.record.update(changes)
        temporary = self.directory / "kiseki.json.tmp"
        temporary.write_text(json.dumps(self.record, indent=2) + "\n")
        temporary.replace(self.directory / "kiseki.json")

    def poll_progress(self, deadline: float = math.inf) -> None:
        """Record what the progress command prints; raise Abandoned when a rule matches.

        The progress command is killed if it still runs at the stage's deadline.
        """
        progress = self.spec.get("progress")
        if not progress or time.monotonic() < self.next_poll:
            return
        every = float(progress["every"][:-1]) * SECONDS_PER_UNIT[progress["every"][-1]]
        self.next_poll = time.monotonic() + every
        measured = self.read_metrics(progress["run"], deadline)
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

    def trace_resource(self) -> None:
        """Sample the optional hooks.trace_resource now and then every poll until tracing stops.

        It runs in its own thread, so a slow or hung hook never holds up the stages. A `cpu`
        resource is not traced: the hook's foreign users are the GPU's, which it does not use.
        """
        trace = None if self.kind == "cpu" else getattr(self.hooks, "trace_resource", None)
        while trace is not None and not self.tracing.is_set():
            stage = self.record["params"].get("stage")
            entry: dict[str, Any] = {"at": make_timestamp(), "stage": stage}
            try:
                sample = trace(self.spec["resource"])
                if not isinstance(sample, dict):
                    raise TypeError(f"returned {type(sample).__name__}, not a dict")
                line = json.dumps({**entry, **sample}, default=str)
            except Exception as error:  # noqa: BLE001
                sample = {}
                line = json.dumps({**entry, "error": f"{type(error).__name__}: {error}"})
            with (self.directory / "resource_trace.jsonl").open("a") as stream:
                stream.write(line + "\n")
            foreign = sample.get("foreign") or []
            for user in [foreign] if isinstance(foreign, str) else foreign:
                self.foreign.append(f"{entry['at']} {stage}: {user}")
            self.tracing.wait(POLL_SECONDS)

    def run_command(self, command: str, timeout: str | None, watch: bool = False) -> int:
        """Run a command in the run directory and return its exit code, 124 when it timed out.

        The timeout reads like coreutils timeout's (45m, 1.5h, 600; 0 for none); when it runs out
        the command is stopped as if the runner had been sent SIGTERM.
        """
        limit = math.inf
        if timeout:
            duration = re.fullmatch(r"\s*(\d+\.?\d*|\.\d+)([smhd]?)\s*", str(timeout))
            if not duration:
                print(f"run.py: invalid timeout {timeout!r}", flush=True)
                return 125
            limit = float(duration[1]) * {"": 1, "d": 86400, **SECONDS_PER_UNIT}[duration[2]]
        deadline = time.monotonic() + (limit or math.inf)
        process = subprocess.Popen(
            ["bash", "-c", command], cwd=self.directory, env=self.environment,
            start_new_session=True,
        )
        try:
            while True:
                left = deadline - time.monotonic()
                if left <= 0 and process.poll() is None:
                    self.stop(process)
                    return 124
                try:
                    return process.wait(timeout=min(POLL_SECONDS, max(0.0, left)))
                except subprocess.TimeoutExpired:
                    if watch and time.monotonic() < deadline:
                        self.poll_progress(deadline)
        finally:
            self.stop(process)

    def stop(self, process: subprocess.Popen[Any]) -> None:
        """SIGTERM a command's process group, then SIGKILL what is left after the grace.

        The group gets until STOP_GRACE_SECONDS after the runner's first stop to exit, so its EXIT
        traps can clean up. A stop signal that arrives meanwhile is not handled again.
        """
        if process.poll() is not None:
            return
        self.stop_signal = self.stop_signal or signal.SIGTERM
        self.stop_deadline = self.stop_deadline or time.monotonic() + STOP_GRACE_SECONDS
        deadline = self.stop_deadline
        try:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                pass
            while process.poll() is not None and time.monotonic() < deadline:
                os.killpg(process.pid, 0)
                time.sleep(0.2)
        except (ProcessLookupError, PermissionError):
            pass
        kill_group(process)

    def read_metrics(self, command: str, deadline: float = math.inf) -> dict[str, float] | None:
        """Return the JSON object of numbers the metrics command prints, or None.

        A command still running at the deadline (time.monotonic) is killed and gives None.
        """
        process = subprocess.Popen(
            ["bash", "-c", command],
            cwd=self.directory,
            env=self.environment,
            stdout=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        left = None if deadline == math.inf else max(0.0, deadline - time.monotonic())
        try:
            output, _ = process.communicate(timeout=left)
        except subprocess.TimeoutExpired:
            return None
        finally:
            if process.poll() is None:
                kill_group(process)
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

    def ingest(self, directories: list[str]) -> str | None:
        """Copy the tool trees the spec names into kiseki, tagged for the run's `ran` link.

        Return why it failed, or None. Each tree's runs are named after the attempt, so a tree
        named the same in another experiment or attempt is not skipped as already imported.
        """
        tags = [self.project.name, self.spec["id"], self.attempt]
        for path in directories:
            expanded = os.path.expanduser(string.Template(path).safe_substitute(self.environment))
            if not (self.directory / expanded).is_dir():
                return f"ingest: no directory {expanded}"
            prefix = "_".join([*tags, Path(expanded).name])
            command = ["kiseki", "ingest", expanded, f"--prefix={prefix}"]
            command += [f"--tag={tag}" for tag in tags]
            print("+", " ".join(command), flush=True)
            code = subprocess.run(command, cwd=self.directory, env=self.environment).returncode
            if code:
                return f"ingest {expanded}: exit {code}"
        listed = subprocess.run(
            ["kiseki", "ls", f"tag={self.spec['id']}", f"tag={self.attempt}", "--json", "--limit",
             "0"],
            capture_output=True, text=True, check=True,
        )
        if not [row for row in json.loads(listed.stdout) if row["tool"] != TOOL]:
            return "ingest: no run of these trees is in kiseki with this attempt's tags"
        return None

    def execute(self, versions: dict[str, str]) -> tuple[int, str | None]:
        """Record provenance, run the smoke test and the stages; return exit code and failure."""
        paths = (self.spec.get("provenance") or {}).get("repos", [])
        commands = [("smoke", self.spec["smoke"])] if self.smoke else []
        commands += [(f"stage {stage['name']}", stage["run"]) for stage in self.spec["stages"]]
        self.write_record(
            host={"name": self.spec["resource"], **versions},
            provenance=[
                *(describe_path(path) for path in paths),
                describe_runner(self.environment),
                *({"role": role, "command": command} for role, command in commands),
            ],
        )

        if self.smoke:
            self.record["params"]["stage"] = "smoke"
            self.write_record()
            self.start_section("smoke")
            code = self.run_command(self.spec["smoke"], SMOKE_TIMEOUT)
            if code:
                return code, f"smoke: exit {code}"

        metrics: dict[str, float] = {}
        for index, stage in enumerate(self.spec["stages"]):
            name = stage["name"]
            self.record["params"]["stage"] = name
            self.write_record()
            if index == 0:
                threading.Thread(target=self.trace_resource, daemon=True).start()
            self.start_section(f"stage {name}")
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
        self.tracing.set()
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
        if self.foreign:
            checks.append(
                {
                    "role": "resource",
                    "rule": "nothing else used the resource during the stages",
                    "measured": "; ".join(self.foreign[:5]),
                    "holds": False,
                }
            )
        self.record["metrics"].update(metrics)
        self.write_record(checks=checks)
        if self.spec.get("ingest"):
            self.record["params"]["stage"] = "ingest"
            self.write_record()
            self.start_section("ingest")
            failure = self.ingest(self.spec["ingest"])
            if failure:
                print(failure, flush=True)
                return 1, failure
        return 0, None


def leave_launch_scope() -> str:
    """Move this process into a systemd user scope of its own; return what happened.

    A runner left in the scope of the shell that launched it (a tmux pane, an agent's app) is
    killed with that scope, setsid or not. The scope's stop timeout outlasts STOP_GRACE_SECONDS,
    so a runner whose scope is stopped still records the run and releases the claim; the stage
    then gets SIGTERM from systemd and again from the runner, which can cut its EXIT trap short.
    """
    cgroup = Path("/proc/self/cgroup")
    try:
        if not shutil.which("busctl") or "user@" not in cgroup.read_text():
            return "no systemd user manager, scope unchanged"
        unit = f"{TOOL}-runner-{os.getpid()}.scope"
        moved = subprocess.run(
            ["busctl", "--user", "call", "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
             "org.freedesktop.systemd1.Manager", "StartTransientUnit", "ssa(sv)a(sa(sv))",
             unit, "fail", "3", "PIDs", "au", "1", str(os.getpid()),
             "CollectMode", "s", "inactive-or-failed",
             "TimeoutStopUSec", "t", str((STOP_GRACE_SECONDS + 60) * 1_000_000), "0"],
            capture_output=True, text=True, check=False, timeout=30,
        )
        if moved.returncode:
            return f"scope unchanged: {moved.stderr.strip()}"
        for _ in range(50):
            if unit in cgroup.read_text():
                return f"own scope {unit}"
            time.sleep(0.1)
        return f"scope unchanged: {unit} started but the process was not moved within 5 s"
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"scope unchanged: {error}"


def stop_runner(run: Run, signum: int, _frame: Any) -> None:
    """Handle SIGTERM or SIGINT once: end the run; the running stage gets SIGTERM."""
    if run.stop_signal is None:
        run.stop_signal = signum
        sys.exit(128 + signum)


def ignore_stop_signals() -> None:
    """Ignore SIGTERM and SIGINT while the run's end is recorded and the claim released."""
    for each in (signal.SIGTERM, signal.SIGINT):
        signal.signal(each, signal.SIG_IGN)


def supervise(run: Run, versions: dict[str, str], claim: Path) -> int:
    """Detach, execute the run, record how it ended and release the claim."""
    code: int | None
    reason: str | None
    state, level = "failed", "error"
    try:
        os.setsid()
        (claim / "holder").write_text(
            f"exp={run.spec['id']} run={run.directory} host={socket.gethostname()} "
            f"pid={os.getpid()} at={make_timestamp()}\n"
        )
        log = os.open(run.directory / LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
        os.dup2(log, 1)
        os.dup2(log, 2)
        print(f"runner: {leave_launch_scope()}", flush=True)
        if run.kind == "cpu":
            checked = "hooks.list_cpu_users" if hasattr(run.hooks, "list_cpu_users") else "none"
            print(f"runner: cpu resource, no GPU checks; CUDA_VISIBLE_DEVICES empty; busy check: "
                  f"{checked}", flush=True)
        for each in (signal.SIGTERM, signal.SIGINT):
            signal.signal(each, functools.partial(stop_runner, run))
        code, reason = run.execute(versions)
        ignore_stop_signals()
        state = "failed" if code else "ok"
    except Abandoned as rule:
        ignore_stop_signals()
        state, code, level, reason = "abandoned", None, "warning", f"abandoned: {rule}"
        print(reason, flush=True)
    except SystemExit:
        code, reason = 128 + (run.stop_signal or signal.SIGTERM), "runner killed"
    except Exception as error:
        ignore_stop_signals()
        run.start_section("error")
        traceback.print_exc()
        code, reason = 1, f"{type(error).__name__}: {error}"
    ignore_stop_signals()
    message = {
        "level": level,
        "text": reason,
        "count": 1,
        "file": f"raw/{LOG}",
        "line": run.section,
    }
    run.write_record(status=state, ended=make_timestamp(), messages=[message] if reason else [])
    shutil.rmtree(claim, ignore_errors=True)
    return code or 0


def main() -> int:
    """Claim the resource and the run directory, then hand the run to a detached child."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("spec", type=Path, help="<spec directory>/<EXP>.yaml")
    parser.add_argument("attempt", nargs="?", help="default: the one after the highest in kiseki")
    parser.add_argument("--smoke", action="store_true", help="run the spec's smoke first")
    args = parser.parse_args()

    spec_path = args.spec.expanduser().resolve()
    spec = yaml.safe_load(spec_path.read_text())
    resource = spec["resource"]
    kind = read_resource_kind(resource)
    projects = Path(os.environ.get("MM_PROJECTS") or "~/research").expanduser()
    project = projects / spec.get("project", "")
    if not spec.get("project") or not project.is_dir():
        parser.error(f"the spec's project {spec.get('project')!r} is no directory in {projects}")
    args.attempt = args.attempt or name_next_attempt(project.name, spec["id"])
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H-%MZ")
    name = f"{project.name}_{spec['id']}_{args.attempt}_{stamp}"
    if args.smoke and not spec.get("smoke"):
        parser.error("--smoke: the spec has no smoke command")
    hooks = load_hooks()
    set_spec_link_columns(spec_path, spec)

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
        users = list_users(hooks, resource, kind)
        if users:
            print(f"BUSY: {resource} in use by {'; '.join(users)}")
            return 3
        versions = probe_versions(hooks, resource, kind)
        started = subprocess.run(
            ["kiseki", "start", TOOL, name], capture_output=True, text=True, check=False
        )
        if started.returncode:
            print(f"KISEKI: {started.stderr.strip()}")
            return 4
        run = Run(
            spec, args.attempt, project, Path(started.stdout.strip()), args.smoke, hooks, kind
        )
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
