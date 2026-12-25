"""File records, path safety and output budgets: the single definition used everywhere."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import stat
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from .errors import RunnerError

MAX_FILE = 4 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
MAX_FILES = 1000
MAX_ENTRIES = 4000
MODES = ("100644", "100755")

_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_UNSAFE_CHARS = re.compile(r'[<>:"|?*\x00-\x1f\x7f]')
# Runtime caches and credential stores never belong in a published module.
_FORBIDDEN_PARTS = {".env", ".aws", ".ssh", ".codex", "node_modules", "__pycache__", ".venv"}


@dataclass(frozen=True)
class File:
    content: bytes
    mode: str = "100644"

    def encoded(self) -> dict:
        return {"data": base64.b64encode(self.content).decode("ascii"), "mode": self.mode}

    @classmethod
    def decode(cls, value) -> "File":
        if not isinstance(value, dict) or value.get("mode") not in MODES:
            raise RunnerError("Invalid file record or mode")
        try:
            return cls(base64.b64decode(value["data"], validate=True), value["mode"])
        except (KeyError, ValueError, TypeError) as exc:
            raise RunnerError("Invalid file content") from exc


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def safe_path(value: str) -> str:
    """Accept portable relative paths only; never normalize traversal away."""
    if not isinstance(value, str) or not value or "\\" in value:
        raise RunnerError(f"Invalid relative path: {value!r}")
    for part in value.split("/"):
        unsafe = (
            part in ("", ".", "..")
            or part != part.rstrip(" .")
            or _UNSAFE_CHARS.search(part)
            or part.casefold() == ".git"
            or part.split(".")[0].upper() in _RESERVED
            or unicodedata.normalize("NFC", part) != part
        )
        if unsafe:
            raise RunnerError(f"Unsafe path: {value!r}")
    return value


def check_paths(paths) -> None:
    """Reject unsafe paths, case-insensitive aliases and file/directory collisions."""
    files = set(paths)
    seen: dict[str, str] = {}
    for path in files:
        safe_path(path)
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            key = prefix.casefold()
            if key in seen and seen[key] != prefix:
                raise RunnerError(f"Case-colliding paths: {prefix}, {seen[key]}")
            seen[key] = prefix
            if i < len(parts) and prefix in files:
                raise RunnerError(f"File/directory collision: {prefix}")


def check_files(files: dict[str, File]) -> None:
    check_paths(files)
    if len(files) > MAX_FILES or sum(len(f.content) for f in files.values()) > MAX_TOTAL:
        raise RunnerError("File count or total size exceeds the MVP output budget")
    for name, file in files.items():
        if len(file.content) > MAX_FILE:
            raise RunnerError(f"File exceeds 4 MiB: {name}")
        if file.mode not in MODES:
            raise RunnerError(f"Unsupported file type: {name}")
        if any(part.casefold() in _FORBIDDEN_PARTS for part in name.split("/")):
            raise RunnerError(f"Runtime/cache/credential path cannot be published: {name}")


def is_link(info: os.stat_result) -> bool:
    """A symlink, or on Windows any reparse point (junctions included)."""
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return stat.S_ISLNK(info.st_mode) or bool(reparse)


def write_directory(root: Path, files: dict[str, File]) -> None:
    for name, file in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(file.content)
        if os.name != "nt":
            path.chmod(0o755 if file.mode == "100755" else 0o644)


def read_directory(root: Path, known_modes: dict[str, str] | None = None) -> dict[str, File]:
    """Collect regular files below root; links, hard links and special files are refused.

    Windows has no executable bit, so there the mode recorded when seeding is kept.
    """
    result: dict[str, File] = {}
    total = visited = 0
    for folder, dirs, names in os.walk(root, followlinks=False):
        for name in dirs + names:
            path = Path(folder) / name
            visited += 1
            if visited > MAX_ENTRIES:
                raise RunnerError("Too many workspace entries")
            info = path.lstat()
            if is_link(info):
                raise RunnerError("Filesystem links cannot be collected")
            if stat.S_ISDIR(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise RunnerError("Special files and hard links cannot be collected")
            total += info.st_size
            if info.st_size > MAX_FILE or total > MAX_TOTAL or len(result) >= MAX_FILES:
                raise RunnerError("Workspace output exceeds the MVP file budget")
            rel = path.relative_to(root).as_posix()
            if os.name == "nt":
                mode = (known_modes or {}).get(rel, "100644")
            else:
                mode = "100755" if info.st_mode & 0o111 else "100644"
            result[rel] = File(path.read_bytes(), mode)
    check_files(result)
    return result


def dump_json(path: Path, value) -> None:
    """Write JSON atomically with LF endings: readers see the old or the new file, never half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_bytes((json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    os.replace(temp, path)
