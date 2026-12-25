"""The full cycle on real agent drives with real Claude Code and a local stand-in for the model."""
import json
import os
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from fake_claude import fake_model
from support import Project
from workspace_runner import volumes
from workspace_runner.errors import RunnerError
from workspace_runner.executors import ClaudeExecutor, Context, VolumeExecutor
from workspace_runner.service import Service

CATALOG = json.dumps({"module": "orders", "items": ["from claude"]}, indent=2) + "\n"


@unittest.skipUnless(os.environ.get("RUN_VOLUME_TESTS") == "1", "Set RUN_VOLUME_TESTS=1 for real agent drives")
class VolumeEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.project = Project()
        self.addCleanup(self.project.close)

    def run_claude(self, calls, **payload):
        with fake_model(calls) as (connection, results), \
                patch.object(ClaudeExecutor, "connection", lambda executor: connection):
            job = self.project.service.run(self.project.service.request(
                {"module": "orders", "backend": "claude-volume", "prompt": "Add an item", "timeout": 90, **payload}))
        return job, results

    def assert_drive_cleared(self, environment):
        drive = next(d for d in volumes.drives() if d.letter == environment[0])
        self.assertEqual(volumes.entries(drive), [])

    def test_claim_work_merge_and_clear(self):
        secret = str(self.project.root / "runner.json")
        job, results = self.run_claude([
            ("Bash", {"command": "whoami; cat catalog.json; ls ..", "description": "Look"}),
            ("Read", {"file_path": secret}),
            ("Bash", {"command": f"cat > catalog.json <<'EOF'\n{CATALOG}EOF", "description": "Write"}),
        ], publish=True)
        self.assertEqual((job["state"], job["isolation"]), ("completed", "account"))
        self.assertIn("ModuleAgent", results[0][1])
        self.assertIn("identity.inquiry.md", results[0][1])
        self.assertTrue(results[1][0], "the main project must be unreadable")
        self.assertEqual((self.project.root / "orders/catalog.json").read_text(), CATALOG)
        self.assertEqual(self.project.repo.head(), job["publishedCommit"])
        self.assertEqual([check["exitCode"] for check in job["checks"]], [0])
        self.assertNotIn("cleanupErrors", job)
        self.assert_drive_cleared(job["environment"])

    def test_a_result_that_fails_its_check_is_not_merged(self):
        before = self.project.repo.head()
        job, _ = self.run_claude([("Bash", {"command": "echo '{}' > catalog.json", "description": "Break"})])
        with self.assertRaises(RunnerError):
            self.project.service.publish(job["id"])
        self.assertEqual(self.project.repo.head(), before)
        self.assert_drive_cleared(job["environment"])

    def test_timeout_stops_background_processes_and_clears_the_drive(self):
        folder = self.project.repo.state / "timeout"
        executor = VolumeExecutor(Context("timeout-test", "orders", folder, folder / "agent.log"))
        environment = executor.preflight()
        self.addCleanup(executor.cleanup)
        executor.prepare({}, {})
        beat = "import time,pathlib\nwhile 1: pathlib.Path('beat').write_text(str(time.time())); time.sleep(.2)"
        code = f"import subprocess,sys,time; subprocess.Popen([sys.executable,'-c',{beat!r}]); time.sleep(60)"
        with self.assertRaisesRegex(RunnerError, "exceeded"):
            executor.execute(["python", "-c", code], 6)
        last = (executor.workspace / "beat").read_text()
        time.sleep(1.5)
        self.assertEqual((executor.workspace / "beat").read_text(), last, "a background process survived")
        self.assertEqual(executor.cleanup(), [])
        self.assert_drive_cleared(environment)

    def test_a_crashed_runner_leaves_no_agent_and_recovery_clears_its_drive(self):
        beat = "import time,pathlib\nwhile 1: pathlib.Path('crash-beat').write_text(str(time.time())); time.sleep(.2)"
        script = ("import sys; from pathlib import Path; from workspace_runner.executors import VolumeExecutor, Context; "
                  "f=Path(sys.argv[1]); e=VolumeExecutor(Context('crash-test','orders',f,f/'agent.log')); "
                  "e.preflight(); e.prepare({},{}); print(e.workspace, flush=True); "
                  f"e.execute(['python','-c',{beat!r}],60)")
        runner = subprocess.Popen([sys.executable, "-c", script, str(self.project.repo.state / "crash")],
                                  stdout=subprocess.PIPE, text=True)
        self.addCleanup(runner.stdout.close)
        self.addCleanup(volumes.release, "crash-test")
        file = volumes.Path(runner.stdout.readline().strip()) / "crash-beat"
        deadline = time.monotonic() + 20
        while not file.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        runner.kill()
        runner.wait()
        time.sleep(1.5)
        last = file.read_text()
        time.sleep(1)
        self.assertEqual(file.read_text(), last, "the agent survived its runner")
        self.assertEqual(volumes.release("crash-test"), [])
        self.assertFalse(file.exists())  # the drive itself may already serve another task

    def command(self, code, module="orders", **payload):
        service = Service(self.project.root)  # the real executors
        return service.run(service.request({"module": module, "command": ["python", "-c", code], **payload}))

    def test_two_modules_run_in_parallel_on_different_drives_and_both_merge(self):
        code = "from pathlib import Path; import time; time.sleep(2); Path('new.txt').write_text('done')"
        with ThreadPoolExecutor(2) as pool:
            jobs = list(pool.map(lambda module: self.command(code, module), ["orders", "identity"]))
        self.assertNotEqual(jobs[0]["environment"], jobs[1]["environment"])
        for job in jobs:
            self.assertEqual(Service(self.project.root).publish(job["id"])["state"], "completed")
            self.assertTrue((self.project.root / job["module"] / "new.txt").exists())

    def test_a_link_in_the_result_is_refused(self):
        with self.assertRaisesRegex(RunnerError, "links cannot be collected"):
            self.command(r"import subprocess; subprocess.run(['cmd','/c','mklink','/J','leak',r'C:\Windows'],check=True)")
        job = Service(self.project.root).status()[0]
        self.assertEqual((job["state"], job.get("cleanupErrors")), ("failed", None))

    def test_logs_are_complete_and_inputs_have_receipts(self):
        code = ("import json,sys; from pathlib import Path; "
                "assert json.loads(Path('inputs/identity/catalog').read_text())['module']=='identity'; "
                "sys.stdout.write('START'+'X'*1200000+'END'); sys.stdout.flush(); print('ERR',file=sys.stderr)")
        job = self.command(code, inputs=["identity:catalog"], publish=True)
        log = (self.project.repo.state / "jobs" / job["id"] / "agent.log").read_bytes()
        self.assertEqual((log.count(b"X"), log.count(b"START"), log.count(b"ERR")), (1_200_000, 1, 1))
        receipt = json.loads((self.project.root / "orders/dependencyReceipts.json").read_text())[0]
        self.assertEqual(receipt["providerCommit"], job["baseCommit"])


if __name__ == "__main__":
    unittest.main()
