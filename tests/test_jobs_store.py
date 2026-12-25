import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

from workspace_runner.errors import ConflictError, PreconditionError, RunnerError
from workspace_runner.jobs import advance, fail, failure_state, new_job
from workspace_runner.locks import lock
from workspace_runner.store import SCHEMA_VERSION, Store


def make_job(**fields):
    job = new_job(module="orders", base="b" * 40, branch="refs/heads/main", backend="docker",
                  isolation="enforced", command=["true"], image="img", timeout=10)
    job.update(fields)
    return job


class MemoryStore:
    def __init__(self):
        self.saved = []

    def put(self, job):
        self.saved.append(dict(job))


class StoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_events_follow_lifecycle_changes_only(self):
        store = Store(self.root)
        job = make_job()
        store.put(job)
        job["resources"].append("x")
        store.put(job)  # bookkeeping only: no event
        advance(store, job, "running")
        fail(store, job, RunnerError("boom"))
        events = store.events(job["id"])
        self.assertEqual([e["state"] for e in events], ["preparing", "running", "failed"])
        self.assertEqual(events[-1]["error"], "boom")
        self.assertEqual(store.get(job["id"])["state"], "failed")

    def test_version_zero_database_is_upgraded_in_place(self):
        db = sqlite3.connect(self.root / "state.sqlite3")
        with db:
            db.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            db.execute("""INSERT INTO jobs VALUES ('old', '{"id": "old", "module": "orders", "state": "completed"}')""")
        db.close()
        store = Store(self.root)
        self.assertEqual(store.get("old")["state"], "completed")
        self.assertEqual(store.events("old"), [])
        with store.connect() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)

    def test_newer_schema_is_refused(self):
        Store(self.root)
        db = sqlite3.connect(self.root / "state.sqlite3")
        db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
        db.close()
        with self.assertRaisesRegex(RunnerError, "newer"):
            Store(self.root)

    def test_unknown_job(self):
        with self.assertRaisesRegex(RunnerError, "Unknown job"):
            Store(self.root).get("missing")


class StateMachineTests(unittest.TestCase):
    def test_illegal_transitions_are_refused(self):
        store = MemoryStore()
        for state, target in (("completed", "running"), ("publishing", "failed"), ("ready", "running"),
                              ("needs_recovery", "cancelled"), ("failed", "ready")):
            with self.subTest(f"{state}->{target}"), self.assertRaisesRegex(RunnerError, "Illegal"):
                advance(store, make_job(state=state), target)
        self.assertEqual(store.saved, [])

    def test_terminal_jobs_accept_field_updates(self):
        job = advance(MemoryStore(), make_job(state="completed"), "completed", cleanupErrors=["x"])
        self.assertEqual(job["cleanupErrors"], ["x"])

    def test_failure_mapping(self):
        cases = [
            ("publishing", RunnerError("x"), "needs_recovery"),
            ("publishing", ConflictError("x"), "needs_recovery"),
            ("ready", PreconditionError("dirty"), "ready"),
            ("validating", PreconditionError("busy"), "ready"),
            ("preparing", PreconditionError("busy"), "failed"),
            ("validating", ConflictError("moved"), "conflict"),
            ("running", RunnerError("exit 1"), "failed"),
            ("running", KeyboardInterrupt(), "failed"),
        ]
        for state, exc, expected in cases:
            with self.subTest(state=state, exc=type(exc).__name__):
                self.assertEqual(failure_state(make_job(state=state), exc), expected)
        job = make_job(state="running")
        fail(MemoryStore(), job, KeyboardInterrupt())
        self.assertEqual(job["error"], "KeyboardInterrupt")


class LockTests(unittest.TestCase):
    def test_lock_is_exclusive_and_released(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.lock"
            acquired = threading.Event()

            def wait_for_lock():
                with lock(path, wait_seconds=5):
                    acquired.set()

            with lock(path):
                with self.assertRaisesRegex(PreconditionError, "busy"):
                    with lock(path):
                        self.fail("acquired twice")
                waiter = threading.Thread(target=wait_for_lock)
                waiter.start()
                time.sleep(0.2)
                self.assertFalse(acquired.is_set())
            waiter.join(timeout=5)
            self.assertTrue(acquired.is_set())


if __name__ == "__main__":
    unittest.main()
