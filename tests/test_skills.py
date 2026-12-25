"""The bundled Inquiry skill and the documents generated under it."""
import unittest
from pathlib import Path

from workspace_runner.skills import inquiry_files, inquiry_version
from workspace_runner.templates import starter_files

ROOT = Path(__file__).resolve().parents[1]


class InquirySkillTests(unittest.TestCase):
    def test_new_module_documents_declare_the_bundled_version(self):
        files = starter_files("orders")
        for name in ("interface.inquiry.md", "dependencies.inquiry.md"):
            self.assertIn(f"\ninquiry_version: {inquiry_version()}\n", files[name].content.decode("utf-8"))

    def test_the_development_copy_matches_the_bundled_skill(self):
        for name, file in inquiry_files().items():
            copy = ROOT / ".claude/skills/inquiry" / name
            self.assertEqual(copy.read_bytes(), file.content, name)


if __name__ == "__main__":
    unittest.main()
