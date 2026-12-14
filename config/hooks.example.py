"""Machine-specific steps of scripts/run.py; setup copies this next to env.toml as hooks.py."""

from __future__ import annotations


def list_resource_users(resource: str) -> list[str]:
    """Return what else is using the resource right now, one line each; empty when it is free."""
    raise NotImplementedError("list_resource_users")


def probe_resource(resource: str) -> dict[str, str]:
    """Return the versions and settings (clocks, power mode) a baseline and a variant measured
    on this resource must share."""
    raise NotImplementedError("probe_resource")


# Resources with `kind = "cpu"` in env.toml (a CPU-only resource on a host that also has a GPU
# resource): run.py does not call list_resource_users or trace_resource for them, since those
# report the GPU's users. It calls probe_resource (raise NotImplementedError for a cpu resource
# with no case: the run records no versions) and, if defined, list_cpu_users; without it, only
# the resource's own claim is checked. The GPU resource on the same host must then count only GPU
# users in list_resource_users and trace_resource, or a cpu run blocks and invalidates GPU runs.
# def list_cpu_users(resource: str) -> list[str]:
#     """Return what else is loading the CPUs a cpu resource needs; empty when it may start."""
#     if resource == "ws-cpu":  # this machine; for an ssh host read `ssh <host> cat /proc/loadavg`
#         import os
#         load = os.getloadavg()[0]
#         return [f"load average {load:.1f}"] if load > 0.5 * os.cpu_count() else []
#     raise NotImplementedError(f"list_cpu_users: no case for {resource}")


# Optional: run.py calls it about once a minute while a stage runs and writes each sample to
# resource_trace.jsonl; any `foreign` entry fails the run's `resource` check.
# def trace_resource(resource: str) -> dict:
#     """Return load, clocks and temperatures now, and `foreign`: other users, one line each."""
