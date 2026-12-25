import os
import tempfile
import unittest
from pathlib import Path

from workspace_runner.errors import RunnerError
from workspace_runner.files import (MAX_FILE, MAX_FILES, File, check_files, check_paths, dump_json, read_directory,
                                    safe_path, write_directory)


class PathRuleTests(unittest.TestCase):
    def test_rejects_traversal_aliases_and_reserved_names(self):
        for path in ("../a", "/a", "a//b", "a\\b", "a/./b", "A/.git/config", "a:N", "a. ", "a/b ",
                     "CON.txt", "lpt1", "a\x00b", "", "é"):
            with self.subTest(path=path), self.assertRaises(RunnerError):
                safe_path(path)

    def test_accepts_ordinary_paths(self):
        for path in ("a", "a/b.txt", "inputs/identity/catalog", "中文/说明.md", ".github/x.yml"):
            self.assertEqual(safe_path(path), path)

    def test_case_and_file_directory_collisions(self):
        for paths in (["A/x", "a/y"], ["a", "a/b"], ["Readme.md", "README.md"]):
            with self.subTest(paths=paths), self.assertRaises(RunnerError):
                check_paths(paths)
        check_paths(["a/x", "a/y", "b"])

    def test_credentials_and_caches_are_never_published(self):
        for name in (".env", "x/.aws/credentials", "node_modules/x", "src/__pycache__/m.pyc", ".SSH/id"):
            with self.subTest(name=name), self.assertRaises(RunnerError):
                check_files({name: File(b"secret")})

    def test_budgets_and_types(self):
        with self.assertRaisesRegex(RunnerError, "4 MiB"):
            check_files({"big": File(b"x" * (MAX_FILE + 1))})
        with self.assertRaisesRegex(RunnerError, "budget"):
            check_files({f"f{i}": File(b"") for i in range(MAX_FILES + 1)})
        with self.assertRaisesRegex(RunnerError, "Unsupported"):
            check_files({"link": File(b"x", "120000")})

    def test_file_record_round_trip_and_validation(self):
        original = File(b"\x00binary\xff", "100755")
        self.assertEqual(File.decode(original.encoded()), original)
        for value in ({"data": "eA==", "mode": "120000"}, {"data": "not base64!", "mode": "100644"}, "x", {}):
            with self.subTest(value=value), self.assertRaises(RunnerError):
                File.decode(value)


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_write_then_read_keeps_content_and_mode(self):
        files = {"a.txt": File(b"a"), "bin/run": File(b"#!/bin/sh\n", "100755"), "d/e/f": File(b"")}
        write_directory(self.root, files)
        self.assertEqual(read_directory(self.root, {name: f.mode for name, f in files.items()}), files)

    def test_hard_links_are_refused(self):
        (self.root / "a").write_bytes(b"a")
        os.link(self.root / "a", self.root / "b")
        with self.assertRaisesRegex(RunnerError, "hard links"):
            read_directory(self.root)

    def test_links_are_refused(self):
        target = self.root / "target"
        target.mkdir()
        try:
            os.symlink(target, self.root / "link", target_is_directory=True)
        except OSError:
            if os.name != "nt":
                raise
            # Unprivileged Windows cannot create symlinks; a junction is the same kind of reparse point.
            import _winapi
            _winapi.CreateJunction(str(target), str(self.root / "link"))
        with self.assertRaisesRegex(RunnerError, "links"):
            read_directory(self.root)

    def test_dump_json_is_atomic_utf8_lf(self):
        path = self.root / "x" / "v.json"
        dump_json(path, {"名": 1})
        self.assertEqual(path.read_bytes(), '{\n  "名": 1\n}\n'.encode())
        self.assertEqual(list(path.parent.iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
