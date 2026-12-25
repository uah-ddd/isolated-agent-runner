"""Executor registry. A new executor is one module plus one entry here; nothing else changes."""
from .base import ENFORCED, WRITE_ONLY, Context, Executor
from .codex import CodexExecutor
from .docker import DockerExecutor

DEFAULT = {DockerExecutor.name: DockerExecutor, CodexExecutor.name: CodexExecutor}
# Publication checks always need enforced isolation. Every tracked resource is a resource of
# this executor: the agent container of a Docker task and the containers of each check.
CHECKS = DockerExecutor.name

__all__ = ["CHECKS", "DEFAULT", "ENFORCED", "WRITE_ONLY", "CodexExecutor", "Context", "DockerExecutor", "Executor"]
