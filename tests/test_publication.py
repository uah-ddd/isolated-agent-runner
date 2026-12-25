import itertools
import unittest

from support import Project, add_item, write
from workspace_runner.contracts import module_files
from workspace_runner.errors import ConflictError, PreconditionError, RunnerError
from workspace_runner.files import File
from workspace_runner.locks import lock


class PublicationCase(unittest.TestCase):
    def setUp(self, **kwargs):
        self.project = Project(**kwargs)
        self.addCleanup(self.project.close)

    def candidate(self, module="orders", name="new.txt"):
        return self.project.run(write(name, module), module=module)


class PublishTests(PublicationCase):
    def test_publish_updates_checkout_and_public_guide(self):
        code = add_item("tested") + "; g=Path('interface.inquiry.md'); g.write_bytes(g.read_bytes()+b'\\n')"
        job = self.project.run(code, publish=True)
        self.assertEqual(job["state"], "completed")
        self.assertEqual(self.project.repo.head(), job["publishedCommit"])
        root = self.project.root
        self.assertIn('"tested"', (root / "orders/catalog.json").read_text())
        self.assertEqual((root / "orders.inquiry.md").read_bytes(), (root / "orders/interface.inquiry.md").read_bytes())
        self.assertEqual(job["checks"][0]["exitCode"], 0)
        self.project.repo.clean()

    def test_candidates_of_two_modules_merge(self):
        orders, identity = self.candidate("orders"), self.candidate("identity")
        self.project.service.publish(identity["id"])
        self.assertEqual(self.project.service.publish(orders["id"])["state"], "completed")
        self.assertTrue((self.project.root / "orders/new.txt").exists())
        self.assertTrue((self.project.root / "identity/new.txt").exists())

    def test_conflict_keeps_head_and_candidate(self):
        job = self.project.run(write("catalog.json", '{"module": "orders", "items": [1]}\n'))
        head = self.project.commit({"orders/catalog.json": '{"module": "orders", "items": [2]}\n'})
        with self.assertRaises(ConflictError):
            self.project.service.publish(job["id"])
        self.assertEqual(self.project.repo.head(), head)
        self.assertEqual(self.project.service.status(job["id"])["state"], "conflict")
        self.project.repo.git("cat-file", "-e", job["candidateCommit"])

    def test_dirty_checkout_keeps_the_candidate_ready(self):
        job = self.candidate()
        stray = self.project.root / "orders/stray.txt"
        stray.write_text("user file")
        with self.assertRaises(PreconditionError):
            self.project.service.publish(job["id"])
        self.assertEqual(self.project.service.status(job["id"])["state"], "ready")
        self.assertEqual(stray.read_text(), "user file")
        stray.unlink()
        result = self.project.service.publish(job["id"])
        self.assertEqual(result["state"], "completed")
        self.assertNotIn("error", result)

    def test_failed_check_is_not_published(self):
        head = self.project.repo.head()
        with self.assertRaisesRegex(RunnerError, "code 1"):
            self.project.run(write("catalog.json", "{}"), publish=True)
        self.assertEqual(self.project.repo.head(), head)
        job = self.project.service.status()[0]
        self.assertEqual(job["state"], "failed")
        self.assertIn(b"Traceback", (self.project.repo.state / "jobs" / job["id"] / "check-0.log").read_bytes())
        self.project.repo.clean()

    def test_only_ready_jobs_publish(self):
        job = self.project.run("print('x')", publish=True)
        with self.assertRaisesRegex(RunnerError, "not ready"):
            self.project.service.publish(job["id"])

    def test_out_of_scope_candidate_is_refused(self):
        job = self.candidate()
        repo = self.project.repo
        files = repo.files(job["baseCommit"])
        tree = {f"orders/{n}": f for n, f in module_files(files, "orders").items()}
        tree["identity/catalog.json"] = File(b'{"module": "identity", "items": ["forged"]}\n')
        forged = repo.build_commit(repo.state / "forged.index", job["baseCommit"], tree, "forged")
        repo.keep(job["id"], forged)
        record = self.project.service.status(job["id"])
        record["candidateCommit"] = forged
        self.project.service.store.put(record)
        with self.assertRaisesRegex(RunnerError, "Out-of-scope"):
            self.project.service.publish(job["id"])
        self.assertEqual(self.project.service.status(job["id"])["state"], "failed")


class DriftTests(PublicationCase):
    def setUp(self):
        super().setUp(modules=("identity", "orders", "payments"))

    def change(self, edit):
        config = self.project.config()
        edit(config["modules"])
        self.project.write_config(config)

    def test_changed_execution_config_needs_a_rerun(self):
        for edit in (lambda m: m["orders"].update(image="python:3.13-alpine"),
                     lambda m: m["orders"]["checks"].append(["python", "-c", "pass"]),
                     lambda m: m["orders"]["readableModules"].remove("identity")):
            with self.subTest():
                job = self.candidate()
                self.change(edit)
                with self.assertRaisesRegex(ConflictError, "execution configuration"):
                    self.project.service.publish(job["id"])

    def test_added_read_permission_is_compatible(self):
        self.change(lambda m: m["orders"].update(readableModules=["identity"]))
        job = self.candidate()
        self.change(lambda m: m["orders"]["readableModules"].append("payments"))
        self.assertEqual(self.project.service.publish(job["id"])["state"], "completed")

    def test_changed_dependency_guide_needs_a_rerun(self):
        job = self.candidate()
        guide = (self.project.root / "identity.inquiry.md").read_bytes() + b"\n"
        self.project.commit({"identity.inquiry.md": guide, "identity/interface.inquiry.md": guide})
        with self.assertRaisesRegex(ConflictError, "Dependency guide changed"):
            self.project.service.publish(job["id"])


class ConcurrencyTests(unittest.TestCase):
    """B1: checks run without the project lock; a moved branch means re-integration."""

    def start(self, on_check):
        def on_execute(context, argv):
            if "-check-" in context.resource:
                on_check(context)
        project = Project(on_execute=on_execute)
        self.addCleanup(project.close)
        return project

    def test_project_lock_is_free_during_checks(self):
        observed = []
        project = self.start(lambda c: observed.append(self.try_lock(project)))
        project.run(write("x.txt", "x"), publish=True)
        self.assertEqual(observed, [True])

    @staticmethod
    def try_lock(project):
        try:
            with lock(project.repo.state / "locks" / "publication.lock"):
                return True
        except PreconditionError:
            return False

    def test_branch_moving_during_checks_triggers_recheck(self):
        moved = []

        def move_once(context):
            if not moved:
                moved.append(project.commit({"identity/during.txt": "x"}))
        project = self.start(move_once)
        job = project.run(write("x.txt", "x"), publish=True)
        self.assertEqual(job["state"], "completed")
        files = project.repo.files(job["publishedCommit"])
        self.assertIn("identity/during.txt", files)
        self.assertIn("orders/x.txt", files)
        checks = [c for c in project.fake.contexts if "-check-" in c.resource]
        self.assertEqual(len(checks), 2)
        self.assertEqual(len(job["resources"]), 2)

    def test_branch_that_never_settles_is_a_conflict(self):
        counter = itertools.count()
        project = self.start(lambda c: project.commit({f"identity/x{next(counter)}.txt": "x"}))
        with self.assertRaisesRegex(ConflictError, "kept moving"):
            project.run(write("x.txt", "x"), publish=True)
        self.assertEqual(project.service.status()[0]["state"], "conflict")


if __name__ == "__main__":
    unittest.main()
