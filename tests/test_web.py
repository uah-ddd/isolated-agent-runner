import json
import threading
import time
import unittest
from contextlib import closing
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from support import Project, write
from workspace_runner.web import Dashboard, make_server

AVAILABLE = {"available": True, "version": "test", "authenticated": True, "authStatus": "test", "error": ""}


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.project = Project()
        self.addCleanup(self.project.close)
        self.root = self.project.root
        self.dashboard = Dashboard(self.root, {"docker": self.project.fake}, codex_status=lambda: AVAILABLE)
        self.server = make_server(self.root, 0, self.dashboard)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def get(self, path):
        with urlopen(self.url + path) as response:
            return json.load(response)

    def status(self, request):
        """The HTTP status of a request that is expected to fail."""
        with self.assertRaises(HTTPError) as caught:
            urlopen(request).close()
        caught.exception.close()
        return caught.exception.code

    def post(self, payload, token=None, origin=None):
        headers = {"Content-Type": "application/json", "X-Runner-Token": self.dashboard.token if token is None else token}
        if origin:
            headers["Origin"] = origin
        return Request(self.url + "/api/actions", data=json.dumps(payload).encode(), headers=headers)

    def act(self, payload):
        """Submit an action and wait until its operation finishes."""
        with urlopen(self.post(payload)) as response:
            self.assertEqual(response.status, 202)
            operation_id = json.load(response)["operationId"]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            overview = self.get("/api/overview")
            operation = next(o for o in overview["operations"] if o["id"] == operation_id)
            if operation["state"] != "running":
                return operation, overview
            time.sleep(.05)
        self.fail("operation did not finish")

    def test_overview_and_assets(self):
        data = self.get("/api/overview")
        self.assertEqual([m["name"] for m in data["modules"]], ["identity", "orders"])
        self.assertEqual((data["branch"], data["head"]), ("main", self.project.repo.head()))
        self.assertEqual(data["executors"]["codex"], AVAILABLE)
        for asset in ("/", "/app.js", "/style.css"):
            with closing(urlopen(self.url + asset)) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
                self.assertGreater(len(response.read()), 100)

    def test_file_reads_stay_inside_the_module(self):
        self.assertIn('"module": "orders"', self.get("/api/file?module=orders&path=catalog.json")["content"])
        for query in ("module=orders&path=../identity/catalog.json", "module=../x&path=catalog.json"):
            self.assertEqual(self.status(Request(self.url + "/api/file?" + query)), 400)

    def test_foreign_host_origin_or_missing_token_is_refused(self):
        self.assertEqual(self.status(Request(self.url + "/api/overview", headers={"Host": "evil.example"})), 403)
        for token, origin in (("", None), ("wrong", None), (None, "https://example.com")):
            with self.subTest(token=token, origin=origin):
                self.assertEqual(self.status(self.post({"action": "run"}, token, origin)), 403)
        self.assertEqual(self.status(self.post({"action": "delete-everything"})), 400)

    def test_invalid_runs_are_refused_before_starting(self):
        for payload in ({"module": "orders", "command": "python"}, {"module": "missing", "command": ["x"]},
                        {"module": "orders", "backend": "codex-local", "prompt": ""}):
            with self.subTest(payload=payload):
                self.assertEqual(self.status(self.post({"action": "run", **payload})), 400)
        self.assertEqual(self.get("/api/overview")["operations"], [])

    def test_run_publish_and_job_detail(self):
        operation, _ = self.act({"action": "run", "module": "orders", "command": ["python", "-c", write("ui.txt", "ui")],
                                 "timeout": 30})
        self.assertEqual(operation["state"], "completed", operation)
        detail = self.get(f"/api/job?id={operation['jobId']}")
        self.assertEqual(detail["job"]["state"], "ready")
        self.assertIn("orders/ui.txt", detail["diff"])
        self.assertEqual([log["name"] for log in detail["logs"]], ["agent.log"])
        operation, _ = self.act({"action": "publish", "jobId": operation["jobId"]})
        self.assertEqual(operation["state"], "completed", operation)
        self.assertEqual((self.root / "orders/ui.txt").read_text(), "ui")

    def test_failed_operation_reports_its_error(self):
        operation, _ = self.act({"action": "run", "module": "orders", "command": ["python", "-c", "raise SystemExit(4)"]})
        self.assertEqual(operation["state"], "failed")
        self.assertIn("code 4", operation["error"])

    def test_create_module_through_http(self):
        operation, overview = self.act({"action": "create-module", "module": "payments", "description": "Payment module",
                                        "image": "module-runner-python:3.14", "readableModules": ["identity"], "exposeToAll": True})
        self.assertEqual(operation["state"], "completed", operation)
        self.assertIn("payments", [m["name"] for m in overview["modules"]])
        self.assertEqual((self.root / "payments/interface.inquiry.md").read_bytes(),
                         (self.root / "payments.inquiry.md").read_bytes())

    def test_logs_api_pages_filters_and_downloads(self):
        store = self.project.service.store
        store.put({"id": "logtest", "module": "orders", "backend": "docker", "state": "running",
                   "command": ["python"], "createdAt": 1})
        folder = self.project.repo.state / "jobs" / "logtest"
        folder.mkdir(parents=True)
        raw = b"FIRST\n" + b"x" * 130_000 + b"\nLAST\n"
        (folder / "agent.log").write_bytes(raw)
        listed = self.get("/api/logs?module=orders&backend=docker&state=running&q=logtest")
        self.assertEqual([job["id"] for job in listed["jobs"]], ["logtest"])
        self.assertEqual(self.get("/api/log?id=logtest&source=agent.log")["nextOffset"], 64000)
        tail = self.get("/api/log?id=logtest&source=agent.log&tail=1")
        self.assertTrue(tail["content"].endswith("LAST\n"))
        self.assertEqual(tail["totalBytes"], len(raw))
        with urlopen(self.url + "/api/log-download?id=logtest&source=agent.log") as response:
            self.assertIn("attachment", response.headers["Content-Disposition"])
            self.assertEqual(response.read(), raw)
        for source in ("../state.sqlite3", "response.txt"):
            self.assertEqual(self.status(Request(self.url + "/api/log?id=logtest&source=" + source)), 400)
        self.assertEqual(self.get("/api/logs?module=missing")["jobs"], [])

    def test_logs_outlive_the_dashboard_and_the_task(self):
        with self.assertRaises(Exception):
            self.project.run("import sys; print('partial agent output', flush=True); sys.exit(3)")
        job = self.project.service.status()[0]
        fresh = Dashboard(self.root, {"docker": self.project.fake})
        runner = fresh.logs.page(job["id"], "runner.log")
        self.assertEqual([e["state"] for e in runner["events"]], ["preparing", "running", "failed"])
        self.assertIn("code 3", runner["content"])
        self.assertIn("partial agent output", self.get(f"/api/log?id={job['id']}&source=agent.log")["content"])


if __name__ == "__main__":
    unittest.main()
