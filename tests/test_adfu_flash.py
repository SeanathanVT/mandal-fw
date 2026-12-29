import signal
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import adfu_dryrun
import adfu_flash
import repack
from test_adfu_dryrun import _dryrun_db, _files, _hexdump, _hw_scan_out, _quiet


def _config(version=b"AGP-M3-V1.0", other=b"\x01"):
    """A config.bin with only the version entry filled in."""
    config = bytearray(1536)
    struct.pack_into("<II", config, 16 + 0x94 * 8, 1300, 12)
    config[1300:1312] = version.ljust(12, b"\0")
    config[1312:1313] = other
    return bytes(config)


def _lfi(**changed):
    """A small image: a patched app, the version text, the touch firmware and the app that installs it."""
    files = {"MUSIC.AP": b"\x11" * 1024, "CTSXX.BIN": b"\x07" * 512, "CONFIG.AP": b"\x22" * 512,
             "CONFIG.BIN": _config()}
    files.update({k.replace("_", "."): v for k, v in changed.items()})
    return repack.build_lfi(_dryrun_db(), files=list(files.items()))


def _status(error=0, capacity=0x18000, page=32):
    st = bytearray(0x5C)
    st[6:12] = b"NAFWSC"
    struct.pack_into("<HHI", st, 0x18, error, 0x4000, capacity)
    struct.pack_into("<I", st, 0x58, page)
    return _hexdump(bytes(st))


class FakePlayer:
    """Runs actions_dump command lines against an in-memory flash and RAM."""

    def __init__(self, flash, status=None):
        self.flash = bytearray(flash)
        self.status = status or _status()
        self.ram = {}
        self.calls = []
        self.no_interrupt = []  # steps that Ctrl-C cannot stop
        self.finalized = []  # flash content at each finalize
        self.bad_writes = 0  # writes that store one wrong byte
        self.fail_on = None  # step text that makes actions_dump fail

    def _start(self, what):
        self.calls.append(what)
        if signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
            self.no_interrupt.append(what.split()[0])
        if self.fail_on and self.fail_on in what:
            adfu_dryrun._stop("%s did not complete." % what)

    def __call__(self, args, what):
        self._start(what)
        out, args = "", list(args)
        while args:
            cmd = args.pop(0)
            if cmd == "blk_size":
                assert args.pop(0) == "0x4000"
            elif cmd == "simple_switch":
                del args[:2]
            elif cmd == "write_mem":
                addr, _, _, fn = [args.pop(0) for _ in range(4)]
                self.ram[int(addr, 16)] = Path(fn).read_bytes()
            elif cmd == "read_mem":
                addr, size, fn = [args.pop(0) for _ in range(3)]
                Path(fn).write_bytes(self.ram[int(addr, 16)][: int(size, 16)])
            elif cmd == "exec_ret":
                addr, _ = args.pop(0), args.pop(0)
                out += _hw_scan_out() if addr == "0x11e000" else self.status
            elif cmd == "read_lfi":
                start, size, fn = [args.pop(0) for _ in range(3)]
                assert int(start, 16) == 0
                Path(fn).write_bytes(self.flash[: int(size, 16)])
            elif cmd == "write_flash":
                addr, _, _, fn = [args.pop(0) for _ in range(4)]
                self._write(int(addr, 16), Path(fn).read_bytes())
            else:
                raise AssertionError("unexpected command %s" % cmd)
        return out

    def _write(self, addr, data):
        if addr == 0xFF000000:
            assert self.ram[0x100400][509] == 0
            self.finalized.append(bytes(self.flash))
            return
        assert addr == 0xC0000000, "only the firmware image may be written"
        self.flash[:] = data
        if self.bad_writes:
            self.bad_writes -= 1
            self.flash[0x2000] ^= 1

    @property
    def wrote(self):
        return any("WRITE" in c for c in self.calls)


