"""Agent drives: small volumes, each open to one restricted Windows account.

tools/setup_workspaces.ps1 creates the drives and accounts. A task claims a free drive, works on
it as that drive's account, and the drive is cleared afterwards. Everything the runner needs to
remember (locks, claims, logs) stays outside the drives, where no agent account can reach it.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import stat
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from .errors import PreconditionError, RunnerError
from .files import dump_json, is_link
from .locks import lock

STATE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ModuleRunner"
LAUNCHER = Path(__file__).resolve().parent / "launch_agent.ps1"
SYSTEM_ENTRIES = {"system volume information", "$recycle.bin"}


@dataclass(frozen=True)
class Drive:
    letter: str
    account: str
    root: Path


def drives() -> list[Drive]:
    """The drives recorded by the setup script. Account names are plain text there; passwords are not."""
    path = STATE / "agents.xml"
    if not path.is_file():
        raise RunnerError("No agent drives are set up; run tools/setup_workspaces.ps1 first")
    ns = {"p": "http://schemas.microsoft.com/powershell/2004/04"}
    found = []
    for entry in ET.parse(path).getroot().iterfind(".//p:En", ns):
        letter = entry.find("p:S[@N='Key']", ns)
        account = entry.find(".//p:S[@N='UserName']", ns)
        if letter is None or account is None:
            raise RunnerError(f"Unreadable agent drive list: {path}")
        found.append(Drive(letter.text, account.text, Path(f"{letter.text}:\\")))
    return sorted(found, key=lambda drive: drive.letter)


def volume_label(root: Path) -> str:
    buffer = ctypes.create_unicode_buffer(261)
    if not ctypes.windll.kernel32.GetVolumeInformationW(str(root), buffer, 261, None, None, None, None, 0):
        raise RunnerError(f"Agent drive is not available: {root}")
    return buffer.value


def verify(drive: Drive) -> None:
    """Refuse to use or clear anything but the volume made for this account: letters can be reassigned."""
    expected = "AGENT" + drive.account[-2:]
    if not drive.account.startswith("ModuleAgent") or volume_label(drive.root) != expected:
        raise RunnerError(f"{drive.root} is not the agent volume {expected}; it was left untouched")


def entries(drive: Drive) -> list[Path]:
    return [path for path in drive.root.iterdir() if path.name.lower() not in SYSTEM_ENTRIES]


def launch_command(drive: Drive, argv: list[str], *, cwd: Path, env: dict[str, str], sign_in: bool = False) -> list[str]:
    """The host command that runs argv as the drive's account with exactly this environment.

    All processes of the run end with the launcher, and the launcher ends with this process.
    """
    if os.name != "nt":
        raise RunnerError("Agent drives need Windows")
    spec = STATE / "launch" / f"{drive.letter}.json"
    dump_json(spec, {"drive": drive.letter, "file": argv[0], "arguments": subprocess.list2cmdline(argv[1:]),
                     "cwd": str(cwd), "env": env, "signIn": sign_in, "runner": os.getpid()})
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(LAUNCHER), str(spec)]


def base_env(drive: Drive) -> dict[str, str]:
    """A fresh environment: nothing is inherited from the owner's session."""
    system = os.environ.get("SystemRoot", r"C:\Windows")
    home, temp = str(drive.root / "home"), str(drive.root / "tmp")
    return {"SystemRoot": system, "SystemDrive": system[:2], "ComSpec": rf"{system}\System32\cmd.exe",
            "PATH": rf"{system}\System32;{system};{system}\System32\WindowsPowerShell\v1.0",
            "PATHEXT": ".COM;.EXE;.BAT;.CMD", "ProgramData": os.environ.get("ProgramData", r"C:\ProgramData"),
            "USERNAME": drive.account, "USERPROFILE": home, "HOME": home, "APPDATA": home, "LOCALAPPDATA": home,
            "TEMP": temp, "TMP": temp, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}


def clear(drive: Drive, patience: float = 5) -> list[str]:
    """Delete everything on the drive. Links are removed, never followed."""
    deadline = time.monotonic() + patience
    while (errors := _clear_once(drive)) and time.monotonic() < deadline:
        time.sleep(0.25)  # Windows frees the files of an ended process with a short delay
    return errors


def _clear_once(drive: Drive) -> list[str]:
    verify(drive)
    errors = []
    for path in entries(drive):
        try:
            info = path.lstat()
            folder = stat.S_ISDIR(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x10)
            if folder and not is_link(info):
                shutil.rmtree(path)
            elif folder:
                path.rmdir()  # a junction or directory link: removes the link only
            else:
                path.unlink()
        except OSError as exc:
            errors.append(f"Could not clear {path}: {exc}")
    return errors


def _record(drive: Drive) -> Path:
    return STATE / "claims" / f"{drive.letter}.json"


def _lock(drive: Drive):
    return lock(STATE / "locks" / f"{drive.letter}.lock")


class Claim:
    """Exclusive use of one drive. The lock dies with the process; the record says what to clear then."""

    def __init__(self, drive: Drive, held):
        self.drive, self._held = drive, held

    def release(self) -> list[str]:
        try:
            errors = _reset(self.drive)
        except (RunnerError, OSError) as exc:
            errors = [str(exc)]
        finally:
            self._held.__exit__(None, None, None)
        return errors


def _reset(drive: Drive) -> list[str]:
    """Clear, then forget. The record stays if anything is left, so the next claim tries again."""
    errors = clear(drive)
    if not errors:
        _record(drive).unlink(missing_ok=True)
    return errors


def _reset_abandoned(drive: Drive) -> list[str]:
    """Reset after a crashed runner, giving its launcher time to notice and end the agent."""
    time.sleep(1.5)
    return _reset(drive)


def claim(resource: str) -> Claim:
    """The first free, empty drive. Files without a claim record are not ours: that drive is skipped."""
    problems = []
    for drive in drives():
        held = _lock(drive)
        try:
            held.__enter__()
        except PreconditionError:
            problems.append(f"{drive.letter}: in use")
            continue
        try:
            verify(drive)
            errors = _reset_abandoned(drive) if _record(drive).exists() else []
            if errors or entries(drive):
                problems.append(f"{drive.letter}: " + ("; ".join(errors) or "holds files the runner did not create"))
            else:
                dump_json(_record(drive), {"resource": resource})
                return Claim(drive, held)
        except (RunnerError, OSError) as exc:
            problems.append(f"{drive.letter}: {exc}")
        except BaseException:
            held.__exit__(None, None, None)
            raise
        held.__exit__(None, None, None)
    raise PreconditionError("No free agent drive. " + "; ".join(problems))


def release(resource: str) -> list[str]:
    """Clear the drive a crashed execution left behind, if any."""
    errors = []
    for drive in drives():
        try:
            with _lock(drive):
                record = _record(drive)
                if record.is_file() and json.loads(record.read_text(encoding="utf-8")).get("resource") == resource:
                    errors += _reset_abandoned(drive)
        except PreconditionError:
            continue  # in use by a live task
    return errors


def overview() -> list[dict]:
    """What each drive is doing, for `module-runner workspaces`."""
    result = []
    for drive in drives():
        try:
            with _lock(drive):
                verify(drive)
                state = "needs clearing" if _record(drive).exists() else "foreign files" if entries(drive) else "free"
        except PreconditionError:
            state = "in use"
        except (RunnerError, OSError) as exc:
            state = str(exc)
        result.append({"drive": f"{drive.letter}:", "account": drive.account, "state": state})
    return result
