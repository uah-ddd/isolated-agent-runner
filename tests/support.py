"""Shared test fixtures: temporary managed projects and a local fake of the Docker executor."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

from workspace_runner import proc
from workspace_runner.errors import RunnerError
from workspace_runner.executors import ENFORCED, Context
from workspace_runner.files import read_directory, write_directory
from workspace_runner.service import Service, init_project


def fake_executor(on_execute=None):
    """A class with the Docker executor's interface that runs commands as local processes.

    It provides no isolation; isolation itself is tested against real Docker (test_docker_e2e).
    It registers as "docker", so service, publication and check logic run unchanged.
    on_execute(context, argv) runs before each command, to simulate concurrent changes.
    """
    class FakeExecutor:
        name = "docker"
        isolation = ENFORCED
        takes_prompt = False
        default_command: list = []
        tracks_resources = True
        contexts: list = []
        released: list = []

        def __init__(self, context: Context, prompt: str = "", model: str = ""):
            self.context = context
            self.root = Path(tempfile.mkdtemp(prefix="runner-fake-"))
            self.workspace = self.root / "project" / context.module
            self.modes: dict = {}
            FakeExecutor.contexts.append(context)

        def preflight(self):
            return "sha256:fake-" + self.context.image

        def prepare(self, workspace, guides):
            self.workspace.mkdir(parents=True)
            write_directory(self.workspace.parent, guides)
            write_directory(self.workspace, workspace)
            self.modes = {name: file.mode for name, file in workspace.items()}

        def execute(self, argv, timeout):
            if on_execute:
                on_execute(self.context, argv)
            argv = [sys.executable if argv[0] == "python" else argv[0], *argv[1:]]
            code = proc.run_logged(argv, self.context.log, timeout=timeout, label="Task", cwd=self.workspace)
            if code:
                raise RunnerError(f"Sandbox command exited with code {code}; see {self.context.log}")

        def collect(self):
            return read_directory(self.workspace, self.modes)

        def cleanup(self):
            shutil.rmtree(self.root, ignore_errors=True)
            return []

        @classmethod
        def release(cls, resource):
            cls.released.append(resource)
            return []

    return FakeExecutor


class Project:
    """A temporary managed project with a Service wired to a fake executor."""

    def __init__(self, modules=("identity", "orders"), on_execute=None):
        self._tmp = tempfile.TemporaryDirectory(prefix="runner-test-")
        self.root = Path(self._tmp.name) / "project"
        init_project(self.root, list(modules))
        self.fake = fake_executor(on_execute)
        self.service = Service(self.root, {"docker": self.fake})
        self.repo = self.service.repo

    def close(self):
        self._tmp.cleanup()

    def commit(self, changes: dict, message: str = "External change") -> str:
        """Commit edits made outside the runner, as a user would."""
        for name, content in changes.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode() if isinstance(content, str) else content)
        self.repo.git("add", "--all")
        self.repo.git("commit", "-m", message)
        return self.repo.head()

    def config(self) -> dict:
        return json.loads((self.root / "runner.json").read_text(encoding="utf-8"))

    def write_config(self, config: dict) -> str:
        return self.commit({"runner.json": json.dumps(config, indent=2) + "\n"}, "Change runner.json")

    def run(self, code: str, module: str = "orders", **payload) -> dict:
        request = self.service.request({"module": module, "command": ["python", "-c", code], **payload})
        return self.service.run(request)


def write(name: str, text: str) -> str:
    """Task code that writes a file (as bytes, so line endings are the same on every OS)."""
    return (f"from pathlib import Path; p=Path({name!r}); p.parent.mkdir(parents=True, exist_ok=True); "
            f"p.write_bytes({text.encode()!r})")


def add_item(item: str) -> str:
    """Task code that appends an item to the module's catalog."""
    return ("import json; from pathlib import Path; p=Path('catalog.json'); v=json.loads(p.read_text()); "
            f"v['items'].append({item!r}); p.write_bytes((json.dumps(v, indent=2)+chr(10)).encode())")