class TestFlash(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(signal.signal, signal.SIGINT, signal.getsignal(signal.SIGINT))
        self.files = _files()
        for p in (
            mock.patch.multiple(
                adfu_dryrun,
                ADFUS_SHA256=repack.sha256(self.files["ADFUS.BIN"]),
                FWSC_SHA256={"fwscf644.bin": repack.sha256(self.files["fwscf644.bin"])},
            ),
            mock.patch.object(adfu_flash, "WRITE_DRIVER", "fwscf644.bin"),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.backup = _lfi()
        self.patched = _lfi(MUSIC_AP=b"\x33" * 1024)

    def flash(self, player, image=None, retry=None):
        with _quiet():
            return adfu_flash.flash(
                player, _dryrun_db(), self.files, image or self.patched, self.backup,
                Path(tempfile.mkdtemp(dir=self.tmp.name)), retry,
            )

    def stops(self, player, message, **kw):
        with self.assertRaises(SystemExit) as c:
            self.flash(player, **kw)
        self.assertRegex(str(c.exception), message)
        return str(c.exception)

    def test_writes_verifies_then_finalizes(self):
        player = FakePlayer(self.backup)
        session = self.flash(player)
        self.assertEqual(player.finalized, [self.patched])
        self.assertEqual((session / "before.bin").read_bytes(), self.backup)
        self.assertEqual([c.split()[0] for c in player.calls],
                         ["1/7", "2/7", "3/7", "4/7", "4/7", "5/7", "6/7", "7/7"])
        self.assertEqual(player.no_interrupt, ["5/7", "6/7", "7/7"])
        # the driver header carries the size of this image
        built = (session / "fwsc-built.bin").read_bytes()
        self.assertEqual(struct.unpack_from("<I", built, 8)[0], len(self.patched) // 512)

    def test_same_firmware_and_revert_are_allowed(self):
        for current in (self.backup, self.patched):
            player = FakePlayer(current)
            self.flash(player, image=self.backup)
            self.assertEqual(player.finalized, [self.backup])

    def test_only_the_version_text_of_config_bin_may_change(self):
        image = _lfi(MUSIC_AP=b"\x33" * 1024, CONFIG_BIN=_config(b"MDL-0.5.0"))
        player = FakePlayer(self.backup)
        self.flash(player, image=image)
        self.assertEqual(player.finalized, [image])
        player = FakePlayer(self.backup)
        self.stops(player, "CONFIG.BIN", image=_lfi(CONFIG_BIN=_config(b"MDL-0.5.0", b"\x02")))
        self.assertEqual(player.calls, [])

    def test_refuses_other_changes_in_the_image(self):
        broken = bytearray(self.patched)
        broken[0x2000] ^= 1
        header = bytearray(self.patched)
        header[0x50] ^= 1
        struct.pack_into("<H", header, 0x1FE, repack.sum16(header[:0x1FE]))
        for image, message in (
            (_lfi(CTSXX_BIN=b"\x03" * 512), "CTSXX.BIN"),
            (_lfi(CONFIG_AP=b"\x23" * 512), "CONFIG.AP"),
            (_lfi(MUSIC_AP=b"\x11" * 1536), "size differs"),
            (bytes(broken), "bad checksum"),
            (bytes(header), "header or directory"),
        ):
            with self.subTest(message):
                player = FakePlayer(self.backup)
                self.stops(player, message, image=image)
                self.assertEqual(player.calls, [])

    def test_refuses_a_player_that_does_not_match_the_backup(self):
        player = FakePlayer(_lfi(CTSXX_BIN=b"\x03" * 512))
        self.stops(player, "(?s)CTSXX.BIN.*was not written")
        self.assertFalse(player.wrote)

    def test_refuses_a_bad_driver_status_or_another_driver(self):
        for status in (_status(error=3), _status(capacity=1), _status(page=64), _hexdump(b"\0" * 92)):
            player = FakePlayer(self.backup, status)
            self.stops(player, "driver")
            self.assertFalse(player.wrote)
        player = FakePlayer(self.backup)
        with mock.patch.object(adfu_flash, "WRITE_DRIVER", "fwscf651.bin"):
            self.stops(player, "only fwscf651.bin")
        self.assertFalse(player.wrote)

    def test_a_bad_write_is_repeated_before_finalize(self):
        player = FakePlayer(self.backup)
        player.bad_writes = 1
        self.flash(player)
        self.assertEqual(player.finalized, [self.patched])
        self.assertEqual(sum("WRITE" in c for c in player.calls), 2)

    def test_unverified_image_is_never_finalized(self):
        for setup in ({"bad_writes": 99}, {"fail_on": "WRITE"}, {"fail_on": "read back"}):
            with self.subTest(setup):
                player = FakePlayer(self.backup)
                vars(player).update(setup)
                message = self.stops(player, "Leave it plugged in")
                self.assertNotIn("Power-cycle", message)
                self.assertEqual(player.finalized, [])

    def test_failed_finalize_keeps_the_player_on(self):
        player = FakePlayer(self.backup)
        player.fail_on = "finalize"
        self.stops(player, "Leave it plugged in")

    def test_retry_repairs_a_damaged_player(self):
        damaged = self.patched[:0x2000] + b"\xff" * (len(self.patched) - 0x2000)
        for retry, first in (("session", "4/7"), ("restart", "1/7")):
            with self.subTest(retry):
                player = FakePlayer(damaged)
                self.flash(player, retry=retry)
                self.assertTrue(player.calls[0].startswith(first))
                self.assertEqual(player.finalized, [self.patched])
        self.stops(FakePlayer(damaged), "does not match the backup")

    def test_a_failed_retry_still_says_to_keep_the_player_on(self):
        player = FakePlayer(self.backup)
        self.stops(player, "(?s)CTSXX.BIN.*Leave it plugged in",
                   image=_lfi(CTSXX_BIN=b"\x03" * 512), retry="session")
        argv = ["adfu_flash.py", self.tmp.name + "/none", "i", "b", "w", "--write", "--retry", "session"]
        with mock.patch.object(sys, "argv", argv), self.assertRaisesRegex(SystemExit, "Leave it plugged in"):
            adfu_flash.main()

    def test_nothing_happens_without_write(self):
        argv = ["adfu_flash.py", "fw", "image", "backup", self.tmp.name]
        with mock.patch.object(sys, "argv", argv), self.assertRaisesRegex(SystemExit, "without --write"):
            adfu_flash.main()


if __name__ == "__main__":
    unittest.main()
