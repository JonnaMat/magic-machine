"""A `kind = "cpu"` resource next to a GPU resource on the same host (scripts/run.py).

    python3 -m unittest discover tests      # needs PyYAML, like run.py
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import textwrap
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run.py"
spec = importlib.util.spec_from_file_location("run", SCRIPT)
assert spec and spec.loader
run = importlib.util.module_from_spec(spec)
sys.modules["run"] = run  # dataclasses look the module up
spec.loader.exec_module(run)

ENV_TOML = """\
[resources.ws]
host = "ws"
kind = "gpu"

[resources.ws-cpu]
host = "ws"
kind = "cpu"

[resources.ws-cpu-busy]
host = "ws"
kind = "cpu"
"""

# A GPU job holds ws; hooks.py has a case for ws only, like a hooks.py written before ws-cpu.
HOOKS = """\
import os

def _log(call):
    with open(os.environ["HOOK_CALLS"], "a") as stream:
        stream.write(call + "\\n")

def list_resource_users(resource):
    _log("list_resource_users " + resource)
    if resource == "ws":
        return ["4242, python train.py"]
    raise NotImplementedError(f"list_resource_users: no case for {resource}")

def probe_resource(resource):
    _log("probe_resource " + resource)
    if resource == "ws":
        return {"gpu": "Some GPU", "driver": "1.0"}
    raise NotImplementedError(f"probe_resource: no case for {resource}")
"""

CPU_USERS = """\

def list_cpu_users(resource):
    _log("list_cpu_users " + resource)
    return ["load 31.8 of 32 cores"] if resource == "ws-cpu-busy" else []
