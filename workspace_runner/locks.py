"""Process-lifetime file locks; the OS releases them if the holder crashes."""
from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path
from typing import Iterator

from .errors import PreconditionError


def _acquire(handle) -> None:
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _release(handle) -> None:
    handle.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def lock(path: Path, wait_seconds: float = 0) -> Iterator[None]:
    """Exclusive lock on path; raises PreconditionError if still busy after wait_seconds."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        # msvcrt locks a byte range, so the file needs at least one byte.
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                _acquire(handle)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise PreconditionError(f"Resource busy: {path.stem}") from exc
                time.sleep(0.05)
        try:
            yield
        finally:
            _release(handle)
