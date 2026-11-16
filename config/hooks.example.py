"""Machine-specific steps of scripts/run.py; setup copies this next to env.toml as hooks.py."""

from __future__ import annotations


def list_resource_users(resource: str) -> list[str]:
    """Return what else is using the resource right now, one line each; empty when it is free.

    A Slurm resource is usually shared and never idle, so count only your own jobs of this
    resource: scripts/slurm_job.sh names them ro.<resource>.<name>, e.g.
    squeue -h -u $USER -t PENDING,RUNNING -o '%i %u %P %j' | awk 'index($4, "ro.<resource>.") == 1'
    """
    raise NotImplementedError("list_resource_users")


def probe_resource(resource: str) -> dict[str, str]:
    """Return the versions a baseline and a variant measured on this resource must share."""
    raise NotImplementedError("probe_resource")
