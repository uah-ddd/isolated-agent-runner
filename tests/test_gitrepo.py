import tempfile
import unittest
from pathlib import Path

from workspace_runner import proc
from workspace_runner.contracts import module_files
from workspace_runner.errors import ConflictError, PreconditionError, RunnerError
from workspace_runner.files import File
from workspace_runner.gitrepo import Repository, clean_env
from workspace_runner.service import init_project


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "project"
        init_project(self.root, ["identity", "orders"])
        self.repo = Repository(self.root)

    def commit(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        self.repo.git("add", "--all")
        self.repo.git("commit", "-m", f"Change {name}")
        return self.repo.head()

    def candidate(self, module, job, changes):
        base = self.repo.head()
        tree = module_files(self.repo.files(base), module)
        tree.update(changes)
        updates = {f"{module}/{name}": file for name, file in tree.items()}
        index = self.repo.state / "jobs" / job / "candidate.index"
        return base, self.repo.build_commit(index, base, updates, f"job {job}", remove_prefix=module + "/")

    def test_unmanaged_repository_is_refused_untouched(self):
        plain = self.tmp / "plain"
        proc.run(["git", "init", str(plain)], env=clean_env())
        with self.assertRaisesRegex(RunnerError, "unmanaged"):
            Repository(plain)
        self.assertFalse((plain / ".git" / "module-runner").exists())
        with self.assertRaisesRegex(RunnerError, "managed project"):
            Repository(self.tmp)

    def test_build_commit_leaves_checkout_and_index_untouched(self):
        base, commit = self.candidate("orders", "j1", {"new.txt": File(b"new")})
        self.assertEqual(self.repo.head(), base)
        self.assertFalse((self.root / "orders/new.txt").exists())
        self.repo.clean()
        self.assertEqual(self.repo.files(commit)["orders/new.txt"].content, b"new")
        self.assertEqual(self.repo.changed_paths(base, commit), ["orders/new.txt"])

    def test_build_commit_removes_deleted_module_files(self):
        base = self.commit("orders/old.txt", b"old")
        tree = module_files(self.repo.files(base), "orders")
        del tree["old.txt"]
        commit = self.repo.build_commit(self.repo.state / "x.index", base,
                                        {f"orders/{n}": f for n, f in tree.items()}, "drop", remove_prefix="orders/")
        files = self.repo.files(commit)
        self.assertNotIn("orders/old.txt", files)
        self.assertIn("identity/catalog.json", files)

    def test_three_way_merge_keeps_both_sides(self):
        base, candidate = self.candidate("orders", "j3", {"new.txt": File(b"orders")})
        current = self.commit("identity/new.txt", b"identity")
        merged = self.repo.integrate(current, candidate, base, "merge")
        files = self.repo.files(merged)
        self.assertEqual(files["orders/new.txt"].content, b"orders")
        self.assertEqual(files["identity/new.txt"].content, b"identity")
        self.repo.publish_ref(self.repo.branch(), current, merged)
        self.repo.materialize(current, merged)
        self.assertEqual((self.root / "orders/new.txt").read_bytes(), b"orders")

    def test_integrate_without_divergence_is_the_candidate(self):
        base, candidate = self.candidate("orders", "j4", {"new.txt": File(b"x")})
        self.assertEqual(self.repo.integrate(base, candidate, base, "merge"), candidate)

    def test_conflict_raises_and_keeps_head(self):
        base, candidate = self.candidate("orders", "j5", {"catalog.json": File(b'{"a": 1}\n')})
        current = self.commit("orders/catalog.json", b'{"b": 2}\n')
        with self.assertRaises(ConflictError):
            self.repo.integrate(current, candidate, base, "merge")
        self.assertEqual(self.repo.head(), current)
        self.repo.clean()

    def test_uncommitted_and_ignored_files_are_a_precondition(self):
        (self.root / "orders/catalog.json").write_text("user edit")
        with self.assertRaisesRegex(PreconditionError, "uncommitted"):
            self.repo.clean()
        self.repo.git("checkout", "--", "orders/catalog.json")
        self.commit(".gitignore", b"*.log\n")
        (self.root / "debug.log").write_text("x")
        with self.assertRaises(PreconditionError):
            self.repo.clean()

    def test_publish_ref_is_compare_and_swap(self):
        base, candidate = self.candidate("orders", "j6", {"new.txt": File(b"x")})
        current = self.commit("identity/x.txt", b"x")
        with self.assertRaises(RunnerError):
            self.repo.publish_ref(self.repo.branch(), base, candidate)
        self.assertEqual(self.repo.head(), current)

    def test_links_in_history_are_refused(self):
        env = {"GIT_INDEX_FILE": str(self.repo.state / "link.index")}
        self.repo.git("read-tree", "HEAD", env=env)
        oid = self.repo.git("hash-object", "-w", "--stdin", data=b"/etc/passwd").stdout.decode().strip()
        self.repo.git("update-index", "--add", "--cacheinfo", "120000", oid, "orders/link", env=env)
        tree = self.repo.git("write-tree", env=env).stdout.decode().strip()
        commit = self.repo.git("commit-tree", tree, "-p", "HEAD", "-m", "link").stdout.decode().strip()
        with self.assertRaisesRegex(RunnerError, "Unsupported Git entry"):
            self.repo.files(commit)

    def test_recovery_finishes_an_interrupted_checkout(self):
        base, candidate = self.candidate("orders", "j7", {"new.txt": File(b"new")})
        self.repo.publish_ref(self.repo.branch(), base, candidate)
        self.repo.recover_materialization(base, candidate)
        self.assertEqual((self.root / "orders/new.txt").read_bytes(), b"new")
        self.repo.clean()

    def test_recovery_preserves_an_independent_edit(self):
        base, candidate = self.candidate("orders", "j8", {"catalog.json": File(b"candidate")})
        self.repo.publish_ref(self.repo.branch(), base, candidate)
        (self.root / "orders/catalog.json").write_bytes(b"user change")
        with self.assertRaisesRegex(RunnerError, "independently"):
            self.repo.recover_materialization(base, candidate)
        self.assertEqual((self.root / "orders/catalog.json").read_bytes(), b"user change")

    def test_user_hooks_never_run(self):
        hooks = self.root / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        hook = hooks / "pre-commit"
        hook.write_bytes(b"#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.commit("orders/x.txt", b"x")  # fails if the hook runs


if __name__ == "__main__":
    unittest.main()
