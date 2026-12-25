"""Task logs: byte-paged reads of saved output files plus a runner.log rendered from job events.

Nothing here starts processes or talks to executors; logs stay readable after cleanup.
"""
from __future__ import annotations

import codecs
import io
import json
import re
import stat
from datetime import datetime, timezone
from pathlib import Path

from .errors import RunnerError
from .files import is_link
from .jobs import ACTIVE

PAGE_BYTES = 64_000
MAX_PAGE_BYTES = 128_000
SOURCE_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*\.log")
JOB_ID = re.compile(r"[a-zA-Z0-9_-]{1,128}")
RUNNER_LOG = "runner.log"  # generated from job_events; never a file on disk
# A writer may still append the rest of a split UTF-8 character in these states.
LIVE = ACTIVE | {"needs_recovery"}


def _ordinary(path: Path, directory: bool = False):
    info = path.lstat()
    expected = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if is_link(info) or not expected:
        raise RunnerError("Log path is not an ordinary file or directory")
    return info


class TaskLogs:
    def __init__(self, state: Path, store):
        self.state, self.store = state, store

    def folder(self, job: dict) -> Path:
        if not JOB_ID.fullmatch(job["id"]):
            raise RunnerError("Invalid task log ID")
        paths = (self.state, self.state / "jobs", self.state / "jobs" / job["id"])
        for path in paths:
            if path.exists() or path.is_symlink():
                _ordinary(path, directory=True)
        return paths[-1]

    def events(self, job: dict) -> list[dict]:
        values = self.store.events(job["id"])
        if values:
            return values
        # Jobs from before the event log only have their final snapshot; do not invent a timeline.
        event = {"seq": 0, "timestamp": job.get("updatedAt", job.get("createdAt", 0)), "state": job["state"],
                 "module": job["module"], "backend": job.get("backend", "unknown"), "legacy": True}
        if job.get("error"):
            event["error"] = job["error"]
        return [event]

    def runner_bytes(self, job: dict) -> bytes:
        lines = []
        for event in self.events(job):
            timestamp = datetime.fromtimestamp(event["timestamp"], timezone.utc).isoformat(timespec="milliseconds")
            fields = {key: value for key, value in event.items() if key not in {"seq", "timestamp", "state"}}
            lines.append(f"{timestamp} [{event['state']}] {json.dumps(fields, ensure_ascii=False)}\n")
        return "".join(lines).encode("utf-8")

    def sources(self, job: dict) -> list[dict]:
        folder = self.folder(job)
        values = [{"name": RUNNER_LOG, "bytes": len(self.runner_bytes(job)),
                   "updatedAt": self.events(job)[-1]["timestamp"]}]
        if folder.exists():
            for path in sorted(folder.glob("*.log")):
                if path.name == RUNNER_LOG or not SOURCE_NAME.fullmatch(path.name):
                    continue
                try:
                    info = _ordinary(path)
                except (RunnerError, FileNotFoundError):
                    continue
                values.append({"name": path.name, "bytes": info.st_size, "updatedAt": info.st_mtime})
        return values

    def open_source(self, job_id: str, source: str):
        """The job and a binary stream of one log source."""
        job = self.store.get(job_id)
        folder = self.folder(job)
        if source == RUNNER_LOG:
            return job, io.BytesIO(self.runner_bytes(job))
        if not isinstance(source, str) or not SOURCE_NAME.fullmatch(source):
            raise RunnerError("Invalid log source")
        path = folder / source
        try:
            _ordinary(path)
            return job, path.open("rb")
        except FileNotFoundError as exc:
            raise RunnerError("Log source not found") from exc

    def page(self, job_id: str, source: str = "", offset: int = 0, limit: int = PAGE_BYTES,
             tail: bool = False) -> dict:
        """One page of a source. Cursors are byte offsets; pages begin and end on whole characters."""
        if not isinstance(offset, int) or offset < 0 or not isinstance(limit, int) \
                or not 1 <= limit <= MAX_PAGE_BYTES:
            raise RunnerError("Invalid log page range")
        job = self.store.get(job_id)
        sources = self.sources(job)
        if not source:
            source = "agent.log" if any(s["name"] == "agent.log" for s in sources) else RUNNER_LOG
        job, stream = self.open_source(job_id, source)
        with stream:
            stream.seek(0, 2)
            total = stream.tell()
            start = max(0, total - limit) if tail else min(offset, total)
            stream.seek(start)
            raw = stream.read(min(limit, total - start))
            while raw and start and raw[0] & 0xC0 == 0x80:  # skip continuation bytes of a split character
                start += 1
                raw = raw[1:]
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            content = decoder.decode(raw, final=False)
            # Finish only the character in progress; the next page starts after it.
            while decoder.getstate()[0] and stream.tell() < total:
                extra = stream.read(1)
                if not extra:
                    break
                raw += extra
                content += decoder.decode(extra, final=False)
            pending = decoder.getstate()[0]
            if pending and job["state"] in LIVE:
                raw = raw[:-len(pending)]  # the writer may append the rest; leave it for the next poll
            else:
                content += decoder.decode(b"", final=True)
            next_offset = start + len(raw)
        for item in sources:
            if item["name"] == source:
                item["bytes"] = total
        summary = {key: job.get(key, "unknown" if key == "backend" else "") for key in ("id", "module", "state", "backend")}
        return {"job": summary, "sources": sources, "source": source, "content": content, "offset": start,
                "nextOffset": next_offset, "totalBytes": total, "hasMore": next_offset < total,
                "truncated": start > 0 or next_offset < total, "events": self.events(job),
                "format": "jsonl" if source == "agent.log" and job.get("backend") in {"codex-local", "claude-volume"} else "text"}

    def listing(self, module: str = "", backend: str = "", state: str = "", query: str = "") -> dict:
        everything = self.store.all()
        jobs = []
        for job in everything:
            if (module and job["module"] != module) or (backend and job.get("backend", "unknown") != backend) \
                    or (state and job["state"] != state):
                continue
            searchable = " ".join([job["id"], job["module"], job.get("prompt", ""), job.get("description", ""),
                                   " ".join(job.get("command", [])), job.get("error", "")])
            if query and query.casefold() not in searchable.casefold():
                continue
            sources = self.sources(job)
            jobs.append({**job, "logFiles": sources, "logBytes": sum(s["bytes"] for s in sources)})
        return {"jobs": jobs, "modules": sorted({job["module"] for job in everything})}
