"""cancel, recover, read and create-module on the service layer."""
import json
import unittest
from unittest.mock import patch

from support import Project, write
from workspace_runner.errors import ConflictError, PreconditionError, RunnerError


class AdminCase(unittest.TestCase):
    def setUp(self):
        self.project = Project()
        self.addCleanup(self.project.close)
        self.service, self.repo, self.root = self.project.service, self.project.repo, self.project.root

    def interrupted(self, method, code=write("new.txt", "recoverable")):
        """A ready candidate whose publication stops inside repo.<method>."""
        job = self.project.run(code)
        with patch.object(self.repo, method, side_effect=RunnerError("injected interruption")):
            with self.assertRaisesRegex(RunnerError, "injected"):
                self.service.publish(job["id"])
        self.assertEqual(self.service.status(job["id"])["state"], "needs_recovery")
        return job


class CancelTests(AdminCase):
    def test_cancelled_candidate_is_kept_but_never_publishes(self):
        job = self.project.run(write("new.txt", "x"))
        cancelled = self.service.cancel(job["id"])
        self.assertEqual(cancelled["state"], "cancelled")
        with self.assertRaisesRegex(RunnerError, "not ready"):
            self.service.publish(job["id"])
        self.repo.git("cat-file", "-e", job["candidateCommit"])
        self.assertEqual(self.project.run("print('module is free')")["state"], "ready")

    def test_only_ready_jobs_cancel(self):
        job = self.project.run("print('x')", publish=True)
        with self.assertRaisesRegex(RunnerError, "ready jobs only"):
            self.service.cancel(job["id"])


class RecoverTests(AdminCase):
    def test_interrupted_checkout_is_finished_and_recovery_is_idempotent(self):
        job = self.interrupted("materialize")
        recovered = self.service.recover(job["id"])
        self.assertEqual(recovered["state"], "completed")
        self.assertEqual((self.root / "orders/new.txt").read_text(), "recoverable")
        self.assertEqual(self.repo.head(), recovered["publishedCommit"])
        again = self.service.recover(job["id"])
        self.assertEqual((again["state"], again["publishedCommit"]), ("completed", recovered["publishedCommit"]))
        self.repo.clean()

    def test_interruption_before_the_ref_moved_is_published(self):
        before = self.repo.head()
        job = self.interrupted("publish_ref")
        self.assertEqual(self.repo.head(), before)
        recovered = self.service.recover(job["id"])
        self.assertEqual(self.repo.head(), recovered["publishedCommit"])
        self.assertTrue((self.root / "orders/new.txt").is_file())

    def test_user_edits_are_never_overwritten(self):
        # Before the ref moved: the checkout must be clean.
        job = self.interrupted("publish_ref")
        marker = self.root / "identity/private.txt"
        marker.write_bytes(b"independent user change")
        with self.assertRaises(PreconditionError):
            self.service.recover(job["id"])
        self.assertEqual(marker.read_bytes(), b"independent user change")
        self.assertEqual(self.service.status(job["id"])["state"], "needs_recovery")
        marker.unlink()
        self.service.recover(job["id"])

    def test_user_edit_after_the_ref_moved_is_preserved(self):
        job = self.interrupted("materialize", write("catalog.json", '{"module": "orders", "items": [1]}\n'))
        catalog = self.root / "orders/catalog.json"
        original = catalog.read_bytes()
        catalog.write_bytes(b"independent user change")
        with self.assertRaisesRegex(RunnerError, "independently modified"):
            self.service.recover(job["id"])
        self.assertEqual(catalog.read_bytes(), b"independent user change")
        self.assertEqual(self.service.status(job["id"])["state"], "needs_recovery")
        catalog.write_bytes(original)
        self.assertEqual(self.service.recover(job["id"])["state"], "completed")
        self.repo.clean()

    def test_diverged_branch_is_a_conflict(self):
        job = self.interrupted("publish_ref")
        self.project.commit({"identity/other.txt": "moved"})
        with self.assertRaisesRegex(ConflictError, "diverged"):
            self.service.recover(job["id"])

    def test_orphaned_execution_is_cancelled_and_resources_released(self):
        job = self.project.run("print('x')")
        record = self.service.status(job["id"])
        record.update(state="running")
        record["resources"].append(job["id"] + "-check-0")
        self.service.store.put(record)
        recovered = self.service.recover(job["id"])
        self.assertEqual(recovered["state"], "cancelled")
        self.assertEqual(self.project.fake.released, [job["id"], job["id"] + "-check-0"])
        self.assertEqual(recovered["cleanupErrors"], [])

    def test_ready_candidate_is_left_ready(self):
        job = self.project.run("print('x')")
        self.assertEqual(self.service.recover(job["id"])["state"], "ready")

    def test_recovery_cannot_preempt_a_live_job(self):
        job = self.project.run("print('x')")
        with self.service.module_lock("orders"):
            with self.assertRaisesRegex(PreconditionError, "busy"):
                self.service.recover(job["id"])

    def test_pending_publication_blocks_new_work_until_recovered(self):
        job = self.interrupted("materialize")
        with self.assertRaisesRegex(PreconditionError, "Recover pending"):
            self.project.run("print('x')", module="identity")
        self.service.recover(job["id"])
        self.assertEqual(self.project.run("print('x')", module="identity")["state"], "ready")


