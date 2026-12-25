"""Real-container tests. Run with RUN_DOCKER_TESTS=1; the image must already exist locally.

RUNNER_TEST_IMAGE selects the image (default: templates.DEFAULT_IMAGE, built by tools/build_image.py); it needs a `python` on PATH.
"""
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from workspace_runner.errors import RunnerError
from workspace_runner.executors.docker import docker
from workspace_runner.service import Service, init_project
from workspace_runner.templates import DEFAULT_IMAGE

IMAGE = os.environ.get("RUNNER_TEST_IMAGE", DEFAULT_IMAGE)

PROBE = r'''
import json, os, pathlib, socket
p = pathlib.Path
assert str(p.cwd()) == '/project/orders', p.cwd()
assert p('../identity.inquiry.md').is_file()
assert not p('../identity').exists()
assert not p('../.git').exists()
assert not p('/var/run/docker.sock').exists()
for target in ['../identity.inquiry.md', '../escape.txt', '/etc/escape.txt']:
    try: p(target).write_text('escape')
    except OSError: pass
    else: raise AssertionError('Unexpected write permission: ' + target)
try: p('/root/.ssh/id_rsa').read_text()
except OSError: pass
else: raise AssertionError('Host secret exposed')
for folder, dirs, files in os.walk('/project'):
    for name in files:
        assert b'PRIVATE-identity' not in (p(folder) / name).read_bytes(), 'private file visible'
s = socket.socket(); s.settimeout(1)
try: s.connect(('1.1.1.1', 443))
except OSError: pass
else: raise AssertionError('Unexpected network access')
finally: s.close()
x = json.loads(p('catalog.json').read_text()); x['items'] = ['tested']
p('catalog.json').write_bytes((json.dumps(x) + '\n').encode())
p('interface.inquiry.md').write_bytes(p('interface.inquiry.md').read_bytes() + b'\n')
'''


