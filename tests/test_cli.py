import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from support import fake_executor
from workspace_runner import cli
from workspace_runner.errors import RunnerError
from workspace_runner.gitrepo import Repository
from workspace_runner.service import init_project
from workspace_runner.templates import DEFAULT_IMAGE


class InitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_creates_a_managed_project_without_demo_files(self):
        result = init_project(self.tmp / "p", ["identity", "orders"])
        repo = Repository(self.tmp / "p")
        self.assertEqual(result["commit"], repo.head())
        self.assertEqual(sorted(repo.paths("HEAD")), [
            "identity.inquiry.md", "identity/catalog.json", "identity/dependencies.inquiry.md",
            "identity/interface.inquiry.md", "orders.inquiry.md", "orders/catalog.json",
            "orders/dependencies.inquiry.md", "orders/interface.inquiry.md", "runner.json"])
        config = json.loads((self.tmp / "p/runner.json").read_text())
        self.assertEqual(config["modules"]["orders"]["readableModules"], ["identity"])
        repo.clean()
        self.assertNotIn(b"\r\n", (self.tmp / "p/orders/interface.inquiry.md").read_bytes())

    def test_refuses_a_nonempty_directory_untouched(self):
        (self.tmp / "p").mkdir()
        (self.tmp / "p/keep.txt").write_text("mine")
        with self.assertRaisesRegex(RunnerError, "empty directory"):
            init_project(self.tmp / "p", ["orders"])
        self.assertEqual([p.name for p in (self.tmp / "p").iterdir()], ["keep.txt"])

    def test_refuses_invalid_module_lists(self):
        for index, modules in enumerate((["a", "a"], ["orders", "orDers"], ["Orders"], [])):
            with self.subTest(modules=modules), self.assertRaises(RunnerError):
                init_project(self.tmp / f"p{index}", modules)


class CliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.project = self.tmp / "project"

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv), executors={"docker": fake_executor()})
        return code, json.loads(out.getvalue() or err.getvalue())

    def test_init_run_publish_status(self):
        code, result = self.cli("init", self.project, "--modules", "identity", "orders")
        self.assertEqual(code, 0)
        command = self.tmp / "command.json"
        # Windows editors often save with a byte order mark.
        command.write_text(json.dumps(["python", "-c", "print('hi')"]), encoding="utf-8-sig")
        code, job = self.cli("run", self.project, "orders", "--command-file", command, "--input", "identity:catalog")
        self.assertEqual((code, job["state"]), (0, "ready"))
        code, job = self.cli("publish", self.project, job["id"])
        self.assertEqual((code, job["state"]), (0, "completed"))
        self.assertEqual(self.cli("status", self.project, job["id"])[1]["state"], "completed")
        self.assertEqual(len(self.cli("status", self.project)[1]), 1)

    def test_errors_are_json_with_exit_code_1(self):
        code, result = self.cli("status", self.tmp)
        self.assertEqual(code, 1)
        self.assertIn("managed project", result["error"])
        self.cli("init", self.project)
        bad = self.tmp / "bad.json"
        bad.write_text('"python"')
        code, result = self.cli("run", self.project, "orders", "--command-file", bad)
        self.assertEqual(code, 1)
        self.assertIn("命令", result["error"])

    def test_admin_subcommands(self):
        self.cli("init", self.project)
        code, job = self.cli("create-module", self.project, "payments", "--readable", "orders", "--private")
        self.assertEqual((code, job["state"], job["backend"]), (0, "completed", "project-admin"))
        config = json.loads((self.project / "runner.json").read_text())
        self.assertEqual(config["modules"]["payments"]["readableModules"], ["orders"])
        self.assertNotIn("payments", config["modules"]["orders"]["readableModules"])
        code, result = self.cli("read", self.project, "payments", "orders:catalog")
        self.assertEqual((code, result["receipt"]["sourcePath"]), (0, "orders/catalog.json"))
        command = self.tmp / "command.json"
        command.write_text(json.dumps(["python", "-c", "print('hi')"]))
        _, job = self.cli("run", self.project, "orders", "--command-file", command)
        self.assertEqual(self.cli("cancel", self.project, job["id"])[1]["state"], "cancelled")
        self.assertEqual(self.cli("recover", self.project, job["id"])[1]["state"], "cancelled")

    def test_doctor_reports_git_the_check_engine_and_images(self):
        checker = fake_executor()
        checker.doctor = staticmethod(lambda images: {"containerOS": "linux", "images": images})
        init_project(self.project, ["orders"])
        init_project(self.tmp / "custom", ["orders"], image="custom:1")
        for argv, images in ((["doctor"], [DEFAULT_IMAGE]), (["doctor", self.project], [DEFAULT_IMAGE]),
                             (["doctor", self.tmp / "custom"], ["custom:1"])):
            out = io.StringIO()
            with self.subTest(argv=argv), contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(argv, executors={"docker": checker}), 0)
                result = json.loads(out.getvalue())
                self.assertTrue(result["git"].startswith("git version"))
                self.assertEqual((result["containerOS"], result["images"]), ("linux", images))

    def test_ui_starts_the_dashboard(self):
        with patch("workspace_runner.web.serve") as serve:
            self.assertEqual(cli.main(["ui", self.project, "--port", "9999"]), 0)
        serve.assert_called_once_with(self.project, 9999, False)


if __name__ == "__main__":
    unittest.main()
