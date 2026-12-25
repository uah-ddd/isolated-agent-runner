"""The executor protocol: how one task runs on a copy of one module."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Protocol

from ..files import File

ENFORCED = "enforced"      # the sandbox itself prevents reading anything outside the task view
WRITE_ONLY = "write-only"  # writes are confined; read restrictions rely on the agent tool itself


@dataclass(frozen=True)
class Context:
    resource: str  # unique name for the resources of this execution
    module: str
    image: str
    folder: Path   # host folder holding the job's logs and evidence
    log: Path


class Executor(Protocol):
    name: ClassVar[str]
    isolation: ClassVar[str]
    takes_prompt: ClassVar[bool]          # a prompt-driven agent instead of a command
    default_command: ClassVar[list[str]]  # recorded as the job command when takes_prompt
    tracks_resources: ClassVar[bool]      # leaves named resources that recovery must release

    def __init__(self, context: Context, prompt: str = "", model: str = "") -> None: ...

    def preflight(self) -> str:
        """Check availability; return the immutable identity of the environment (image ID)."""

    def prepare(self, workspace: dict[str, File], guides: dict[str, File]) -> None:
        """Seed the module copy (writable) and the public guides (read-only)."""

    def execute(self, argv: list[str], timeout: float) -> None:
        """Run to completion; raise RunnerError unless the task succeeded."""

    def collect(self) -> dict[str, File]:
        """The module copy after execution, paths relative to the module."""

    def cleanup(self) -> list[str]:
        """Remove this execution's resources; report problems instead of raising."""

    @classmethod
    def release(cls, resource: str) -> list[str]:
        """Remove leftovers of an execution that never reached cleanup()."""
