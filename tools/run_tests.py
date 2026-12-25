"""Run tests with an unambiguous exit code and a UTF-8 result artifact on Windows."""
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "verification"
sys.path.insert(0, str(ROOT))


class Output:
    def __init__(self, file):
        self.file = file

    def write(self, value):
        sys.stdout.write(value)
        self.file.write(value)

    def flush(self):
        sys.stdout.flush()
        self.file.flush()


if __name__ == "__main__":
    if "--volumes" in sys.argv:
        os.environ["RUN_VOLUME_TESTS"] = "1"
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    OUTPUT.mkdir(exist_ok=True)
    with (OUTPUT / "test-results.txt").open("w", encoding="utf-8") as file:
        result = unittest.TextTestRunner(stream=Output(file), verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
