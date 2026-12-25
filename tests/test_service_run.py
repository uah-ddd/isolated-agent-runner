import json
import unittest

from support import Project, fake_executor, write
from workspace_runner.errors import RunnerError
from workspace_runner.service import RunRequest


class ServiceCase(unittest.TestCase):
    def setUp(self):
        self.project = Project()
        self.addCleanup(self.project.close)


class RunTests(ServiceCase):
    def test_run_leaves_a_kept_candidate_and_the_checkout_unchanged(self):
        before = self.project.repo.head()
        job = self.project.run(write("new.txt", "hello"))
        self.assertEqual(job["state"], "ready")
        self.assertEqual(job["isolation"], "enforced")
        self.assertEqual(self.project.repo.head(), before)
        self.assertFalse((self.project.root / "orders/new.txt").exists())
        ref = self.project.repo.git("rev-parse", f"refs/module-runner/jobs/{job['id']}").stdout.decode().strip()
        self.assertEqual(ref, job["candidateCommit"])
        self.assertEqual(self.project.repo.files(ref)["orders/new.txt"].content, b"hello")

    def test_task_view_and_manifest(self):
        listing = ("import json, os; from pathlib import Path; "
                   "Path('seen.json').write_text(json.dumps(sorted(os.listdir('..'))))")
        job = self.project.run(listing)
        seen = json.loads(self.project.repo.files(job["candidateCommit"])["orders/seen.json"].content)
        self.assertEqual(seen, ["identity.inquiry.md", "orders", "orders.inquiry.md"])
        manifest = json.loads((self.project.repo.state / "jobs" / job["id"] / "manifest.json").read_text())
        self.assertEqual(manifest["files"]["identity.inquiry.md"]["access"], "ro")
        self.assertEqual(manifest["files"]["orders/catalog.json"]["access"], "rw")
        self.assertNotIn("identity/catalog.json", manifest["files"])

    def test_failed_and_timed_out_tasks_keep_logs_and_free_the_module(self):
        with self.assertRaisesRegex(RunnerError, "code 7"):
            self.project.run("import sys; print('FAILED_OUT', flush=True); sys.exit(7)")
        job = self.project.service.status()[0]
        self.assertEqual(job["state"], "failed")
        self.assertIn(b"FAILED_OUT", (self.project.repo.state / "jobs" / job["id"] / "agent.log").read_bytes())
        with self.assertRaisesRegex(RunnerError, "exceeded"):
            self.project.run("import time; time.sleep(30)", timeout=1)
        self.assertEqual(self.project.run("print('ok')")["state"], "ready")

    def test_unfinished_job_holds_the_module(self):
        first = self.project.run("print('first')")
        with self.assertRaisesRegex(RunnerError, "unfinished job"):
            self.project.run("print('second')")
        self.assertEqual(self.project.run("print('other')", module="identity")["state"], "ready")
        self.project.service.publish(first["id"])
        self.assertEqual(self.project.run("print('again')")["state"], "ready")

    def test_dirty_project_is_preserved(self):
        (self.project.root / "orders/catalog.json").write_text("user edit")
        with self.assertRaisesRegex(RunnerError, "uncommitted"):
            self.project.run("print('x')")
        self.assertEqual((self.project.root / "orders/catalog.json").read_text(), "user edit")
        self.assertEqual(self.project.service.status(), [])

    def test_unknown_module_is_refused_before_any_job(self):
        with self.assertRaisesRegex(RunnerError, "Unknown module"):
            self.project.run("print('x')", module="payments")
        self.assertEqual(self.project.service.status(), [])

    def test_interface_rules_apply_to_task_output(self):
        with self.assertRaisesRegex(RunnerError, "cannot remove"):
            self.project.run("from pathlib import Path; Path('interface.inquiry.md').unlink()")
        self.assertEqual(self.project.service.status()[0]["state"], "failed")

    def test_output_budget_is_enforced(self):
        with self.assertRaisesRegex(RunnerError, "budget"):
            self.project.run("from pathlib import Path; Path('big.bin').write_bytes(b'x' * (5 * 1024 * 1024))")


