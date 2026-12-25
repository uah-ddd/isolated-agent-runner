"""Claiming and clearing agent drives, with temporary folders standing in for the drives."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workspace_runner import volumes
from workspace_runner.errors import PreconditionError, RunnerError
from workspace_runner.executors import ClaudeExecutor, Context
from workspace_runner.volumes import Drive


class DriveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.drives = []
        for index, letter in enumerate("PQ", 1):
            root = self.base / letter
            root.mkdir()
            self.drives.append(Drive(letter, f"ModuleAgent{index:02d}", root))
        self.labels = {drive.root: "AGENT" + drive.account[-2:] for drive in self.drives}
        for name, value in (("STATE", self.base / "state"), ("drives", lambda: self.drives),
                            ("volume_label", lambda root: self.labels[root])):
            patcher = patch.object(volumes, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_each_claim_gets_its_own_drive_until_none_is_left(self):
        first, second = volumes.claim("a"), volumes.claim("b")
        self.assertEqual([first.drive.letter, second.drive.letter], ["P", "Q"])
        with self.assertRaisesRegex(PreconditionError, "No free agent drive"):
            volumes.claim("c")
        self.assertEqual(first.release() + second.release(), [])
        self.assertEqual([d["state"] for d in volumes.overview()], ["free", "free"])

    def test_release_clears_the_drive(self):
        held = volumes.claim("a")
        (held.drive.root / "project/orders").mkdir(parents=True)
        (held.drive.root / "project/orders/x.txt").write_text("x")
        self.assertEqual(held.release(), [])
        self.assertEqual(list(held.drive.root.iterdir()), [])

    def test_files_the_runner_did_not_create_are_never_deleted(self):
        keep = self.drives[0].root / "mine.txt"
        keep.write_text("keep")
        held = volumes.claim("a")
        self.assertEqual(held.drive.letter, "Q")
        held.release()
        self.assertEqual(keep.read_text(), "keep")

    def test_a_volume_with_another_label_is_never_cleared(self):
        held = volumes.claim("a")
        file = held.drive.root / "file.txt"
        file.write_text("x")
        self.labels[held.drive.root] = "Backup"
        self.assertIn("left untouched", held.release()[0])
        self.assertTrue(file.exists())
        with self.assertRaisesRegex(RunnerError, "left untouched"):
            volumes.clear(held.drive)

    def test_recovery_clears_only_the_drive_of_that_execution(self):
        held = volumes.claim("crashed")
        (held.drive.root / "left.txt").write_text("x")
        held._held.__exit__(None, None, None)  # the process died: lock gone, record and files remain
        self.assertEqual(volumes.release("other"), [])
        self.assertTrue((held.drive.root / "left.txt").exists())
        self.assertEqual(volumes.release("crashed"), [])
        self.assertEqual(volumes.overview()[0]["state"], "free")

    @unittest.skipUnless(hasattr(subprocess, "STARTUPINFO"), "junctions are a Windows feature")
    def test_clearing_removes_a_junction_but_not_its_target(self):
        target = self.base / "target"
        target.mkdir()
        (target / "keep.txt").write_text("keep")
        held = volumes.claim("a")
        (held.drive.root / "sub").mkdir()
        for link in (held.drive.root / "link", held.drive.root / "sub/link"):
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
        self.assertEqual(held.release(), [])
        self.assertTrue((target / "keep.txt").exists())

    def test_the_agent_gets_the_proxy_and_certificates_but_no_secrets(self):
        executor = ClaudeExecutor(Context("a", "orders", self.base, self.base / "log"))
        executor.claim = volumes.claim("a")
        self.addCleanup(executor.cleanup)
        (executor.claim.drive.root / "home").mkdir()
        cert = self.base / "ca.pem"
        cert.write_text("-----BEGIN CERTIFICATE-----")
        env = {"HTTPS_PROXY": "http://127.0.0.1:1", "NODE_EXTRA_CA_CERTS": str(cert), "ANTHROPIC_AUTH_TOKEN": "secret"}
        with patch.dict("os.environ", env, clear=True):
            result = executor.network()
        self.assertEqual(set(result), {"HTTPS_PROXY", "NODE_EXTRA_CA_CERTS"})
        self.assertEqual(Path(result["NODE_EXTRA_CA_CERTS"]).read_text(), "-----BEGIN CERTIFICATE-----")
        cert.write_text("-----BEGIN PRIVATE KEY-----")
        for bad in ({"HTTPS_PROXY": "http://user:pass@host:1"}, {"NODE_EXTRA_CA_CERTS": str(cert)}):
            with patch.dict("os.environ", bad, clear=True), self.assertRaisesRegex(RunnerError, "must not receive"):
                executor.network()


if __name__ == "__main__":
    unittest.main()
