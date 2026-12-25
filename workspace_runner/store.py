"""Durable job snapshots plus an ordered lifecycle event log, in one SQLite file."""
from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from pathlib import Path

from .errors import RunnerError

SCHEMA_VERSION = 1
# Changes to these fields are lifecycle events; resource bookkeeping is not.
EVENT_FIELDS = ("state", "error", "cleanupErrors", "publishedCommit")


class Store:
    def __init__(self, root: Path):
        root.mkdir(parents=True, exist_ok=True)
        self.db = root / "state.sqlite3"
        with self.connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RunnerError(f"State database schema {version} is newer than this runner supports")
            if version < SCHEMA_VERSION:
                # Version 0 databases already hold jobs; only add what is missing.
                db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS job_events (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
                           "job_id TEXT NOT NULL, payload TEXT NOT NULL)")
                db.execute("CREATE INDEX IF NOT EXISTS job_events_job ON job_events(job_id, seq)")
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @contextlib.contextmanager
    def connect(self):
        db = sqlite3.connect(self.db, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def put(self, job: dict) -> None:
        """Save the snapshot; in the same transaction, log an event if its lifecycle changed."""
        job["updatedAt"] = time.time()
        with self.connect() as db:
            row = db.execute("SELECT payload FROM jobs WHERE id=?", (job["id"],)).fetchone()
            before = json.loads(row[0]) if row else {}
            if not row or any(before.get(key) != job.get(key) for key in EVENT_FIELDS):
                event = {"timestamp": job["updatedAt"], "state": job.get("state", "unknown"),
                         "module": job.get("module", ""), "backend": job.get("backend", "unknown")}
                for key in EVENT_FIELDS[1:]:
                    if job.get(key):
                        event[key] = job[key]
                db.execute("INSERT INTO job_events(job_id, payload) VALUES (?, ?)", (job["id"], json.dumps(event)))
            db.execute("INSERT OR REPLACE INTO jobs VALUES (?, ?)", (job["id"], json.dumps(job)))

    def get(self, job_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise RunnerError(f"Unknown job: {job_id}")
        return json.loads(row[0])

    def all(self) -> list[dict]:
        """Most recently updated first."""
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT payload FROM jobs ORDER BY rowid DESC")]

    def events(self, job_id: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT seq, payload FROM job_events WHERE job_id=? ORDER BY seq", (job_id,)).fetchall()
        return [{**json.loads(payload), "seq": seq} for seq, payload in rows]
