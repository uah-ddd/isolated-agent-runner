"""Error types shared by every layer."""


class RunnerError(Exception):
    """An expected, user-facing failure; the message is shown as-is."""


class ConflictError(RunnerError):
    """The project moved underneath a job; rerun the task against the new state."""


class PreconditionError(RunnerError):
    """The project is temporarily not in a state that allows the operation.

    Examples: uncommitted files, a pending publication, a busy lock. Nothing is wrong
    with the job itself, so a ready candidate stays ready and can be retried.
    """