class ReceiptTests(ServiceCase):
    def test_inputs_get_host_receipts(self):
        job = self.project.run("print('consume')", inputs=["identity:catalog"], publish=True)
        receipts = json.loads((self.project.root / "orders/dependencyReceipts.json").read_text())
        self.assertEqual(receipts, job["inputReceipts"])
        self.assertEqual(receipts[0]["providerCommit"], job["baseCommit"])
        self.assertEqual(receipts[0]["destination"], "inputs/identity/catalog")

    def test_tampered_input_is_refused(self):
        with self.assertRaisesRegex(RunnerError, "changed or removed"):
            self.project.run(write("inputs/identity/catalog", "tampered"), inputs=["identity:catalog"])

    def test_receipts_persist_and_inputs_refresh_explicitly(self):
        self.project.run("print('consume')", inputs=["identity:catalog"], publish=True)
        with self.assertRaisesRegex(RunnerError, "changed or removed"):
            self.project.run(write("inputs/identity/catalog", "tampered later"))
        self.project.commit({"identity/catalog.json": json.dumps({"module": "identity", "items": ["new"]})})
        check = ("import json; from pathlib import Path; "
                 "assert json.loads(Path('inputs/identity/catalog').read_text())['items'] == ['new']")
        self.assertEqual(self.project.run(check, inputs=["identity:catalog"], publish=True)["state"], "completed")

    def test_only_the_runner_writes_receipts(self):
        with self.assertRaisesRegex(RunnerError, "Only the runner"):
            self.project.run(write("dependencyReceipts.json", "[]"))

    def test_input_never_overwrites_a_different_file(self):
        self.project.commit({"orders/inputs/identity/catalog": "mine"})
        with self.assertRaisesRegex(RunnerError, "overwrite"):
            self.project.run("print('x')", inputs=["identity:catalog"])

    def test_unpermitted_input_is_refused(self):
        config = self.project.config()
        config["modules"]["orders"]["readableModules"] = []
        self.project.write_config(config)
        with self.assertRaisesRegex(RunnerError, "cannot call"):
            self.project.run("print('x')", inputs=["identity:catalog"])


class RequestTests(unittest.TestCase):
    executors = {"docker": fake_executor()}

    def test_valid_request(self):
        request = RunRequest.parse({"module": "orders", "command": ["python", "-V"]}, self.executors)
        self.assertEqual((request.backend, request.command, request.timeout, request.publish),
                         ("docker", ("python", "-V"), 120, False))

    def test_invalid_requests(self):
        base = {"module": "orders", "command": ["x"]}
        cases = [{**base, "backend": "podman"}, {**base, "command": []}, {**base, "command": "x"},
                 {**base, "command": ["x", ""]}, {**base, "timeout": 0}, {**base, "timeout": 3601},
                 {**base, "timeout": True}, {**base, "timeout": "60"}, {**base, "inputs": "identity:catalog"},
                 {**base, "publish": "yes"}, {**base, "module": ""}, {"command": ["x"]}]
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(RunnerError):
                RunRequest.parse(payload, self.executors)

    def test_prompt_executors_need_a_prompt_and_fix_the_command(self):
        agent = fake_executor()
        agent.name, agent.takes_prompt, agent.default_command = "agent", True, ["agent", "exec"]
        executors = {"agent": agent}
        request = RunRequest.parse({"module": "orders", "backend": "agent", "prompt": "do it", "command": ["rm"]}, executors)
        self.assertEqual(request.command, ("agent", "exec"))
        for prompt in ("", "   ", "x" * 32_001):
            with self.subTest(len=len(prompt)), self.assertRaises(RunnerError):
                RunRequest.parse({"module": "orders", "backend": "agent", "prompt": prompt}, executors)


if __name__ == "__main__":
    unittest.main()
