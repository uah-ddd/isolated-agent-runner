"""Local Codex executor. A Python child process stands in for the Codex CLI."""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from support import Project
from workspace_runner.errors import RunnerError
from workspace_runner.executors import CodexExecutor, Context, codex
from workspace_runner.files import File

COMPLETED = "print('{\"type\":\"turn.completed\"}', flush=True)"


def fake_cli(script):
    """Patch the executor so that `codex exec` runs this Python script instead."""
    return patch.object(codex, "build_command", return_value=[sys.executable, "-u", "-c", script])


class CommandTests(unittest.TestCase):
    def test_command_keeps_the_sandbox_and_reads_the_prompt_from_stdin(self):
        args = codex.build_command(["codex.exe"], Path("module"), Path("response"), "chosen-model")
        for flag in ("workspace-write", 'approval_policy="never"', "--json", "--ephemeral", "chosen-model"):
            self.assertIn(flag, args)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", args)
        self.assertEqual(args[-1], "-")

    def test_script_shims_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            shim = Path(tmp) / "codex.cmd"
            shim.write_text("@echo off")
            with patch.dict("os.environ", {"MODULE_RUNNER_CODEX": str(shim)}):
                with self.assertRaisesRegex(RunnerError, "native"):
                    codex.find_codex()

    def test_status_reports_an_unavailable_cli(self):
        with patch.object(codex, "find_codex", side_effect=RunnerError("missing")):
            value = codex.status(refresh=True)
        self.assertEqual((value["available"], value["error"]), (False, "missing"))


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.executor = CodexExecutor(Context("job1", "orders", folder, folder / "agent.log"), prompt="prompt from UI")
        self.addCleanup(self.executor.cleanup)
        self.find = patch.object(codex, "find_codex", return_value=[sys.executable])
        self.find.start()
        self.addCleanup(self.find.stop)

    def run_script(self, script, timeout=10):
        self.executor.prepare({"value.txt": File(b"old")}, {"identity.inquiry.md": File(b"public")})
        with fake_cli(script):
            self.executor.execute(["codex", "exec"], timeout)

    def test_prompt_arrives_on_stdin_and_events_are_logged(self):
        self.run_script("import sys; p=sys.stdin.read(); assert 'prompt from UI' in p and 'You own module orders' in p; "
                        + COMPLETED)
        self.assertIn("turn.completed", self.executor.context.log.read_text())
        launch = json.loads((self.executor.context.folder / "codex-launch.json").read_text())
        self.assertEqual(launch["backend"], "codex-local")

    def test_agent_can_read_the_inquiry_skill_but_it_is_not_collected(self):
        self.run_script("import sys; from pathlib import Path; p=sys.stdin.buffer.read().decode('utf-8'); "
                        "s=Path.cwd().parent/'.skills'/'inquiry'/'SKILL.md'; assert str(s) in p, p; "
                        "assert b'name: inquiry' in s.read_bytes(); "
                        "assert (s.parent/'references'/'examples.md').is_file(); " + COMPLETED)
        self.assertEqual(self.executor.collect(), {"value.txt": File(b"old")})

    def test_only_the_module_is_collected_and_guides_must_be_unchanged(self):
        self.run_script("from pathlib import Path; Path('value.txt').write_bytes(b'new'); " + COMPLETED)
        self.assertFalse((self.executor.project / "identity").exists())
        self.assertEqual(self.executor.collect(), {"value.txt": File(b"new")})
        (self.executor.project / "identity.inquiry.md").write_bytes(b"changed")
        with self.assertRaisesRegex(RunnerError, "public guide"):
            self.executor.collect()

    def test_a_failed_or_missing_turn_is_not_success(self):
        for script, message in (("print('{\"type\":\"turn.failed\"}')", "turn failed"),
                                ("print('no events')", "did not emit"),
                                ("import sys; sys.exit(2)", "code 2")):
            with self.subTest(message=message), self.assertRaisesRegex(RunnerError, message):
                self.run_script(script)
            self.executor.cleanup()

    def test_timeout_stops_the_process_and_keeps_output(self):
        started = time.monotonic()
        with self.assertRaisesRegex(RunnerError, "exceeded"):
            self.run_script("import time; print('BEFORE_TIMEOUT', flush=True); time.sleep(30)", timeout=1)
        self.assertLess(time.monotonic() - started, 20)
        self.assertIn("BEFORE_TIMEOUT", self.executor.context.log.read_text())

    def test_output_is_live_complete_and_outlives_the_workspace(self):
        script = ("import sys,time; print('FIRST',flush=True); time.sleep(.4); sys.stdout.write('x'*1200000); "
                  "print('LAST',flush=True); print('STDERR',file=sys.stderr,flush=True); " + COMPLETED)
        failures, log = [], self.executor.context.log
        thread = threading.Thread(target=lambda: self._capture(failures, script))
        thread.start()
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not (log.exists() and b"FIRST" in log.read_bytes()):
            time.sleep(.01)
        self.assertIn(b"FIRST", log.read_bytes())
        thread.join(10)
        self.assertEqual(failures, [])
        self.executor.cleanup()
        output = log.read_bytes()
        self.assertGreater(len(output), 1_200_000)
        self.assertIn(b"LAST", output)
        self.assertIn(b"STDERR", output)

    def _capture(self, failures, script):
        try:
            self.run_script(script)
        except BaseException as exc:
            failures.append(exc)


class ServiceTests(unittest.TestCase):
    def test_codex_output_becomes_a_candidate_checked_on_a_drive(self):
        project = Project()
        self.addCleanup(project.close)
        script = "from pathlib import Path; Path('created.txt').write_text('from codex'); " + COMPLETED
        with patch.object(codex, "find_codex", return_value=[sys.executable]), fake_cli(script):
            job = project.service.run(project.service.request(
                {"module": "orders", "backend": "codex-local", "prompt": "Create a file", "model": "m"}))
        self.assertEqual((job["state"], job["isolation"], job["command"]), ("ready", "write-only", ["codex", "exec"]))
        self.assertEqual((job["prompt"], job["model"], job["resources"]), ("Create a file", "m", []))
        self.assertEqual(project.repo.files(job["candidateCommit"])["orders/created.txt"].content, b"from codex")
        self.assertFalse((project.root / "orders/created.txt").exists())
        published = project.service.publish(job["id"])
        self.assertEqual(published["state"], "completed")
        self.assertTrue(any("-check-" in c.resource for c in project.fake.contexts))


if __name__ == "__main__":
    unittest.main()
