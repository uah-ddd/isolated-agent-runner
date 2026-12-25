"""Job records and the lifecycle state machine. Every state change goes through advance()."""
from __future__ import annotations

import time
import uuid

from .errors import ConflictError, PreconditionError, RunnerError

TERMINAL = frozenset({"completed", "failed", "cancelled", "conflict"})
ACTIVE = frozenset({"preparing", "running", "collecting", "validating", "publishing"})

TRANSITIONS = {
    "preparing": {"running", "validating", "failed", "conflict", "cancelled"},
    "running": {"collecting", "failed", "conflict", "cancelled"},
    "collecting": {"ready", "failed", "conflict", "cancelled"},
    "ready": {"validating", "failed", "conflict", "cancelled"},
    # validating -> validating: re-integration after the branch moved during checks.
    # validating -> ready: the project was temporarily unpublishable; the candidate is intact.
    "validating": {"validating", "ready", "publishing", "failed", "conflict", "cancelled"},
    "publishing": {"completed", "needs_recovery"},
    "needs_recovery": {"completed"},
}


def new_job(*, module: str, base: str, branch: str, backend: str, isolation: str,
            command: list[str], image: str, timeout: float | None = None, **extra) -> dict:
    job = {"id": uuid.uuid4().hex, "module": module, "state": "preparing", "baseCommit": base,
           "branch": branch, "createdAt": time.time(), "command": list(command), "image": image,
           "backend": backend, "isolation": isolation, "resources": [], "inputReceipts": []}
    if timeout is not None:
        job["timeout"] = timeout
    job.update(extra)
    return job


def advance(store, job: dict, state: str, **fields) -> dict:
    """Apply a legal transition (or a same-state field update of a terminal job) and persist it."""
    current = job["state"]
    if state != current and state not in TRANSITIONS.get(current, ()):
        raise RunnerError(f"Illegal job transition: {current} -> {state}")
    job.update(fields)
    job["state"] = state
    store.put(job)
    return job


def failure_state(job: dict, exc: BaseException) -> str:
    """Where a job lands when an operation on it raises exc."""
    if job["state"] == "publishing":
        return "needs_recovery"  # the ref may already have moved; only recover() may decide
    if isinstance(exc, PreconditionError) and job["state"] in {"ready", "validating"}:
        return "ready"
    if isinstance(exc, ConflictError):
        return "conflict"
    return "failed"


def fail(store, job: dict, exc: BaseException) -> None:
    advance(store, job, failure_state(job, exc), error=str(exc) or type(exc).__name__)
