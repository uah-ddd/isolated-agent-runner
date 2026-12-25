"""Agent-drive executors: Claude Code, or a plain command, as a restricted account on its own drive.

The account cannot open other agents' drives or any drive locked with setup_workspaces.ps1. It can
still read Windows, shared programs and any drive left unlocked, and the network is not restricted.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import ClassVar

from .. import proc, volumes
from ..errors import RunnerError
from ..files import File, check_files, dump_json, read_directory, write_directory
from ..skills import inquiry_files
from .base import ACCOUNT, Context
from .codex import SKILL_DIR, instructions

CLAUDE = Path(r"C:\ProgramData\ModuleRunner\tools\claude.exe")
PROXY = ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY")
START = ("import json,subprocess,sys;"
         "sys.exit(subprocess.run(json.load(open(sys.argv[1],encoding='utf-8'))).returncode)")


def git_bash() -> Path | None:
    """The bash.exe of Git for Windows, which Claude Code uses as its shell."""
    git = shutil.which("git")
    for parent in Path(git).resolve().parents if git else ():
        if (parent / "bin" / "bash.exe").is_file() and (parent / "cmd").is_dir():
            return parent / "bin" / "bash.exe"
    return None


class VolumeExecutor:
    """Runs a command. Also runs the publication checks of every job."""
    name: ClassVar[str] = "volume"
    isolation: ClassVar[str] = ACCOUNT
    takes_prompt: ClassVar[bool] = False
    default_command: ClassVar[list[str]] = []
    tracks_resources: ClassVar[bool] = True

    def __init__(self, context: Context, prompt: str = "", model: str = ""):
        self.context, self.prompt, self.model = context, prompt, model
        self.claim: volumes.Claim | None = None
        self.guides: dict[str, File] = {}
        self.modes: dict[str, str] = {}

    def preflight(self) -> str:
        self.claim = volumes.claim(self.context.resource)
        drive = self.claim.drive
        return f"{drive.letter}: {drive.account}"

    def prepare(self, workspace: dict[str, File], guides: dict[str, File]) -> None:
        check_files(workspace)
        check_files(guides)
        root = self.claim.drive.root
        self.project = root / "project"
        self.workspace = self.project / self.context.module
        skill = self.project / SKILL_DIR
        for folder in (root / "home", root / "tmp", self.workspace, skill):
            folder.mkdir(parents=True)
        write_directory(self.project, guides)
        write_directory(self.workspace, workspace)
        write_directory(skill, inquiry_files())
        self.guides = guides
        self.modes = {name: file.mode for name, file in workspace.items()}

    def env(self) -> dict[str, str]:
        env = volumes.base_env(self.claim.drive)
        bash = git_bash()
        tools = [str(Path(sys.executable).parent)] + ([str(bash.parent.parent / "cmd")] if bash else [])
        env["PATH"] = ";".join([*tools, env["PATH"]])
        return env

    def _run(self, argv: list[str], timeout: float, *, env: dict, label: str,
             data: bytes | None = None, sign_in: bool = False) -> int:
        drive = self.claim.drive
        command = volumes.launch_command(drive, argv, cwd=self.workspace, env=env, sign_in=sign_in)
        return proc.run_logged(command, self.context.log, timeout=timeout, label=label, data=data or b"")

    def execute(self, argv: list[str], timeout: float) -> None:
        # Windows limits the command line of a process started as another user to 1024 characters.
        command = self.claim.drive.root / "home" / "command.json"
        dump_json(command, list(argv))
        code = self._run([sys.executable, "-I", "-c", START, str(command)], timeout, env=self.env(), label="Task")
        if code:
            raise RunnerError(f"Command exited with code {code}; see {self.context.log}")

    def collect(self) -> dict[str, File]:
        for name, original in self.guides.items():
            path = self.project / name
            if path.is_symlink() or not path.is_file() or path.read_bytes() != original.content:
                raise RunnerError("A public guide outside the module was changed")
        return read_directory(self.workspace, self.modes)

    def cleanup(self) -> list[str]:
        if self.claim is None:
            return []
        held, self.claim = self.claim, None
        return held.release()

    @staticmethod
    def doctor() -> dict:
        return {"workspaces": volumes.overview(), "claudeInstalled": CLAUDE.is_file(),
                "claudeSignIn": (volumes.STATE / "claude.xml").is_file()}

    @classmethod
    def release(cls, resource: str) -> list[str]:
        return volumes.release(resource)


class ClaudeExecutor(VolumeExecutor):
    """Claude Code. Its own prompts are off because the account, not the tool, is the boundary."""
    name: ClassVar[str] = "claude-volume"
    takes_prompt: ClassVar[bool] = True
    default_command: ClassVar[list[str]] = ["claude", "--print"]

    def preflight(self) -> str:
        if not CLAUDE.is_file():
            raise RunnerError(f"Claude Code for agent accounts is missing: {CLAUDE}")
        if not self.connection() and not (volumes.STATE / "claude.xml").is_file():
            raise RunnerError("Agents have no Claude sign-in yet; run tools/set_claude_token.ps1")
        return super().preflight()

    def connection(self) -> dict[str, str]:
        """Explicit connection settings; empty means the stored sign-in. Tests point this at a local stand-in."""
        return {}

    def network(self) -> dict[str, str]:
        """The owner's proxy and extra root certificates: how to reach the model, not who is asking."""
        env = {name: os.environ[name] for name in PROXY if os.environ.get(name)}
        if any("@" in value for value in env.values()):
            raise RunnerError("The proxy address contains a password, which agents must not receive")
        extra = os.environ.get("NODE_EXTRA_CA_CERTS")
        if extra and Path(extra).is_file():
            content = Path(extra).read_bytes()  # copied, because agents cannot read the owner's files
            if b"PRIVATE KEY" in content:
                raise RunnerError("NODE_EXTRA_CA_CERTS contains a private key, which agents must not receive")
            target = self.claim.drive.root / "home" / "extra-ca.pem"
            target.write_bytes(content)
            env["NODE_EXTRA_CA_CERTS"] = str(target)
        return env

    def execute(self, argv: list[str], timeout: float) -> None:
        connection = self.connection()
        env = {**self.env(), "CLAUDE_CONFIG_DIR": str(self.claim.drive.root / "home" / ".claude"),
               "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1", **self.network(), **connection}
        bash = git_bash()
        if bash:
            env["CLAUDE_CODE_GIT_BASH_PATH"] = str(bash)
        command = [str(CLAUDE), "--print", "--output-format", "stream-json", "--verbose",
                   "--dangerously-skip-permissions", "--strict-mcp-config", "--no-session-persistence"]
        if self.model:
            command += ["--model", self.model]
        prompt = (instructions(self.context.module, self.workspace) + self.prompt).encode("utf-8")
        code = self._run(command, timeout, env=env, label="Claude task", data=prompt, sign_in=not connection)
        result = None
        with self.context.log.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict) and event.get("type") == "result":
                    result = event
        if code or result is None or result.get("is_error") or result.get("subtype") != "success":
            raise RunnerError(f"Claude Code did not finish successfully (exit {code}); see task logs")
        (self.context.folder / "response.txt").write_text(str(result.get("result", "")), encoding="utf-8")
