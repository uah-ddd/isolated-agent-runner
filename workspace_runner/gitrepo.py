"""Git plumbing for a managed project. Mechanism only; policy lives in publication/service."""
from __future__ import annotations

import os
from pathlib import Path

from . import proc
from .errors import ConflictError, PreconditionError, RunnerError
from .files import MAX_FILE, MODES, File, check_files, safe_path

MANAGED_KEY = "moduleRunner.managed"


def clean_env(extra: dict | None = None) -> dict:
    """Ignore the user's Git environment, global/system config and identity."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
                "GIT_AUTHOR_NAME": "Module Runner", "GIT_AUTHOR_EMAIL": "runner@localhost",
                "GIT_COMMITTER_NAME": "Module Runner", "GIT_COMMITTER_EMAIL": "runner@localhost"})
    env.update(extra or {})
    return env


class Repository:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        dot_git = self.root / ".git"
        # A private .git directory is required: no worktrees, no linked or shared repositories.
        if not dot_git.is_dir() or dot_git.is_symlink():
            raise RunnerError("Expected a managed project created with 'init'")
        self.state = dot_git / "module-runner"
        self.hooks = self.state / "empty-hooks"
        if self.git("config", "--local", "--get", MANAGED_KEY, check=False).stdout.strip() != b"true":
            raise RunnerError("Refusing to write an unmanaged repository; use init for a separate project")
        self.hooks.mkdir(parents=True, exist_ok=True)

    @classmethod
    def create(cls, root: Path, message: str) -> "Repository":
        """Turn a directory of files into a managed repository with one commit."""
        root = Path(root).resolve()
        proc.run(["git", "init", "-b", "main", str(root)], env=clean_env())
        proc.run(["git", "-c", f"safe.directory={root}", "-C", str(root), "config", "--local", MANAGED_KEY, "true"],
                 env=clean_env())
        repo = cls(root)
        repo.git("add", "--all")
        repo.git("commit", "-m", message)
        return repo

    def git(self, *args, data: bytes | None = None, env: dict | None = None, check: bool = True):
        # safe.directory: the project owner may differ from the sandbox user running the CLI.
        options = ["git", "-c", f"safe.directory={self.root}", "-c", "core.autocrlf=false",
                   "-c", "core.filemode=false", "-c", "core.fsmonitor=false", "-c", "commit.gpgsign=false",
                   "-c", f"core.hooksPath={self.hooks}"]
        return proc.run(options + list(args), cwd=self.root, data=data, env=clean_env(env), check=check)

    def head(self) -> str:
        return self.git("rev-parse", "HEAD").stdout.decode().strip()

    def branch(self) -> str:
        return self.git("symbolic-ref", "HEAD").stdout.decode().strip()

    def clean(self) -> None:
        status = self.git("status", "--porcelain=v1", "--untracked-files=all", "--ignored=matching").stdout
        if status:
            raise PreconditionError("Managed project contains uncommitted/ignored files; preserved without publishing:\n"
                                    + status.decode("utf-8", "replace")[:2000])

    def paths(self, commit: str) -> list[str]:
        raw = self.git("ls-tree", "-r", "--name-only", "-z", commit).stdout
        return [p.decode("utf-8") for p in raw.split(b"\0") if p]

    def files(self, commit: str) -> dict[str, File]:
        """Every file of a commit, after type, path, collision and size checks."""
        result = {}
        for entry in self.git("ls-tree", "-r", "-l", "-z", commit).stdout.split(b"\0"):
            if not entry:
                continue
            metadata, raw_path = entry.split(b"\t", 1)
            mode, kind, oid, size = (part.decode() for part in metadata.split())
            path = safe_path(raw_path.decode("utf-8"))
            if kind != "blob" or mode not in MODES:
                raise RunnerError(f"Unsupported Git entry: {path} ({mode})")
            if int(size) > MAX_FILE:
                raise RunnerError(f"Git blob exceeds the 4 MiB limit: {path}")
            result[path] = File(self.git("cat-file", "blob", oid).stdout, mode)
        check_files(result)
        return result

    def build_commit(self, index: Path, base: str, updates: dict[str, File], message: str,
                     remove_prefix: str = "") -> str:
        """Commit base + updates through a private index; the checkout and its index are untouched."""
        check_files(updates)
        env = {"GIT_INDEX_FILE": str(index)}
        index.parent.mkdir(parents=True, exist_ok=True)
        if index.exists():
            index.unlink()
        self.git("read-tree", base, env=env)
        if remove_prefix:
            for name in self.paths(base):
                if name.startswith(remove_prefix):
                    self.git("update-index", "--force-remove", "--", name, env=env)
        for name, file in updates.items():
            oid = self.git("hash-object", "-w", "--stdin", data=file.content).stdout.decode().strip()
            self.git("update-index", "--add", "--cacheinfo", file.mode, oid, name, env=env)
        tree = self.git("write-tree", env=env).stdout.decode().strip()
        return self.git("commit-tree", tree, "-p", base, "-m", message).stdout.decode().strip()

    def keep(self, job_id: str, commit: str) -> None:
        """Pin a candidate under refs/module-runner so it survives whatever happens to the job."""
        self.git("update-ref", f"refs/module-runner/jobs/{job_id}", commit)

    def integrate(self, current: str, candidate: str, base: str, message: str) -> str:
        """Three-way merge of candidate onto current. On conflict nothing changes."""
        if current == base:
            return candidate
        result = self.git("merge-tree", "--write-tree", current, candidate, check=False)
        if result.returncode:
            raise ConflictError("Git three-way merge failed; candidate retained:\n"
                                + result.stdout.decode("utf-8", "replace")[:3000])
        tree = result.stdout.splitlines()[0].decode()
        return self.git("commit-tree", tree, "-p", current, "-p", candidate, "-m", message).stdout.decode().strip()

    def changed_paths(self, old: str, new: str) -> list[str]:
        raw = self.git("diff-tree", "--no-commit-id", "--name-only", "-r", "-z", old, new).stdout
        return [safe_path(p.decode("utf-8")) for p in raw.split(b"\0") if p]

    def publish_ref(self, branch: str, old: str, new: str) -> None:
        """Compare-and-swap the branch from old to new."""
        if self.branch() != branch:
            raise ConflictError("The managed branch changed while the task was running")
        self.git("update-ref", branch, new, old)

    def materialize(self, old: str, new: str) -> None:
        """Move a clean checkout from old to new."""
        self.git("read-tree", "-u", "-m", old, new)
        self.clean()

    def recover_materialization(self, old: str, new: str) -> None:
        """Finish an interrupted checkout, only over files holding exactly the old or new content."""
        before, after = self.files(old), self.files(new)
        actual = {}
        for directory, dirs, names in os.walk(self.root, followlinks=False):
            parent = Path(directory)
            if parent == self.root:
                dirs[:] = [name for name in dirs if name != ".git"]
            if any((parent / name).is_symlink() for name in dirs + names):
                raise RunnerError("Recovery stopped: unexpected filesystem link")
            for name in names:
                path = parent / name
                rel = path.relative_to(self.root).as_posix()
                if rel not in before and rel not in after:
                    raise RunnerError(f"Recovery preserved an unexpected file: {rel}")
                if path.stat().st_size > MAX_FILE:
                    raise RunnerError(f"Recovery preserved an oversized file: {rel}")
                actual[rel] = path.read_bytes()
        for name in set(before) | set(after):
            allowed = {f.content for f in (before.get(name), after.get(name)) if f is not None}
            if name not in before or name not in after:
                allowed.add(None)
            if actual.get(name) not in allowed:
                raise RunnerError(f"Recovery preserved an independently modified file: {name}")
        self.git("read-tree", "--reset", "-u", new)
        self.clean()
