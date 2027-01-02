import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mandal_store import ROOT, DataFolder

import adfu_flash
import repack
from mandal import cli, store

VERSION = "0.7.0"
DONE = "\nWriting. x\n\nDONE. Now: power switch OFF"
UNFINISHED = "\nWriting. x\nSTOP: x\n" + adfu_flash.KEEP_ON
NOT_WRITTEN = "STOP: x\n" + adfu_flash.NOT_WRITTEN


class TestCommands(DataFolder):
    def setUp(self):
        super().setUp()
        self.mode, self.answer, self.log_text, self.code = "normal", "yes", DONE, 0
        self.jobs, self.switches = [], 0
        self.fw = self.tmp / "stock.fw"
        self.fw.touch()
        for target, name, new in (
            (cli, "STOCK", self.fw),
            (cli, "version", lambda: VERSION),
            (cli.device, "mode", lambda: self.mode),
            (cli.device, "enter_recovery", self.enter_recovery),
            (cli.job, "run", self.run_job),
            (cli.store, "add_backup", self.add_backup),
            (cli, "input", lambda prompt="": self.answer),
        ):
            patch = mock.patch.object(target, name, new, create=name == "input")
            patch.start()
            self.addCleanup(patch.stop)

    def enter_recovery(self):
        if self.mode != "normal":
            raise SystemExit("error: needs normal mode")
        self.switches += 1
        self.mode = "recovery"

    def run_job(self, script, args, log, lock):
        self.assertIsNone(cli.job.lock(wait=0))  # held from before the record was read
        self.jobs.append((script, args))
        self.pending = store.load().get("pending")
        if script == "player_patch.py":
            Path(args[1]).mkdir(parents=True)
            (Path(args[1]) / "FWIMAGE.FW").write_bytes(b"patched " + args[-1].encode())
        log.write_text(self.log_text)
        return self.code

    def add_backup(self, lfi, fw):
        self.added = (Path(lfi), fw)
        store.save({**store.load(), "backup": {"path": str(lfi), "sha256": "1" * 64}})
        return store.load()["backup"]

    def mandal(self, *argv):
        """(exit code, output) of a command; a refusal counts as code 1."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                code = cli.main(list(argv))
            except SystemExit as e:
                code = 1
                print(e)
        return code, out.getvalue()

    def ready(self):
        """A backup and a build, as the record has them."""
        backup = self.tmp / "backup.bin"
        backup.write_bytes(b"stock")
        store.save({"backup": {"path": str(backup), "sha256": repack.sha256(b"stock")}})
        self.assertEqual(self.mandal("build")[0], 0)
        self.jobs.clear()
        return str(backup), store.load()["built"]["path"]

    def flash_args(self, image, backup, *more):
        return ("adfu_flash.py", [str(self.fw), image, backup, str(store.data_dir() / "sessions"), "--write", *more])

    def test_backup_records_the_file_from_the_log(self):
        self.log_text = "x\nfull logical backup: /a b/lfi_full.bin  sha256 %s\nNow: power switch OFF" % ("1" * 64)
        self.assertEqual(self.mandal("backup")[0], 0)
        self.assertEqual(self.jobs, [("adfu_dryrun.py", [str(self.fw), str(store.data_dir() / "sessions")])])
        self.assertEqual(self.added, (Path("/a b/lfi_full.bin"), self.fw))
        self.assertEqual(self.switches, 1)

    def test_failed_backup_changes_nothing(self):
        for self.code, self.log_text in ((1, "STOP: x"), (0, "no result")):
            self.mode = "normal"
            self.assertEqual(self.mandal("backup")[0], 1)
            self.assertEqual(store.load(), {})

    def test_existing_backup(self):
        self.assertEqual(self.mandal("backup", "--use", "/a/old.bin")[0], 0)
        self.assertEqual((self.added[0], self.jobs, self.switches), (Path("/a/old.bin"), [], 0))

    def test_build(self):
        code, out = self.mandal("build")
        self.assertEqual(code, 1)
        self.assertIn("mandal backup", out)
        backup, image = self.ready()
        built = store.load()["built"]
        self.assertEqual(built, {"path": image, "sha256": repack.sha256(Path(image).read_bytes()), "version": VERSION})
        self.mandal("build", "--version", "1.2")
        script, args = self.jobs[0]
        self.assertEqual((script, args[0], args[2:]), ("player_patch.py", str(self.fw), ["--from-device", backup, "--version", "1.2"]))

    def test_missing_firmware(self):
        self.ready()
        self.fw.unlink()
        for command in ("backup", "build", "flash", "undo"):
            code, out = self.mandal(command)
            self.assertEqual(code, 1)
            self.assertIn("mandal fetch", out)
        self.assertEqual((self.jobs, self.switches), ([], 0))

    def test_flash_arguments(self):
        backup, image = self.ready()
        code, out = self.mandal("flash")
        self.assertEqual(code, 0)
        self.assertEqual(self.jobs, [self.flash_args(image, backup)])
        self.assertEqual(self.pending["image"], image)  # known before the script starts
        state = store.load()
        self.assertNotIn("pending", state)
        self.assertEqual((state["installed"]["version"], state["installed"]["sha256"]), (VERSION, state["built"]["sha256"]))

    def test_flash_needs_a_build(self):
        self.assertIn("mandal build", self.mandal("flash")[1])
        self.assertIn("mandal backup", self.mandal("undo")[1])

    def test_flash_asks_first(self):
        self.ready()
        for self.answer in ("", "no", "y"):
            code, out = self.mandal("flash")
            self.assertEqual(code, 1)
            for text in ("settings", "pairings", "music stays", "Charge the player fully", "DONE"):
                self.assertIn(text, out)
        self.assertEqual((self.jobs, self.switches), ([], 0))
        self.assertNotIn("pending", store.load())
        self.assertEqual(self.mandal("flash", "--yes")[0], 0)

    def test_flash_right_after_a_backup_is_refused(self):
        self.ready()
        self.mode = "recovery"
        self.assertEqual(self.mandal("flash")[0], 1)
        self.assertEqual(self.jobs, [])
        self.assertNotIn("pending", store.load())

    def test_undo_writes_the_backup(self):
        backup, _ = self.ready()
        self.assertEqual(self.mandal("undo")[0], 0)
        self.assertEqual(self.jobs, [self.flash_args(backup, backup)])
        self.assertEqual(store.load()["installed"]["version"], "stock")

    def test_changed_image_is_refused(self):
        backup, image = self.ready()
        Path(image).write_bytes(b"other")
        self.assertIn("mandal build", self.mandal("flash")[1])
        Path(backup).write_bytes(b"other")
        self.assertIn("changed", self.mandal("undo")[1])
        self.assertEqual((self.jobs, self.switches), ([], 0))

    def test_interrupted_flash(self):
        backup, image = self.ready()
        self.log_text, self.code = UNFINISHED, 1
        code, out = self.mandal("flash")
        self.assertEqual(code, 1)
        self.assertIn("mandal flash --retry session", out)
        self.jobs.clear()
        self.assertIn("mandal flash --retry session", self.mandal("flash")[1])
        self.assertIn("mandal flash --retry session", self.mandal("undo", "--retry", "session")[1])
        self.assertIn("mandal flash --retry session", self.mandal("status")[1])
        self.assertEqual(self.jobs, [])
        self.code = 0
        self.mandal("build", "--version", "9")
        self.assertNotEqual(store.load()["built"]["path"], image)
        self.jobs.clear()
        self.log_text, self.code = DONE, 0
        self.assertEqual(self.mandal("flash", "--retry", "session")[0], 0)
        self.assertEqual(self.jobs, [self.flash_args(image, backup, "--retry", "session")])
        self.assertEqual(store.load()["installed"]["version"], VERSION)
        self.assertNotIn("pending", store.load())

    def test_retry_keeps_the_backup_of_the_first_try(self):
        backup, image = self.ready()
        self.log_text = UNFINISHED
        self.mandal("flash")
        self.mandal("backup", "--use", "/a/other.bin")
        self.jobs.clear()
        self.mandal("flash", "--retry", "session")
        self.assertEqual(self.jobs, [self.flash_args(image, backup, "--retry", "session")])

    def test_no_backup_during_an_interrupted_write(self):
        self.ready()
        self.log_text = UNFINISHED
        self.mandal("flash")
        self.jobs.clear()
        code, out = self.mandal("backup")
        self.assertEqual((code, self.jobs), (1, []))
        self.assertIn("Leave the player plugged in and switched on", out)
        self.assertNotIn("switch it off", out)

    def test_retry_asks_for_the_same_player(self):
        """Players cannot be told apart over USB, and a retry does not compare the player with the backup."""
        self.ready()
        self.log_text = UNFINISHED
        self.assertIn("same player", self.mandal("flash")[1])
        self.jobs.clear()
        self.answer = "no"
        code, out = self.mandal("flash", "--retry", "session")
        self.assertEqual((code, self.jobs), (1, []))
        self.assertIn("same player", out)
        self.assertIn("Leave the player plugged in and switched on", out)
        self.assertIn("pending", store.load())
        self.mandal("flash", "--retry", "session", "--yes")
        self.assertEqual(len(self.jobs), 1)

    def test_missing_image_of_an_interrupted_write(self):
        _, image = self.ready()
        self.log_text = UNFINISHED
        self.mandal("flash")
        Path(image).unlink()
        out = self.mandal("flash", "--retry", "session")[1]
        self.assertIn(image, out)
        self.assertIn("Leave the player plugged in and switched on", out)
        self.assertNotIn("mandal build", out)

    def test_failed_retry_stays_pending(self):
        self.ready()
        self.log_text = UNFINISHED
        self.mandal("flash")
        self.log_text = "STOP: x"  # stopped before it wrote, but the first try did write
        self.mandal("flash", "--retry", "session")
        self.assertIn("pending", store.load())

    def test_retry_modes(self):
        self.ready()
        self.assertIn("nothing to retry", self.mandal("flash", "--retry", "session")[1])
        self.log_text = UNFINISHED
        self.mandal("flash")
        self.jobs.clear()
        self.mode = None
        self.assertEqual(self.mandal("flash", "--retry", "session")[0], 1)
        self.mode = "normal"
        self.assertIn("--retry restart", self.mandal("flash", "--retry", "session")[1])
        self.assertEqual(self.jobs, [])
        switches = self.switches
        self.mandal("flash", "--retry", "restart")
        self.assertEqual((self.switches, len(self.jobs)), (switches + 1, 1))
        self.mandal("flash", "--retry", "restart")
        self.assertEqual((self.switches, len(self.jobs)), (switches + 1, 2))

    def test_not_written_clears_pending(self):
        self.ready()
        self.log_text, self.code = NOT_WRITTEN, 1
        self.assertEqual(self.mandal("flash")[0], 1)
        self.assertNotIn("pending", store.load())
        self.assertNotIn("installed", store.load())

    def test_finished_after_the_terminal_closed(self):
        _, image = self.ready()
        log = store.data_dir() / "closed.log"
        pending = {"action": "flash", "image": image, "sha256": "2" * 64, "backup": "/b", "version": "0.0.9", "log": str(log)}
        store.save({**store.load(), "pending": pending})
        log.write_text("Writing. x\n")
        running = cli.job.lock()
        self.assertIn("still running", self.mandal("status")[1])
        with mock.patch.object(cli.job, "WAIT", 0):
            self.assertIn("still running", self.mandal("build")[1])
        running.close()
        self.assertIn("pending", store.load())
        log.write_text(DONE)
        code, out = self.mandal("status", "--json")
        self.assertEqual(json.loads(out)["installed"]["version"], "0.0.9")
        self.assertIn("pending", store.load())  # status only looks
        self.mandal("build")
        self.assertNotIn("pending", store.load())
        self.assertEqual(store.load()["installed"]["version"], "0.0.9")

    def test_status(self):
        self.mode = None
        out = self.mandal("status")[1]
        self.assertIn("not connected", out)
        self.ready()
        self.mode = "normal"
        self.mandal("flash")
        out = self.mandal("status")[1]
        self.assertIn("MDL-" + VERSION, out)
        self.assertIn("This copy  0.7.0\n", out)
        self.assertIn("last installed with this tool, on any player", out)

    def test_other_systems(self):
        with mock.patch.object(cli.sys, "platform", "darwin"):
            self.assertIn("only Linux is supported so far", self.mandal("status")[1])

    def test_every_command_is_documented(self):
        text = (ROOT / "README.md").read_text()
        for name in cli.COMMANDS:
            self.assertIn("mandal " + name, text)


if __name__ == "__main__":
    unittest.main()
