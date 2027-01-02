import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mandal import device


class TestDevice(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sysfs, self.mounts = Path(tmp.name) / "usb", Path(tmp.name) / "mounts"
        self.sysfs.mkdir()
        self.mounts.write_text("")

    def plug(self, product, vendor="10d6", port="1-2"):
        """A USB device as sysfs shows it: a link to its directory."""
        real = self.sysfs.parent / "devices" / port
        (real / (port + ":1.0") / "host6/target6:0:0/6:0:0:0/block/sdb/sdb1").mkdir(parents=True)
        (real / "idVendor").write_text(vendor + "\n")
        (real / "idProduct").write_text(product + "\n")
        (self.sysfs / port).symlink_to(real)

    def test_mode(self):
        self.assertIsNone(device.mode(self.sysfs))
        self.plug("1101", vendor="1d6b", port="1-1")
        self.assertIsNone(device.mode(self.sysfs))
        self.plug("1101")
        self.assertEqual(device.mode(self.sysfs), "normal")
        self.plug("10d6", port="1-3")
        with self.assertRaisesRegex(SystemExit, "one player"):
            device.mode(self.sysfs)

    def test_recovery_mode(self):
        self.plug("10d6")
        self.assertEqual(device.mode(self.sysfs), "recovery")

    def test_mounted_finds_only_the_players_storage(self):
        self.plug("1101")
        self.mounts.write_text("/dev/sda1 / ext4 rw 0 0\n/dev/sdb1 /run/media/a\\040b vfat rw 0 0\n")
        self.assertEqual(device.mounted(self.sysfs, self.mounts), ["/dev/sdb1"])
        self.mounts.write_text("/dev/sdb /mnt vfat rw 0 0\n")
        self.assertEqual(device.mounted(self.sysfs, self.mounts), ["/dev/sdb"])

    def enter(self, modes, mounted=(), codes=(0, 0)):
        """Run enter_recovery with this sequence of modes; returns the commands it ran."""
        modes = list(modes)
        calls = []

        def run(args, **kwargs):
            calls.append((args, kwargs.get("cwd")))
            return subprocess.CompletedProcess(args, codes[args[0] != "udisksctl"], "", "tool output")

        with mock.patch.object(device, "mode", lambda: modes.pop(0) if len(modes) > 1 else modes[0]), \
                mock.patch.object(device, "mounted", lambda: list(mounted)), \
                mock.patch.object(device, "dump_dir", lambda: Path("/tool")), \
                mock.patch.object(device.time, "sleep"), mock.patch.object(device.subprocess, "run", run):
            try:
                device.enter_recovery(timeout=0.05)
            except SystemExit as e:
                return calls, str(e)
        return calls, None

    SWITCH = (["./actions_dump", "--id", "10d6:1101", "adfu_reboot"], Path("/tool"))

    def test_enter_recovery_unmounts_then_switches(self):
        calls, error = self.enter(["normal", None, "recovery"], ["/dev/sdb1"])
        self.assertIsNone(error)
        self.assertEqual(calls, [(["udisksctl", "unmount", "-b", "/dev/sdb1"], None), self.SWITCH])

    def test_failed_unmount_does_not_switch(self):
        calls, error = self.enter(["normal"], ["/dev/sdb1"], codes=(1, 0))
        self.assertIn("close every program that uses the player", error)
        self.assertEqual(len(calls), 1)

    def test_enter_recovery_needs_normal_mode(self):
        for mode, text in ((None, "connect the player"), ("recovery", "If a write to the player was interrupted, leave it plugged in")):
            calls, error = self.enter([mode])
            self.assertIn(text, error)
            self.assertEqual(calls, [])

    def test_failed_switch(self):
        calls, error = self.enter(["normal"], codes=(0, 1))
        self.assertIn("tool output", error)
        self.assertIn("bash tools/setup.sh", error)

    def test_player_that_restarts_before_it_answers(self):
        """actions_dump then reports LIBUSB_ERROR_IO, but the switch worked."""
        calls, error = self.enter(["normal", "normal", None, "recovery"], codes=(0, 1))
        self.assertIsNone(error)
        self.assertEqual(calls, [self.SWITCH])

    def test_switch_timeout(self):
        self.assertIn("did not switch", self.enter(["normal"])[1])

    def test_dump_dir(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict("os.environ", {"ACTIONS_DUMP_DIR": tmp}):
            with self.assertRaisesRegex(SystemExit, "bash tools/setup.sh"):
                device.dump_dir()
            (Path(tmp) / "actions_dump").touch()
            self.assertEqual(device.dump_dir(), Path(tmp))


if __name__ == "__main__":
    unittest.main()