"""

FAKE_KISEKI = """\
#!/bin/sh
[ "$1" = start ] || exit 1
mkdir -p "$KISEKI_FAKE_STORE/$3"
echo '{"id": 1, "status": "running"}' > "$KISEKI_FAKE_STORE/$3/kiseki.json"
echo "$KISEKI_FAKE_STORE/$3"
"""


class Launch(unittest.TestCase):
    """main(): the BUSY decision and what the launch records, with stub hooks and kiseki."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root, ignore_errors=True))
        config = self.root / "config"
        config.mkdir()
        (config / "env.toml").write_text(ENV_TOML)
        (config / "hooks.py").write_text(HOOKS)
        self.projects = self.root / "projects"
        (self.projects / "demo").mkdir(parents=True)
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        (bin_dir / "kiseki").write_text(FAKE_KISEKI)
        (bin_dir / "kiseki").chmod(0o755)
        self.calls = self.root / "calls.log"
        self.calls.touch()
        for patcher in (
            mock.patch.object(run, "ENV", config / "env.toml"),
            mock.patch.object(run, "HOOKS", config / "hooks.py"),
            mock.patch.dict(os.environ, {
                "MM_PROJECTS": str(self.projects),
                "HOOK_CALLS": str(self.calls),
                "KISEKI_FAKE_STORE": str(self.root / "store"),
                "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            }),
            # The parent's side of the fork only: the detached runner is not started.
            mock.patch.object(run.os, "fork", return_value=1),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def launch(self, resource: str) -> tuple[int, str]:
        spec_path = self.projects / "demo" / f"{resource}.yaml"
        spec_path.write_text(textwrap.dedent(f"""\
            id: EXP-001
            project: demo
            resource: {resource}
            stages: [{{name: count, run: "true"}}]
        """))
        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["run.py", str(spec_path), "a01"]):
            with contextlib.redirect_stdout(output):
                code = run.main()
        return code, output.getvalue()

    def claim(self, resource: str) -> Path:
        return self.projects / ".state" / "resources" / resource

    def test_gpu_resource_is_busy_with_gpu_work_and_not_probed(self) -> None:
        code, output = self.launch("ws")
        self.assertEqual(code, 3)
        self.assertIn("BUSY: ws in use by 4242, python train.py", output)
        self.assertFalse(self.claim("ws").exists())
        self.assertEqual(self.calls.read_text().split("\n")[:-1], ["list_resource_users ws"])

    def test_cpu_resource_ignores_gpu_work_without_list_cpu_users(self) -> None:
        code, output = self.launch("ws-cpu")
        self.assertEqual(code, 0, output)
        self.assertEqual(self.calls.read_text().split("\n")[:-1], ["probe_resource ws-cpu"])
        self.assertTrue(self.claim("ws-cpu").is_dir())
        record = json.loads((Path(output.strip()) / "kiseki.json").read_text())
        self.assertEqual(record["params"]["resource"], "ws-cpu")
        self.assertEqual(record["params"]["resource_kind"], "cpu")

    def test_cpu_resource_asks_list_cpu_users(self) -> None:
        with run.HOOKS.open("a") as stream:
            stream.write(CPU_USERS)
        code, output = self.launch("ws-cpu-busy")
        self.assertEqual(code, 3)
        self.assertIn("BUSY: ws-cpu-busy in use by load 31.8 of 32 cores", output)
        self.assertFalse(self.claim("ws-cpu-busy").exists())
        self.assertEqual(self.calls.read_text().split("\n")[:-1],
                         ["list_cpu_users ws-cpu-busy"])

        code, output = self.launch("ws-cpu")
        self.assertEqual(code, 0, output)

    def test_cpu_claim_does_not_block_gpu_claim(self) -> None:
        self.assertEqual(self.launch("ws-cpu")[0], 0)
        code, output = self.launch("ws")
        self.assertEqual(code, 3)
        self.assertNotIn("held by", output)  # busy through the GPU check, not the cpu claim

    def test_resource_kind(self) -> None:
        self.assertEqual(run.read_resource_kind("ws"), "gpu")
        self.assertEqual(run.read_resource_kind("ws-cpu"), "cpu")
        self.assertIsNone(run.read_resource_kind("undeclared"))
        with mock.patch.object(run, "ENV", self.root / "missing.toml"):
            self.assertIsNone(run.read_resource_kind("ws-cpu"))
        for text in ("resources = []\n", "[resources]\nws-cpu = 1\n", "not toml ["):
            run.ENV.write_text(text)
            self.assertIsNone(run.read_resource_kind("ws-cpu"))

    def test_resource_kind_without_tomllib(self) -> None:
        errors = io.StringIO()
        with mock.patch.object(run, "tomllib", None), contextlib.redirect_stderr(errors):
            self.assertIsNone(run.read_resource_kind("ws-cpu"))
        self.assertIn("resource kinds in env.toml are ignored", errors.getvalue())


class Probe(unittest.TestCase):
    """probe_versions: a cpu resource hooks.py has no case for gives no versions, not a crash."""

    def hooks(self) -> types.ModuleType:
        module = types.ModuleType("hooks")

        def probe_resource(resource: str) -> dict[str, str]:
            raise NotImplementedError(f"probe_resource: no case for {resource}")

        module.probe_resource = probe_resource  # type: ignore[attr-defined]
        return module

    def test_cpu(self) -> None:
        versions = run.probe_versions(self.hooks(), "ws-cpu", "cpu")
        self.assertEqual(versions, {"probe": "none: probe_resource: no case for ws-cpu"})

    def test_gpu_still_raises(self) -> None:
        for kind in ("gpu", None):
            with self.assertRaises(NotImplementedError):
                run.probe_versions(self.hooks(), "ws", kind)


class Tracing(unittest.TestCase):
    """Run: a cpu run is not traced and gets no CUDA device; a GPU run is unchanged."""

    def make_run(self, resource: str, kind: str | None) -> run.Run:
        directory = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(directory, ignore_errors=True))
        (directory / "kiseki.json").write_text("{}")
        hooks = types.ModuleType("hooks")
        made = run.Run({"id": "EXP-001", "resource": resource}, "a01", directory, directory,
                       False, hooks, kind)

        def trace_resource(_resource: str) -> dict[str, object]:
            made.tracing.set()  # one sample, then stop
            return {"gpu_util": 97, "foreign": ["4242 python train.py"]}

        hooks.trace_resource = trace_resource  # type: ignore[attr-defined]
        return made

    def test_cpu_run(self) -> None:
        cpu = self.make_run("ws-cpu", "cpu")
        cpu.trace_resource()
        self.assertEqual(cpu.foreign, [])
        self.assertFalse((cpu.directory / "resource_trace.jsonl").exists())
        self.assertEqual(cpu.environment["CUDA_VISIBLE_DEVICES"], "")
        self.assertEqual(cpu.record["params"]["resource_kind"], "cpu")
        self.assertEqual(run.describe_runner(cpu.environment)["CUDA_VISIBLE_DEVICES"], "")

    def test_gpu_run(self) -> None:
        for kind in ("gpu", None):
            gpu = self.make_run("ws", kind)
            gpu.trace_resource()
            self.assertEqual(len(gpu.foreign), 1)
            self.assertIn("4242 python train.py", gpu.foreign[0])
            self.assertTrue((gpu.directory / "resource_trace.jsonl").is_file())
            self.assertNotIn("resource_kind", gpu.record["params"])
            self.assertEqual(gpu.environment.get("CUDA_VISIBLE_DEVICES"),
                             os.environ.get("CUDA_VISIBLE_DEVICES"))
            runner = run.describe_runner(gpu.environment)
            self.assertEqual(runner.get("CUDA_VISIBLE_DEVICES"),
                             os.environ.get("CUDA_VISIBLE_DEVICES"))


if __name__ == "__main__":
    unittest.main()
