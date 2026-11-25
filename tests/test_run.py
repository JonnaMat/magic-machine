"""Tests of config/scripts/run.py: how a stopped runner stops its stage. Run: python3 -m pytest tests"""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest
import yaml

RUN_PY = Path(__file__).resolve().parents[1] / "config" / "scripts" / "run.py"
FAKE_KISEKI = """#!/bin/sh
case "$1" in
  start) mkdir -p "$KISEKI_STORE/$3" && echo '{}' > "$KISEKI_STORE/$3/kiseki.json" \\
           && echo "$KISEKI_STORE/$3" ;;
  ls) echo '[]' ;;
  *) exit 1 ;;
esac
"""
HOOKS = """
def list_resource_users(resource):
    return []

def probe_resource(resource):
    return {}
"""


def wait_for(condition, seconds: float = 30) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.1)


def stage_of(runner: int) -> int | None:
    """Return the pid of the runner's child, the stage's process group leader."""
    children = Path(f"/proc/{runner}/task/{runner}/children")
    found = children.read_text().split() if children.exists() else []
    return int(found[0]) if found else None


def commands_in_group(pgid: int) -> list[str]:
    """Return the command names of the processes in a process group."""
    names = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            text = stat.read_text()
        except OSError:
            continue
        name, rest = text[text.index("(") + 1:text.rindex(")")], text[text.rindex(")") + 2:]
        if int(rest.split()[2]) == pgid:
            names.append(name)
    return names


def group_gone(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    return False


@pytest.fixture
def launch(tmp_path):
    """Start run.py on a one-stage spec in a sandbox; return the run directory and claim."""
    bin_dir, config, projects = tmp_path / "bin", tmp_path / "config", tmp_path / "research"
    for directory in (bin_dir, config, projects / "proj", tmp_path / "store"):
        directory.mkdir(parents=True)
    (bin_dir / "kiseki").write_text(FAKE_KISEKI)
    (bin_dir / "busctl").write_text("#!/bin/sh\nexit 1\n")
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)
    (config / "env.toml").write_text("")
    (config / "hooks.py").write_text(HOOKS)
    environment = dict(
        os.environ,
        PATH=f"{bin_dir}:{os.environ['PATH']}",
        RO_ENV=str(config / "env.toml"),
        RO_PROJECTS=str(projects),
        KISEKI_STORE=str(tmp_path / "store"),
    )
    claim = projects / ".state" / "resources" / "box"
    pids: list[int] = []

    def start(stage: str, timeout: str | None = None) -> Path:
        spec = tmp_path / "EXP-001.yaml"
        spec.write_text(yaml.safe_dump({
            "id": "EXP-001", "project": "proj", "resource": "box",
            "stages": [{"name": "work", "run": stage}],
            **({"timeout": timeout} if timeout else {}),
        }))
        started = subprocess.run(
            [sys.executable, str(RUN_PY), str(spec)],
            env=environment, capture_output=True, text=True, check=True, timeout=60,
        )
        directory = Path(started.stdout.strip())
        holder = claim / "holder"
        wait_for(lambda: holder.is_file() and "pid=" in holder.read_text())
        runner = int(holder.read_text().split("pid=")[1].split()[0])
        pids.append(runner)
        wait_for(lambda: "== stage work" in (directory / "run.log").read_text())
        wait_for(lambda: stage_of(runner) is not None)
        start.stages.append(stage_of(runner))
        # bash has set its trap once it runs sleep.
        wait_for(lambda: "sleep" in commands_in_group(start.stages[-1]))
        return directory

    start.claim = claim
    start.pids = pids
    start.stages = []
    yield start
    for pid in pids + start.stages:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


