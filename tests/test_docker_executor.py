import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from workspace_runner.errors import RunnerError
from workspace_runner.executors import Context, DockerExecutor
from workspace_runner.executors import docker as docker_module


class DockerExecutorTests(unittest.TestCase):
    """Docker CLI calls are recorded; `docker start --attach` is replaced by a local script."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name) / "logs" / "agent.log"
        self.executor = DockerExecutor(Context("res1", "orders", "sha256:img", Path(tmp.name), self.log))
        self.executor.stop_grace = 1
        self.calls = []

    def execute(self, script, *, timeout=10, exit_code=0, running=False):
        def fake_docker(*args, data=None, timeout=60, check=True):
            self.calls.append(list(args))
            out = json.dumps({"Running": running, "ExitCode": exit_code}).encode() if args[0] == "inspect" else b""
            return CompletedProcess(["docker", *args], 0, out, b"")

        with patch.object(docker_module, "docker", side_effect=fake_docker), \
                patch.object(docker_module, "attach_command", return_value=[sys.executable, "-u", "-c", script]):
            self.executor.execute(["python", "-c", "task"], timeout)

    def assert_removed_without_log_fetch(self):
        self.assertIn(["rm", "-f", self.executor.container], self.calls)
        self.assertFalse(any(call[0] == "logs" for call in self.calls))

    def test_container_is_locked_down(self):
        self.execute("pass")
        create = next(call for call in self.calls if call[0] == "create")
        for flag in (["--network", "none"], ["--cap-drop", "ALL"], ["--user", "1000:1000"],
                     ["--security-opt", "no-new-privileges"]):
            self.assertTrue(any(create[i:i + 2] == flag for i in range(len(create))), flag)
        self.assertIn("--read-only", create)
        self.assertIn("--entrypoint=python", create)
        self.assertEqual(create[-3:], ["sha256:img", "-c", "task"])
        self.assertNotIn("docker.sock", " ".join(create))

    def test_output_is_written_live(self):
        script = ("import sys,time; print('LIVE_OUT',flush=True); print('LIVE_ERR',file=sys.stderr,flush=True); "
                  "time.sleep(2); print('FINISHED',flush=True)")
        worker = threading.Thread(target=self.execute, args=(script,))
        worker.start()
        deadline, seen = time.monotonic() + 5, b""
        while time.monotonic() < deadline and not (b"LIVE_OUT" in seen and b"LIVE_ERR" in seen):
            seen = self.log.read_bytes() if self.log.exists() else b""
            time.sleep(0.02)
        self.assertTrue(worker.is_alive(), "the task ended before its live output was observed")
        worker.join(timeout=15)
        self.assertIn(b"LIVE_ERR", seen)
        self.assertIn(b"FINISHED", self.log.read_bytes())
        self.assert_removed_without_log_fetch()

    def test_large_output_is_complete(self):
        size = 1024 * 1024 + 12345
        self.execute(f"import sys; sys.stdout.buffer.write(b'A'*{size}); sys.stdout.flush(); "
                     f"sys.stderr.buffer.write(b'B'*{size}); sys.stderr.flush()")
        self.assertEqual(self.log.read_bytes(), b"A" * size + b"B" * size)

    def test_failed_container_keeps_output(self):
        with self.assertRaisesRegex(RunnerError, "code 7"):
            self.execute("print('BEFORE_FAILURE', flush=True)", exit_code=7)
        self.assertIn(b"BEFORE_FAILURE", self.log.read_bytes())
        self.assert_removed_without_log_fetch()

    def test_timeout_kills_container_and_keeps_output(self):
        with self.assertRaisesRegex(RunnerError, "exceeded"):
            self.execute("import time; print('BEFORE_TIMEOUT', flush=True); time.sleep(60)", timeout=1)
        self.assertIn(b"BEFORE_TIMEOUT", self.log.read_bytes())
        self.assertIn(["kill", self.executor.container], self.calls)
        self.assert_removed_without_log_fetch()

    def test_attachment_ending_early_is_not_success(self):
        with self.assertRaisesRegex(RunnerError, "Unable to observe container completion"):
            self.execute("print('ENDED')", running=True)
        self.assert_removed_without_log_fetch()

    def test_failed_attachment_is_not_success(self):
        with self.assertRaisesRegex(RunnerError, "attachment failed with code 3"):
            self.execute("raise SystemExit(3)")
        self.assert_removed_without_log_fetch()

    def test_helpers_run_as_root_whatever_the_image_user(self):
        def fake_docker(*args, data=None, timeout=60, check=True):
            self.calls.append(list(args))
            return CompletedProcess(["docker", *args], 0, b"{}", b"")
        with patch.object(docker_module, "docker", side_effect=fake_docker):
            self.executor.prepare({}, {})
            self.executor.collect()
        helpers = [call for call in self.calls if call[0] == "run"]
        self.assertEqual(len(helpers), 2)
        for call in helpers:
            self.assertEqual(call[call.index("--user") + 1], "0:0")

    def test_missing_image_is_reported_with_how_to_build_it(self):
        def fake_docker(*args, data=None, timeout=60, check=True):
            if args[0] == "info":
                return CompletedProcess(args, 0, b"linux\n", b"")
            if args[2:] == ("--format", "{{.Id}}", "sha256:img"):
                return CompletedProcess(args, 0, b"sha256:abc\n", b"")
            return CompletedProcess(args, 1, b"", b"Error: No such image")
        with patch.object(docker_module, "docker", side_effect=fake_docker):
            self.assertEqual(self.executor.preflight(), "sha256:abc")
            self.assertEqual(DockerExecutor.doctor(["sha256:img"])["images"], {"sha256:img": "sha256:abc"})
            with self.assertRaisesRegex(RunnerError, r"not found locally: missing:1, other:2\..*tools/build_image\.py"):
                DockerExecutor.doctor(["missing:1", "sha256:img", "other:2"])

    def test_cleanup_ignores_missing_and_reports_other_errors(self):
        def fake_docker(*args, data=None, timeout=60, check=True):
            if args[:2] == ("volume", "rm") and args[2].endswith("-guides"):
                return CompletedProcess(args, 1, b"", b"Error: volume is in use")
            return CompletedProcess(args, 1, b"", b"Error: No such container / no such volume")
        with patch.object(docker_module, "docker", side_effect=fake_docker):
            self.assertEqual(self.executor.cleanup(), ["Error: volume is in use"])


if __name__ == "__main__":
    unittest.main()
