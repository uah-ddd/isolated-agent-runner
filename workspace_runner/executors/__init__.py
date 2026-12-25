"""Executor registry. A new executor is one module plus one entry here; nothing else changes."""
from .base import ACCOUNT, WRITE_ONLY, Context, Executor
from .codex import CodexExecutor
from .volume import ClaudeExecutor, VolumeExecutor

DEFAULT = {cls.name: cls for cls in (ClaudeExecutor, CodexExecutor, VolumeExecutor)}
# Publication checks run agent-written code, so they always run on an agent drive. Every tracked
# resource is a drive claim of this executor.
CHECKS = VolumeExecutor.name

__all__ = ["ACCOUNT", "CHECKS", "DEFAULT", "WRITE_ONLY", "ClaudeExecutor", "CodexExecutor", "Context", "Executor",
           "VolumeExecutor"]