class ReadTests(AdminCase):
    def test_only_declared_permitted_artifacts_are_readable(self):
        result = self.service.read("orders", "identity:catalog")
        self.assertEqual(result["receipt"]["sourcePath"], "identity/catalog.json")
        self.assertEqual(result["receipt"]["providerCommit"], self.repo.head())
        self.assertIn("data", result["file"])
        with self.assertRaisesRegex(RunnerError, "Unknown public artifact"):
            self.service.read("orders", "identity:private")
        with self.assertRaisesRegex(RunnerError, "cannot call"):
            self.service.read("orders", "orders:catalog")


class CreateModuleTests(AdminCase):
    def test_creation_publishes_a_complete_module_and_permissions(self):
        before = self.repo.files(self.repo.head())
        job = self.service.create_module("payments", description="处理付款", readable_modules=["orders"])
        self.assertEqual((job["state"], job["backend"], job["action"]), ("completed", "project-admin", "create-module"))
        after = self.repo.files(self.repo.head())
        config = json.loads(after["runner.json"].content)
        self.assertEqual(config["modules"]["payments"]["readableModules"], ["orders"])
        self.assertIn("payments", config["modules"]["orders"]["readableModules"])
        self.assertEqual(after["payments.inquiry.md"], after["payments/interface.inquiry.md"])
        self.assertIn("payments/dependencies.inquiry.md", after)
        self.assertEqual(json.loads(after["payments/catalog.json"].content), {"module": "payments", "items": []})
        self.assertIn("处理付款", after["payments/interface.inquiry.md"].content.decode())
        for name, content in before.items():
            if name != "runner.json":
                self.assertEqual(after[name], content)
        self.assertEqual(self.project.run("print('x')", module="payments", publish=True)["state"], "completed")

    def test_private_module_does_not_widen_existing_permissions(self):
        self.service.create_module("internalTools", expose_to_all=False)
        config = self.project.config()
        self.assertNotIn("internalTools", config["modules"]["orders"]["readableModules"])
        self.assertEqual(config["modules"]["internalTools"]["readableModules"], [])

    def test_invalid_or_duplicate_creation_changes_nothing(self):
        before = self.repo.head()
        cases = [("orders", {}), ("Orders", {}), ("../escape", {}), ("a" * 65, {}), ("newModule", {"image": ""}),
                 ("newModule", {"readable_modules": ["missing"]}), ("newModule", {"readable_modules": ["orders", "orders"]}),
                 ("newModule", {"description": "x" * 501}), ("newModule", {"expose_to_all": "yes"})]
        for module, options in cases:
            with self.subTest(module=module, options=options), self.assertRaises(RunnerError):
                self.service.create_module(module, **options)
            self.assertEqual(self.repo.head(), before)
        self.repo.clean()

    def test_dirty_project_and_existing_paths_are_preserved(self):
        marker = self.root / "orders/user-edit.txt"
        marker.write_text("unsaved work")
        with self.assertRaises(PreconditionError):
            self.service.create_module("payments")
        self.assertEqual(marker.read_text(), "unsaved work")
        marker.unlink()
        (self.root / "payments").mkdir()  # an empty directory is invisible to Git, but still kept
        with self.assertRaisesRegex(RunnerError, "已存在"):
            self.service.create_module("payments")
        self.assertTrue((self.root / "payments").is_dir())

    def test_interrupted_registration_recovers(self):
        for method in ("publish_ref", "materialize"):
            with self.subTest(method=method):
                name = "pay" + method.replace("_", "")
                with patch.object(self.repo, method, side_effect=RunnerError("injected interruption")):
                    with self.assertRaises(RunnerError):
                        self.service.create_module(name)
                job = self.service.status()[0]
                self.assertEqual(job["state"], "needs_recovery")
                self.assertEqual(self.service.recover(job["id"])["state"], "completed")
                self.assertTrue((self.root / name / "catalog.json").is_file())
                self.assertIn(name, self.project.config()["modules"])
                self.repo.clean()

    def test_older_candidate_publishes_after_a_new_module(self):
        job = self.project.run(write("new.txt", "old module task"))
        self.service.create_module("payments", readable_modules=["orders"])
        self.assertEqual(self.service.publish(job["id"])["state"], "completed")
        self.assertEqual((self.root / "orders/new.txt").read_text(), "old module task")
        self.assertTrue((self.root / "payments/catalog.json").is_file())
