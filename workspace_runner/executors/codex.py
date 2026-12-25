"""Local Codex executor: native `codex exec` on a temporary copy of the module.

Codex's own sandbox confines writes to the copy. Reads are not confined, so the task view
is a convention the prompt asks for, not an enforced boundary (isolation "write-only").
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import ClassVar

from .. import proc
from ..errors import RunnerError
from ..files import File, check_files, read_directory, write_directory
from ..skills import inquiry_files
from .base import WRITE_ONLY, Context

SKILL_DIR = ".skills/inquiry"  # beside the module; the leading dot cannot clash with a module name
SCRIPT_SHIMS = {".cmd", ".bat", ".ps1"}  # never run through a shell: the prompt is untrusted text


def find_codex() -> list[str]:
    """The argv prefix that starts a native Codex CLI."""
    explicit = os.environ.get("MODULE_RUNNER_CODEX")
    if explicit:
        path = Path(explicit)
        if not path.is_file() or path.suffix.lower() in SCRIPT_SHIMS:
            raise RunnerError("MODULE_RUNNER_CODEX must point to a native Codex executable")
        return [str(path.resolve())]
    native = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if native and Path(native).suffix.lower() not in SCRIPT_SHIMS:
        return [native]
    shim = shutil.which("codex.cmd") if os.name == "nt" else None
    if shim:
        # npm installs a .cmd shim; use the bundled binary (or node + script) behind it.
        package = Path(shim).parent / "node_modules" / "@openai" / "codex"
        binaries = sorted(package.glob("node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe"))
        if binaries:
            return [str(binaries[0])]
        script, node = package / "bin" / "codex.js", shutil.which("node")
        if node and script.is_file():
            return [node, str(script)]
    raise RunnerError("未找到本机 Codex CLI，请先安装 Codex 或设置 MODULE_RUNNER_CODEX")


_status_lock = threading.Lock()
_status: tuple[float, dict] | None = None


def status(refresh: bool = False) -> dict:
    """Availability and login state for the dashboard, cached for 30 seconds."""
    global _status
    with _status_lock:
        if not refresh and _status and time.monotonic() - _status[0] < 30:
            return dict(_status[1])
        try:
            executable = find_codex()
            version = proc.run(executable + ["--version"], timeout=10).stdout.decode("utf-8", "replace").strip()
            authenticated = proc.run(executable + ["login", "status"], check=False, timeout=10).returncode == 0
            value = {"available": True, "version": version, "authenticated": authenticated,
                     "authStatus": "已登录" if authenticated else "未登录；自定义 provider 配置可能另有认证", "error": ""}
        except RunnerError as exc:
            value = {"available": False, "version": "", "authenticated": False, "authStatus": "不可用", "error": str(exc)}
        _status = (time.monotonic(), value)
        return dict(value)


def build_command(executable: list[str], workspace: Path, response: Path, model: str = "") -> list[str]:
    argv = [*executable, "exec", "--json", "--color", "never", "--ephemeral",
            "--skip-git-repo-check", "--sandbox", "workspace-write",
            "-c", 'approval_policy="never"', "-C", str(workspace),
            "--output-last-message", str(response)]
    if model:
        argv += ["--model", model]
    return argv + ["-"]  # "-": the prompt comes from stdin


def instructions(module: str, workspace: Path) -> str:
    skill = workspace.parent / SKILL_DIR / "SKILL.md"
    return (
        f"You own module {module}. Work only in the current module directory. "
        f"Your absolute module directory is {workspace}. Use it explicitly for shell commands "
        "if shell initialization changes the working directory. "
        "The parent directory contains public interface documents of allowed modules. "
        "Read those documents when needed; do not modify them or browse unrelated host files. "
        "Preserve the public interface contract; edit interface.inquiry.md for interface changes. "
        "Record dependency intent in dependencies.inquiry.md. "
        f"Before writing or changing any .inquiry.md file, read the Inquiry skill at {skill} and follow it; "
        "mark a question 通过 only after actually running its check. Do not run Git publication commands. "
        "The runner will collect your module files and handle validation and publication.\n\n"
    )


class CodexExecutor:
    name: ClassVar[str] = "codex-local"
    isolation: ClassVar[str] = WRITE_ONLY
    takes_prompt: ClassVar[bool] = True
    default_command: ClassVar[list[str]] = ["codex", "exec"]
    tracks_resources: ClassVar[bool] = False  # a temporary directory, removed by cleanup()

    def __init__(self, context: Context, prompt: str = "", model: str = ""):
        self.context, self.prompt, self.model = context, prompt, model
        self.response = context.folder / "response.txt"
        self.temp: Path | None = None
        self.guides: dict[str, File] = {}
        self.modes: dict[str, str] = {}

    def preflight(self) -> str:
        find_codex()
        return "local copy"

    def prepare(self, workspace: dict[str, File], guides: dict[str, File]) -> None:
        check_files(workspace)
        check_files(guides)
        self.temp = Path(tempfile.mkdtemp(prefix="module-runner-codex-"))
        self.project = self.temp / "project"
        self.workspace = self.project / self.context.module
        self.workspace.mkdir(parents=True)
        write_directory(self.project, guides)
        write_directory(self.workspace, workspace)
        skill = self.project / SKILL_DIR
        skill.mkdir(parents=True)
        write_directory(skill, inquiry_files())
        self.guides = guides
        self.modes = {name: file.mode for name, file in workspace.items()}

    def execute(self, argv: list[str], timeout: float) -> None:
        actual = build_command(find_codex(), self.workspace, self.response, self.model)
        launch = {"backend": self.name, "workspace": str(self.workspace), "command": actual}
        (self.context.folder / "codex-launch.json").write_text(json.dumps(launch, indent=2), encoding="utf-8")
        # The native CLI reads the user's own config and credentials; the prompt goes to stdin.
        prompt = (instructions(self.context.module, self.workspace) + self.prompt).encode("utf-8")
        code = proc.run_logged(actual, self.context.log, timeout=timeout, label="Codex task",
                               cwd=self.workspace, data=prompt, new_group=True)
        if code:
            raise RunnerError(f"Codex exited with code {code}; see task logs for authentication or provider errors")
        # The CLI can exit 0 after a failed turn, so success must be stated explicitly.
        completed = False
        with self.context.log.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                kind = event.get("type") if isinstance(event, dict) else None
                if kind == "turn.failed":
                    raise RunnerError("Codex turn failed; see task logs")
                completed = completed or kind == "turn.completed"
        if not completed:
            raise RunnerError("Codex did not emit a completed turn; no changes were collected")

    def collect(self) -> dict[str, File]:
        for name, original in self.guides.items():
            path = self.project / name
            if path.is_symlink() or not path.is_file() or path.read_bytes() != original.content:
                raise RunnerError("A public guide outside the module was changed")
        return read_directory(self.workspace, self.modes)

    def cleanup(self) -> list[str]:
        if self.temp is None:
            return []
        try:
            shutil.rmtree(self.temp)
        except OSError as exc:
            return [str(exc)]
        return []

    @classmethod
    def release(cls, resource: str) -> list[str]:
        return []
