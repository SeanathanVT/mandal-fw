import contextlib
import io
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mandal_store import ROOT, DataFolder

import adfu_flash
from mandal import job, store

SLOW_WRITE = """
import time
print("Writing. No progress is shown.")
time.sleep(1.5)
print("DONE. Now: power switch OFF")
"""


class TestRun(DataFolder):
    def setUp(self):
        super().setUp()
        tools = self.tmp / "tools"
        tools.mkdir()
        self.script = tools / "script.py"
        patch = mock.patch.object(job, "TOOLS", tools)
        patch.start()
        self.addCleanup(patch.stop)
        self.log = job.log_path("test")

    def lock(self):
        lock = job.lock()
        self.addCleanup(lock.close)
        return lock

    def run_job(self, code, *args):
        self.script.write_text(code)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = job.run("script.py", list(args), self.log, self.lock())
        return result, out.getvalue()

    def start_cli(self, code):
        """job.run in its own process, as the command line has it."""
        self.script.write_text(code)
        cli = ("import sys; sys.path.insert(0, %r)\nfrom pathlib import Path\nfrom mandal import job\n"
               "job.TOOLS = Path(%r)\nsys.exit(job.run('script.py', [], Path(%r), job.lock()))" % (str(ROOT), str(job.TOOLS), str(self.log)))
        process = subprocess.Popen([sys.executable, "-c", cli], stdout=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(process.wait)
        self.wait(lambda: self.log.exists() and self.log.read_text())
        return process

    def wait(self, ready, seconds=10):
        end = time.monotonic() + seconds
        while not ready():
            self.assertLess(time.monotonic(), end, "timed out")
            time.sleep(0.02)

    def test_output_reaches_log_and_terminal(self):
        code = "import sys; print('é', *sys.argv[1:]); print('error', file=sys.stderr)"
        result, out = self.run_job(code, "a b")
        self.assertEqual((result, out), (0, "é a b\nerror\n\n"))  # a blank line before what mandal says
        self.assertEqual(self.log.read_text(), "é a b\nerror\n")

    def test_exit_code(self):
        self.assertEqual(self.run_job("raise SystemExit('STOP: no')"), (1, "STOP: no\n\n"))

    def test_child_survives_a_closed_terminal(self):
        cli = self.start_cli(SLOW_WRITE)
        cli.send_signal(signal.SIGHUP)
        self.assertEqual(cli.wait(), -signal.SIGHUP)
        self.assertIsNone(job.lock(wait=0))
        self.assertNotIn("DONE", self.log.read_text())
        self.wait(lambda: job.lock(wait=0))
        self.assertEqual(job.outcome(self.log), "done")

    def test_second_job_is_refused(self):
        self.start_cli(SLOW_WRITE)
        self.assertIsNone(job.lock(wait=0))

    def test_a_short_check_does_not_block_a_command(self):
        """status tests the lock for a moment, and a command that starts then must wait for it."""
        check = self.lock()
        threading.Timer(0.2, check.close).start()
        self.assertIsNotNone(self.lock())

    def test_ctrl_c_is_passed_on(self):
        cli = self.start_cli("import time\nprint('ready')\ntry: time.sleep(20)\nexcept KeyboardInterrupt: raise SystemExit(3)")
        cli.send_signal(signal.SIGINT)
        self.assertEqual(cli.wait(timeout=10), 3)

    def test_usb_scripts_get_the_tool(self):
        (job.TOOLS / "adfu_x.py").write_text("import os; print(os.environ['ACTIONS_DUMP_DIR'])")
        out = io.StringIO()
        with mock.patch.object(job.device, "dump_dir", lambda: Path("/tool")), contextlib.redirect_stdout(out):
            job.run("adfu_x.py", [], self.log, self.lock())
        self.assertEqual(out.getvalue(), "/tool\n\n")

    def test_log_names_do_not_collide(self):
        self.log.touch()
        self.assertNotEqual(job.log_path("test"), self.log)


class TestOutcome(DataFolder):
    WRITING = "image sha256 1\n\nWriting. No progress is shown.\n"

    def check(self, text, expected):
        log = store.data_dir() / "log"
        log.write_text(text)
        self.assertEqual(job.outcome(log), expected)

    def test_outcome(self):
        self.check(self.WRITING + "\nDONE. Now: power switch OFF", "done")
        self.check(self.WRITING, "unfinished")
        self.check(self.WRITING + "STOP: x\n" + adfu_flash.KEEP_ON, "unfinished")
        self.check("STOP: x\n" + adfu_flash.NOT_WRITTEN, "not written")

    def test_lost_log_counts_as_unfinished(self):
        """After a crash of the computer, the end of the log can be missing although the write had started."""
        self.check("", "unfinished")
        self.check("image sha256 1\n", "unfinished")
        self.assertEqual(job.outcome(store.data_dir() / "none"), "unfinished")

    def test_texts_still_match_the_flash_tool(self):
        source = Path(adfu_flash.__file__).read_text()
        self.assertIn('print("%s\\n%s" % (e or "STOP: interrupted", advice)'.replace("print(", "raise SystemExit("), source)
        self.assertIn('print("\\nDONE. ', source)


if __name__ == "__main__":
    unittest.main()
