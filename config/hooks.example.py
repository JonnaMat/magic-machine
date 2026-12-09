"""Machine-specific steps of scripts/run.py; setup copies this next to env.toml as hooks.py."""

from __future__ import annotations


def list_resource_users(resource: str) -> list[str]:
    """Return what else is using the resource right now, one line each; empty when it is free."""
    raise NotImplementedError("list_resource_users")


def probe_resource(resource: str) -> dict[str, str]:
    """Return the versions and settings (clocks, power mode) a baseline and a variant measured
    on this resource must share."""
    raise NotImplementedError("probe_resource")


# Optional: run.py calls it about once a minute while a stage runs and writes each sample to
# resource_trace.jsonl; any `foreign` entry fails the run's `resource` check.
# def trace_resource(resource: str) -> dict:
#     """Return load, clocks and temperatures now, and `foreign`: other users, one line each."""