@pytest.mark.parametrize("timeout", [None, "5m"])
@pytest.mark.parametrize("stopper", [signal.SIGTERM, signal.SIGINT])
@pytest.mark.parametrize("trap", ["echo cleaned > marker", "sleep 2; echo cleaned > marker"])
def test_stopped_runner_lets_the_stage_clean_up_first(launch, trap, stopper, timeout):
    directory = launch(f"trap '{trap}' EXIT; sleep 60", timeout)
    os.kill(launch.pids[0], stopper)
    wait_for(lambda: not launch.claim.exists())
    # The claim is released only after the stage's group is gone and its EXIT trap ran.
    assert group_gone(launch.stages[0])
    assert (directory / "marker").read_text() == "cleaned\n"
    record = json.loads((directory / "kiseki.json").read_text())
    assert record["status"] == "failed"
    assert record["ended"]
    assert [message["text"] for message in record["messages"]] == ["runner killed"]


@pytest.fixture
def run_module(monkeypatch):
    module_spec = importlib.util.spec_from_file_location("run_under_test", RUN_PY)
    module = importlib.util.module_from_spec(module_spec)
    monkeypatch.setitem(sys.modules, module_spec.name, module)
    module_spec.loader.exec_module(module)
    monkeypatch.setattr(module, "STOP_GRACE_SECONDS", 1)
    return module


@pytest.mark.parametrize("command", [
    "trap '' TERM; sleep 60",  # the stage ignores SIGTERM
    "(trap '' TERM; exec sleep 60) & wait",  # the stage exits, a child it left ignores SIGTERM
])
def test_stop_kills_the_group_after_the_grace(run_module, command):
    process = subprocess.Popen(["bash", "-c", command], start_new_session=True)
    time.sleep(0.5)
    owner = types.SimpleNamespace(stop_signal=None, stop_deadline=None)
    began = time.monotonic()
    run_module.Run.stop(owner, process)
    assert time.monotonic() - began < 10
    assert process.returncode is not None
    assert owner.stop_signal == signal.SIGTERM
    wait_for(lambda: group_gone(process.pid), 5)


def test_stop_leaves_a_finished_command_alone(run_module):
    process = subprocess.Popen(["true"], start_new_session=True)
    process.wait()
    owner = types.SimpleNamespace(stop_signal=None, stop_deadline=None)
    run_module.Run.stop(owner, process)
    assert owner.stop_signal is None


def test_stage_timeout_stops_the_stage_and_fails_with_124(launch):
    directory = launch("trap 'echo cleaned > marker' EXIT; sleep 60", "3s")
    wait_for(lambda: not launch.claim.exists())
    assert (directory / "marker").read_text() == "cleaned\n"
    record = json.loads((directory / "kiseki.json").read_text())
    assert record["status"] == "failed"
    assert [message["text"] for message in record["messages"]] == ["stage work: exit 124"]


def test_a_metrics_command_is_killed_at_the_deadline(run_module, tmp_path):
    owner = types.SimpleNamespace(directory=tmp_path, environment=dict(os.environ))
    began = time.monotonic()
    command = "echo $$ > pid; trap '' TERM; sleep 30; echo '{\"x\": 1}'"
    assert run_module.Run.read_metrics(owner, command, began + 1) is None
    assert time.monotonic() - began < 5
    wait_for(lambda: group_gone(int((tmp_path / "pid").read_text())), 5)
    assert run_module.Run.read_metrics(owner, "echo '{\"x\": 1}'", time.monotonic() + 5) == {"x": 1}


@pytest.mark.parametrize(("stage", "code", "seconds"), [
    ("sleep 60", 124, 6),  # timed out on time although the progress command hangs
    ("sleep 2.5; exit 3", 3, 6),  # ended in time while a progress poll ran past the deadline
])
def test_stage_timeout_holds_during_a_hung_progress_command(run_module, monkeypatch, tmp_path,
                                                            stage, code, seconds):
    monkeypatch.setattr(run_module, "POLL_SECONDS", 1)
    (tmp_path / "kiseki.json").write_text("{}")
    spec = {"id": "EXP-001", "resource": "box", "stages": [],
            "progress": {"every": "1s", "run": "sleep 100"}}
    run = run_module.Run(spec, "a01", tmp_path, tmp_path, False)
    began = time.monotonic()
    assert run.run_command(stage, "4s", watch=True) == code
    assert time.monotonic() - began < seconds
