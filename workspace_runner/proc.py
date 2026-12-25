"""External processes: one place for timeouts, log capture and process-tree termination."""
from __future__ import annotations

import os
import signal
import subprocess
from pathlib import Path

from .errors import RunnerError

DEFAULT_TIMEOUT = 60


def run(args: list[str], *, cwd=None, data: bytes | None = None, env: dict | None = None,
        timeout: float = DEFAULT_TIMEOUT, check: bool = True) -> subprocess.CompletedProcess:
    """Run a short command with captured output. Every call has a timeout."""
    try:
        result = subprocess.run(args, cwd=cwd, input=data, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RunnerError(f"Command failed ({args[0]}): {exc}") from exc
    if check and result.returncode:
        detail = result.stderr.decode("utf-8", "replace")[-4000:]
        raise RunnerError(f"Command failed ({args[0]}, exit {result.returncode}): {detail}")
    return result


def run_logged(args: list[str], log: Path, *, timeout: float, label: str, cwd=None,
               data: bytes | None = None, new_group: bool = False, grace: float = 0.0,
               before_stop=None) -> int:
    """Run a long task with stdout+stderr written straight to a host file; return its exit code.

    Writing to a file (not a pipe) keeps every byte even if the task floods its output.
    On timeout or interruption, before_stop() runs first (e.g. `docker kill`), then the
    process gets `grace` seconds to exit on its own before its tree is killed.
    """
    log.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        options = {"creationflags": subprocess.CREATE_NO_WINDOW}
    else:
        options = {"start_new_session": new_group}
    with log.open("wb") as stream:
        try:
            process = subprocess.Popen(args, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL if data is None else subprocess.PIPE,
                                       **options)
        except OSError as exc:
            raise RunnerError(f"Unable to start {Path(args[0]).name}: {exc}") from exc
        try:
            process.communicate(data, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            _stop(process, before_stop, new_group, grace)
            raise RunnerError(f"{label} exceeded {timeout:g} seconds; see {log}") from exc
        except BaseException:
            _stop(process, before_stop, new_group, grace)
            raise
        return process.returncode


def _stop(process, before_stop, group, grace):
    if before_stop is not None:
        try:
            before_stop()
        except RunnerError:
            pass  # still stop the local process below
    stop_tree(process, group=group, grace=grace)


def stop_tree(process: subprocess.Popen, *, group: bool = False, grace: float = 0.0) -> None:
    """Stop a process and, where the platform allows, everything it started."""
    if process.poll() is not None:
        return
    if grace:
        try:
            process.wait(timeout=grace)
            return
        except subprocess.TimeoutExpired:
            pass
    if os.name == "nt":
        try:
            run(["taskkill", "/PID", str(process.pid), "/T", "/F"], check=False, timeout=15)
        except RunnerError:
            process.kill()
    elif group:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        process.kill()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=15)