@unittest.skipUnless(os.environ.get("RUN_DOCKER_TESTS") == "1", "Set RUN_DOCKER_TESTS=1 for real container tests")
class DockerEndToEndTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        init_project(self.root, ["identity", "orders"], IMAGE)
        self.service = Service(self.root)
        (self.root / "identity/private.txt").write_text("PRIVATE-identity\n")
        self.service.repo.git("add", "--all")
        self.service.repo.git("commit", "-m", "Private marker")
        self.addCleanup(self.assert_no_leftovers)

    def assert_no_leftovers(self):
        for job in self.service.status():
            for kind in ("ps", "volume"):
                args = ["ps", "-a", "--filter", f"name={job['id']}", "-q"] if kind == "ps" else \
                    ["volume", "ls", "--filter", f"name={job['id']}", "-q"]
                self.assertEqual(docker(*args).stdout.strip(), b"", f"leftover docker {kind} for {job['id']}")

    def run_code(self, code, module="orders", **payload):
        return self.service.run(self.service.request({"module": module, "command": ["python", "-c", code], **payload}))

    def test_isolation_and_publication(self):
        job = self.run_code(PROBE, publish=True)
        self.assertEqual(job["state"], "completed")
        self.assertEqual(json.loads((self.root / "orders/catalog.json").read_text())["items"], ["tested"])
        self.assertEqual((self.root / "orders.inquiry.md").read_bytes(), (self.root / "orders/interface.inquiry.md").read_bytes())
        self.service.repo.clean()

    def test_two_module_candidates_merge(self):
        orders = self.run_code("from pathlib import Path; Path('new.txt').write_text('orders')")
        identity = self.run_code("from pathlib import Path; Path('new.txt').write_text('identity')", module="identity")
        self.service.publish(identity["id"])
        self.assertEqual(self.service.publish(orders["id"])["state"], "completed")
        self.assertTrue((self.root / "identity/new.txt").exists())
        self.assertTrue((self.root / "orders/new.txt").exists())

    def test_symlink_output_is_refused(self):
        head = self.service.repo.head()
        with self.assertRaisesRegex(RunnerError, "Symbolic links"):
            self.run_code("import os; os.symlink('/etc/passwd', 'leak')", publish=True)
        self.assertEqual(self.service.repo.head(), head)

    def test_failed_validation_is_not_published(self):
        head = self.service.repo.head()
        with self.assertRaisesRegex(RunnerError, "code 1"):
            self.run_code("from pathlib import Path; Path('catalog.json').write_text('{}')", publish=True)
        self.assertEqual(self.service.repo.head(), head)
        job = self.service.status()[0]
        self.assertIn(b"Traceback", (self.service.repo.state / "jobs" / job["id"] / "check-0.log").read_bytes())
        self.service.repo.clean()

    def test_timeout_is_not_published_and_keeps_logs(self):
        head = self.service.repo.head()
        with self.assertRaisesRegex(RunnerError, "exceeded"):
            self.run_code("import sys,time; print('TIMED_OUT_OUT',flush=True); "
                          "print('TIMED_OUT_ERR',file=sys.stderr,flush=True); time.sleep(60)", timeout=3, publish=True)
        self.assertEqual(self.service.repo.head(), head)
        job = self.service.status()[0]
        log = (self.service.repo.state / "jobs" / job["id"] / "agent.log").read_bytes()
        self.assertIn(b"TIMED_OUT_OUT", log)
        self.assertIn(b"TIMED_OUT_ERR", log)
        self.assertEqual(job["state"], "failed")

    def test_complete_agent_and_check_logs_survive_cleanup(self):
        config = json.loads((self.root / "runner.json").read_text())
        config["modules"]["orders"]["checks"][0][-1] += \
            "; import sys; print('CHECK_STDOUT',flush=True); print('CHECK_STDERR',file=sys.stderr,flush=True)"
        (self.root / "runner.json").write_bytes((json.dumps(config, indent=2) + "\n").encode())
        self.service.repo.git("add", "--", "runner.json")
        self.service.repo.git("commit", "-m", "Visible check output")
        payload = b"X" * (1024 * 1024 + 4096)
        job = self.run_code("import sys; sys.stdout.buffer.write(b'START\\n'+b'X'*(1024*1024+4096)+b'\\nEND\\n'); "
                            "sys.stdout.flush(); print('AGENT_STDERR',file=sys.stderr,flush=True)", publish=True)
        folder = self.service.repo.state / "jobs" / job["id"]
        log = (folder / "agent.log").read_bytes()
        # stdout and stderr are separate streams: Docker forwards them in chunks (observed at 64 KiB
        # boundaries), so the stderr line may land inside the stdout payload. Check each stream is
        # complete and ordered; their relative order is not guaranteed.
        self.assertEqual(log.count(b"AGENT_STDERR\n"), 1)
        self.assertEqual(log.replace(b"AGENT_STDERR\n", b"", 1), b"START\n" + payload + b"\nEND\n")
        check = (folder / "check-0.log").read_bytes()
        self.assertIn(b"CHECK_STDOUT", check)
        self.assertIn(b"CHECK_STDERR", check)
        self.assertEqual(job["state"], "completed")

    def test_parallel_module_execution(self):
        code = "from pathlib import Path; import time; time.sleep(1); Path('parallel.txt').write_text('done')"

        def task(module):
            service = Service(self.root)
            return service.run(service.request({"module": module, "command": ["python", "-c", code]}))
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = list(pool.map(task, ["orders", "identity"]))
        self.assertTrue(all(job["state"] == "ready" for job in jobs))
        for job in jobs:
            self.assertEqual(self.service.publish(job["id"])["state"], "completed")

    def test_input_receipt_from_a_real_container(self):
        job = self.run_code("import json; from pathlib import Path; "
                            "assert json.loads(Path('inputs/identity/catalog').read_text())['module']=='identity'",
                            inputs=["identity:catalog"], publish=True)
        self.assertEqual(job["state"], "completed")
        receipt = json.loads((self.root / "orders/dependencyReceipts.json").read_text())[0]
        self.assertEqual(receipt["providerCommit"], job["baseCommit"])


if __name__ == "__main__":
    unittest.main()
