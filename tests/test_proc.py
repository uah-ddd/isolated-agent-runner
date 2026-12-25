import sys
import tempfile
import time
import unittest
from pathlib import Path

from workspace_runner import proc
from workspace_runner.errors import RunnerError


class RunTests(unittest.TestCase):
    def test_output_exit_code_and_missing_program(self):
        result = proc.run([sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr)"])
        self.assertEqual((result.stdout.strip(), result.stderr.strip()), (b"out", b"err"))
        with self.assertRaisesRegex(RunnerError, "exit 3"):
            proc.run([sys.executable, "-c", "raise SystemExit(3)"])
        self.assertEqual(proc.run([sys.executable, "-c", "raise SystemExit(3)"], check=False).returncode, 3)
        with self.assertRaisesRegex(RunnerError, "Command failed"):
            proc.run(["module-runner-no-such-program"])

    def test_short_commands_time_out(self):
        with self.assertRaisesRegex(RunnerError, "Command failed"):
            proc.run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.5)


class LoggedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.log = self.dir / "logs" / "task.log"

    def test_streams_stdin_and_exit_code(self):
        script = "import sys; print(sys.stdin.read().upper()); print('ERR', file=sys.stderr); raise SystemExit(4)"
        code = proc.run_logged([sys.executable, "-c", script], self.log, timeout=30, label="Task", data=b"hello")
        self.assertEqual(code, 4)
        self.assertIn(b"HELLO", self.log.read_bytes())
        self.assertIn(b"ERR", self.log.read_bytes())

    def test_timeout_kills_the_whole_tree(self):
        beat = self.dir / "beat"
        child = ("import pathlib, sys, time\n"
                 "while True:\n"
                 "    pathlib.Path(sys.argv[1]).write_text(str(time.time())); time.sleep(0.1)\n")
        parent = (f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}, {str(beat)!r}]); "
                  "time.sleep(60)")
        with self.assertRaisesRegex(RunnerError, "exceeded 3 seconds"):
            proc.run_logged([sys.executable, "-c", parent], self.log, timeout=3, label="Task", new_group=True)
        time.sleep(0.5)
        first = beat.read_text()
        time.sleep(0.6)
        self.assertEqual(beat.read_text(), first, "a grandchild survived the timeout")

    def test_before_stop_runs_and_grace_lets_output_drain(self):
        calls = []
        script = "import time; time.sleep(1); print('DRAINED', flush=True)"
        with self.assertRaisesRegex(RunnerError, "exceeded"):
            proc.run_logged([sys.executable, "-c", script], self.log, timeout=0.2, label="Task",
                            grace=10, before_stop=lambda: calls.append("stop"))
        self.assertEqual(calls, ["stop"])
        self.assertIn(b"DRAINED", self.log.read_bytes())


if __name__ == "__main__":
    unittest.main()
