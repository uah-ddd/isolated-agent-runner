"""Docker executor: the task runs in a network-less Linux container that sees only its view."""
from __future__ import annotations

import json
from pathlib import Path
from typing import ClassVar

from .. import proc
from ..errors import RunnerError
from ..files import File, check_files
from ..templates import DEFAULT_IMAGE
from .base import ENFORCED, Context
from .docker_scripts import EXPORT, LIMITS, SEED


def docker(*args: str, data: bytes | None = None, timeout: float = proc.DEFAULT_TIMEOUT, check: bool = True):
    """Every Docker CLI call goes through here."""
    return proc.run(["docker", *args], data=data, timeout=timeout, check=check)


def attach_command(container: str) -> list[str]:
    return ["docker", "start", "--attach", container]


class DockerExecutor:
    name: ClassVar[str] = "docker"
    isolation: ClassVar[str] = ENFORCED
    takes_prompt: ClassVar[bool] = False
    default_command: ClassVar[list[str]] = []
    tracks_resources: ClassVar[bool] = True
    stop_grace: ClassVar[float] = 10.0  # after `docker kill`, let the attached client drain output

    def __init__(self, context: Context, prompt: str = "", model: str = ""):
        self.context = context
        self.image = context.image
        prefix = "module-runner-" + context.resource
        self.container, self.helper_name = prefix + "-agent", prefix + "-helper"
        self.workspace, self.guides = prefix + "-workspace", prefix + "-guides"

    @staticmethod
    def doctor(images=()) -> dict:
        """A Linux engine, and every listed image present locally, by ID."""
        if docker("info", "--format", "{{.OSType}}", timeout=20).stdout.strip() != b"linux":
            raise RunnerError("The first version requires a Linux Docker engine")
        found, missing = {}, []
        for image in images:
            result = docker("image", "inspect", "--format", "{{.Id}}", image, check=False, timeout=20)
            if result.returncode:
                missing.append(image)
            else:
                found[image] = result.stdout.decode().strip()
        if missing:
            raise RunnerError(f"Docker image not found locally: {', '.join(missing)}. Nothing is downloaded "
                              f"automatically: build {DEFAULT_IMAGE} with `python tools/build_image.py`, "
                              "pull or build any other image yourself")
        return {"docker": "available", "containerOS": "linux", "images": found}

    def preflight(self) -> str:
        """Pin the image by ID. The host owner pulls or builds images; nothing is downloaded here."""
        self.image = self.doctor([self.image])["images"][self.image]
        return self.image

    def prepare(self, workspace: dict[str, File], guides: dict[str, File]) -> None:
        check_files(workspace)
        check_files(guides)
        for volume in (self.workspace, self.guides):
            docker("volume", "create", "--label", "module-runner=true", volume)
        self._helper(SEED, {"module": self.context.module,
                            "workspace": {k: v.encoded() for k, v in workspace.items()},
                            "guides": {k: v.encoded() for k, v in guides.items()}})

    def execute(self, argv: list[str], timeout: float) -> None:
        if not argv or not all(isinstance(arg, str) and arg and "\0" not in arg for arg in argv):
            raise RunnerError("Expected a nonempty command argument list")
        module = self.context.module
        docker("create", "--name", self.container, "--label", "module-runner=true",
               "--user", "1000:1000", "--network", "none", "--read-only", "--cap-drop", "ALL",
               "--security-opt", "no-new-privileges", "--pids-limit", "128", "--memory", "256m", "--cpus", "1",
               "--log-driver", "local", "--log-opt", "max-size=1m", "--log-opt", "max-file=2",
               "--tmpfs", "/tmp:rw,nosuid,nodev,size=64m,mode=1777",
               "--tmpfs", "/home/agent:rw,nosuid,nodev,size=16m,uid=1000,gid=1000,mode=0700",
               "--env", "HOME=/home/agent", "--env", "PYTHONDONTWRITEBYTECODE=1",
               "--mount", f"type=volume,src={self.guides},dst=/project,readonly",
               "--mount", f"type=volume,src={self.workspace},dst=/project/{module}",
               "--workdir", f"/project/{module}", f"--entrypoint={argv[0]}", self.image, *argv[1:])
        try:
            # Attach before start, so the host log holds every byte whatever Docker's log rotation does.
            attached = proc.run_logged(attach_command(self.container), self.context.log, timeout=timeout,
                                       label="Task", grace=self.stop_grace, before_stop=self._kill)
            exit_code = self._exit_code()
            if exit_code != 0:
                raise RunnerError(f"Sandbox command exited with code {exit_code}; see {self.context.log}")
            if attached:
                raise RunnerError(f"Container output attachment failed with code {attached}; see {self.context.log}")
        finally:
            try:
                docker("rm", "-f", self.container, check=False, timeout=15)
            except RunnerError:
                pass  # cleanup() tries again; recovery reports anything left behind

    def collect(self) -> dict[str, File]:
        result = self._helper(EXPORT, LIMITS, read_only=True)
        try:
            outputs = {name: File.decode(value) for name, value in json.loads(result.stdout).items()}
        except (ValueError, TypeError, AttributeError) as exc:
            raise RunnerError("Malformed output from sandbox exporter") from exc
        check_files(outputs)
        return outputs

    def cleanup(self) -> list[str]:
        errors = []
        for name in (self.container, self.helper_name):
            result = docker("rm", "-f", name, check=False)
            if result.returncode and b"No such container" not in result.stderr:
                errors.append(result.stderr.decode("utf-8", "replace"))
        for volume in (self.workspace, self.guides):
            result = docker("volume", "rm", volume, check=False)
            if result.returncode and b"no such volume" not in result.stderr.lower():
                errors.append(result.stderr.decode("utf-8", "replace"))
        return errors

    @classmethod
    def release(cls, resource: str) -> list[str]:
        return cls(Context(resource, "", "", Path(), Path())).cleanup()

    def _helper(self, script: str, payload, *, read_only: bool = False):
        workspace = f"type=volume,src={self.workspace},dst=/workspace" + (",readonly" if read_only else "")
        # --user 0:0: the helpers set ownership, so they must not inherit a non-root USER from the image.
        args = ["run", "--rm", "--name", self.helper_name, "-i", "--user", "0:0", "--network", "none", "--read-only",
                "--pids-limit", "32", "--memory", "128m", "--cpus", "1",
                "--security-opt", "no-new-privileges", "--cap-drop", "ALL", "--mount", workspace]
        if not read_only:
            args += ["--cap-add", "CHOWN", "--cap-add", "FOWNER", "--mount", f"type=volume,src={self.guides},dst=/guides"]
        return docker(*args, "--entrypoint", "python", self.image, "-c", script, data=json.dumps(payload).encode())

    def _kill(self) -> None:
        docker("kill", self.container, check=False, timeout=15)

    def _exit_code(self) -> int:
        result = docker("inspect", "--format", "{{json .State}}", self.container)
        try:
            state = json.loads(result.stdout)
            if not isinstance(state, dict) or state.get("Running") is not False or type(state.get("ExitCode")) is not int:
                raise ValueError("Container did not report a stopped state and exit code")
        except (ValueError, TypeError) as exc:
            raise RunnerError("Unable to observe container completion; see " + str(self.context.log)) from exc
        return state["ExitCode"]
