import contextlib
import datetime
import io
import os
import sqlite3
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import adfu_dryrun
import adfu_prep
import nand_gate
import repack

# The fitted NAND of the fixture: the 8-byte ID field the HW scan reports
# (ADFU_HWScanInfo_t.flash_id is DWORD[2] at hw[16:24]).
_NAND_ID8 = b"\x89\x84\x64\x3c\xa5\x0c\x00\x00"


def _hexdump(data):
    """Render `data` the way actions_dump's print_mem does (actions_dump.c:34)."""
    lines = []
    for i in range(0, len(data), 16):
        chunk = data[i : i + 16]
        hexpart = "".join("%02x " % b for b in chunk) + "   " * (16 - len(chunk))
        asciipart = "".join(chr(b) if 0x20 < b < 0x7F else "." for b in chunk)
        lines.append("%s |%s|" % (hexpart, asciipart))
    return "\n".join(lines) + "\n"


def _hw_scan_out(magic=b"HW", param=adfu_prep.NAF_PARAM_ADDR, id8=_NAND_ID8):
    hw = bytearray(0x20)
    hw[0:2] = magic
    hw[16:24] = id8
    struct.pack_into("<I", hw, 0x18, param)
    return _hexdump(bytes(hw))


def _flash_id_bin():
    """512-byte header + one ungated record whose 8-byte ID matches the scan."""
    rec = bytearray(128)
    rec[0:8] = _NAND_ID8
    return b"\x00" * 512 + bytes(rec)


def _dryrun_db():
    """Synthetic session DB: no FWIM files (the expected LFI is header-only),
    BREC/FWSC rows for the ungated default flash type 0xF644."""
    con = sqlite3.connect(":memory:")
    con.execute("create table FileTable(Keyword, FileName, File)")
    con.execute("create table BREC(FileName, NumberD)")
    con.execute("create table FWSC(FileName, NumberD)")
    con.executemany(
        "insert into FileTable values (?,?,?)",
        [
            ("BREC", "brec.bin", b"\x51" * 0x1200),
            ("PLOG", "plog.bin", b"\x50" * 300),
            ("WELD", "weld.bin", b"\x57" * 700),
        ],
    )
    con.execute("insert into BREC values (?,?)", ("brec.bin", 0xF644))
    con.execute("insert into FWSC values (?,?)", ("fwscf644.bin", 0xF644))
    for table, val in (
        ("PLOG", "plog.bin"),
        ("WELD", "weld.bin"),
        ("SDK_VER", "1.10"),
        ("VER", "1.56"),
    ):
        con.execute("create table %s(val)" % table)
        con.execute("insert into %s values (?)" % table, (val,))
    return repack.FirmwareDB(con.serialize())


def _files():
    return {
        "ADFUS.BIN": b"\x00\x41\x44\x46\x55\x53" + b"\x00" * 10,
        "nandhwsc.bin": b"\x30\xb5" + b"\x00" * 10,
        "flash_id.bin": _flash_id_bin(),
        "fwscf644.bin": bytes(range(256)),
    }


class FakeRunner:
    """Canned replies keyed by the subcommand in args; a list value is consumed
    in order (write_mem is issued twice). Each reply is (output, bytes): the
    bytes are written to the output path in args, like actions_dump does."""

    def __init__(self, replies):
        self._replies = {
            k: ([v] if not isinstance(v, list) else list(v)) for k, v in replies.items()
        }
        self.calls = []

    def __call__(self, args, what):
        self.calls.append((list(args), what))
        queue = self._replies.get(args[0])
        if not queue:
            raise AssertionError("dryrun issued an unexpected command: %s" % what)
        out, data = queue.pop(0)
        if data is not None:
            Path(args[-1]).write_bytes(data)
        return out


class FakeGate:
    """Patched-in nand_gate stand-in: records the calls, optionally fails."""

    GateFailedError = nand_gate.GateFailedError

    def __init__(self, fail=False):
        self.fail = fail
        self.patched = []
        self.scanned = []

    def patch_driver(self, src, dst):
        self.patched.append((src, dst))
        Path(dst).write_bytes(Path(src).read_bytes())

    def scan_nand_gate(
        self, driver_path, load_addr=nand_gate.LOAD_ADDR_DEFAULT, quiet=False
    ):
        self.scanned.append((driver_path, load_addr, quiet))
        if self.fail:
            raise nand_gate.GateFailedError("fake gate failure")
        return {"pass": True}


class _FrozenClock:
    @staticmethod
    def now():
        return datetime.datetime(2026, 12, 22, 14, 30, 0)


@contextlib.contextmanager
def _quiet():
    with contextlib.redirect_stdout(io.StringIO()):
        yield


class TestDryrun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.workdir = Path(self.tmp.name) / "work"
        self.db = _dryrun_db()
        self.files = _files()
        known = mock.patch.multiple(
            adfu_dryrun,
            ADFUS_SHA256=repack.sha256(self.files["ADFUS.BIN"]),
            FWSC_SHA256={"fwscf644.bin": repack.sha256(self.files["fwscf644.bin"])},
        )
        known.start()
        self.addCleanup(known.stop)
        self.exp = repack.build_lfi(self.db)

    def _runner(self, full=None):
        full = self.exp if full is None else full
        return FakeRunner(
            {
                "simple_switch": ("switch ok\n", None),
                "write_mem": [
                    (_hw_scan_out(), None),
                    (_hexdump(b"\x01\x00\x00\x00"), None),
                ],
                "read_lfi": ("ok\n", full[:0x2000]),
                "blk_size": ("ok\n", full),
            }
        )

    def test_happy_path(self):
        runner = self._runner()
        with mock.patch.object(adfu_dryrun, "nand_gate", FakeGate()), _quiet():
            res = adfu_dryrun.dryrun(runner, self.db, self.files, self.workdir, "2157")
        backup = res["backup"]
        self.assertTrue(backup.exists())
        self.assertEqual(backup.parent.parent, self.workdir)  # workdir-rooted
        self.assertRegex(
            backup.parent.name, r"^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}$"
        )  # ISO 8601
        self.assertEqual(res["sectors_differ"], 0)
        self.assertEqual(res["lfi_sha256"], repack.sha256(self.exp))
        # the runner saw the commands in order
        self.assertEqual(
            [a[0] for a, _ in runner.calls],
            ["simple_switch", "write_mem", "write_mem", "read_lfi", "blk_size"],
        )
        self.assertEqual(
            [w for _, w in runner.calls],
            [
                "1/5 loader (adfus)",
                "2/5 hardware scan (nandhwsc)",
                "3/5 read-only flash driver + chip record",
                "4/5 read firmware header",
                "5/5 read the whole firmware image",
            ],
        )
        # loader, driver and chip-record addresses, fixed by the vendor's tool
        self.assertEqual(runner.calls[0][0][1], "0x118000")
        self.assertEqual((runner.calls[2][0][1], runner.calls[2][0][6]), ("0x11e000", "0x125400"))
        # driver header: 10 sectors of BREC + 2 of WELD, 16 sectors of LFI
        built = (backup.parent / "fwsc-built.bin").read_bytes()
        self.assertEqual(struct.unpack_from("<HI", built, 6), (12, 16))
        # HW scan used nandhwsc.bin; the load used fwsc-ro.bin + the scanned param
        self.assertTrue(runner.calls[1][0][4].endswith("nandhwsc.bin"))
        load_args = runner.calls[2][0]
        self.assertTrue(load_args[4].endswith("fwsc-ro.bin"))
        self.assertEqual(load_args[6], hex(adfu_prep.NAF_PARAM_ADDR))
        self.assertTrue(load_args[9].endswith("nandinfo.bin"))
        # session files landed in the timestamped directory
        session = backup.parent
        for name in (
            "ADFUS.BIN",
            "nandhwsc.bin",
            "flash_id.bin",
            "fwscf644.bin",
            "nandinfo.bin",
            "fwsc-ro.bin",
            "fwsc_status.bin",
            "lfi_head.bin",
            "lfi_full.bin",
        ):
            self.assertTrue((session / name).exists(), name)
        self.assertEqual(len((session / "nandinfo.bin").read_bytes()), 128)

    def test_relative_workdir_session_paths_are_absolute(self):
        # regression: actions_dump runs with cwd=ACTIONS_DUMP_DIR, so the session
        # paths handed to it must be absolute even when the workdir arg is relative
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.tmp.name)
        runner = self._runner()
        with mock.patch.object(adfu_dryrun, "nand_gate", FakeGate()), _quiet():
            res = adfu_dryrun.dryrun(runner, self.db, self.files, Path("work"), "2157")
        for args, _ in runner.calls:
            for arg in args:
                if arg.endswith((".bin", ".BIN")):
                    self.assertTrue(Path(arg).is_absolute(), arg)
        self.assertTrue(res["backup"].is_absolute())

    def test_hw_scan_without_magic_stops_before_load(self):
        runner = self._runner()
        runner._replies["write_mem"] = [(_hw_scan_out(magic=b"XX"), None)]
        with mock.patch.object(adfu_dryrun, "nand_gate", FakeGate()), _quiet():
            with self.assertRaises(SystemExit):
                adfu_dryrun.dryrun(runner, self.db, self.files, self.workdir, "2157")
        self.assertEqual(len(runner.calls), 2)
        self.assertFalse(any("fwsc-ro" in " ".join(a) for a, _ in runner.calls))

    def test_hw_scan_wrong_param_stops_before_load(self):
        runner = self._runner()
        runner._replies["write_mem"] = [(_hw_scan_out(param=0x999999), None)]
        with mock.patch.object(adfu_dryrun, "nand_gate", FakeGate()), _quiet():
            with self.assertRaises(SystemExit):
                adfu_dryrun.dryrun(runner, self.db, self.files, self.workdir, "2157")
        self.assertEqual(len(runner.calls), 2)
        self.assertFalse(any("fwsc-ro" in " ".join(a) for a, _ in runner.calls))

    def test_gate_failure_stops_before_load(self):
        runner = self._runner()
        gate = FakeGate(fail=True)
        with mock.patch.object(adfu_dryrun, "nand_gate", gate), _quiet():
            with self.assertRaises(SystemExit):
                adfu_dryrun.dryrun(runner, self.db, self.files, self.workdir, "2157")
        self.assertEqual(len(gate.scanned), 1)
        self.assertEqual(len(runner.calls), 2)  # loader + HW scan only
        self.assertFalse(any("fwsc-ro" in " ".join(a) for a, _ in runner.calls))

    def test_missing_brec_row_stops_before_load(self):
        # a gated chip record resolves to a flash type with no BREC row here
        runner = self._runner()
        files = dict(self.files)
        rec = bytearray(128)
        rec[0:8] = _NAND_ID8
        rec[22] = 8  # gated: manuf 0x89 -> 0xF651, absent from the fixture BREC
        files["flash_id.bin"] = b"\x00" * 512 + bytes(rec)
        with mock.patch.object(adfu_dryrun, "nand_gate", FakeGate()), _quiet():
            with self.assertRaises(SystemExit):
                adfu_dryrun.dryrun(runner, self.db, files, self.workdir, "2157")
        self.assertEqual(len(runner.calls), 2)  # loader + HW scan only
        self.assertFalse(any("fwsc-ro" in " ".join(a) for a, _ in runner.calls))

    def test_missing_driver_row_stops_before_load(self):
        self.db.db.execute("delete from FWSC")
        runner = self._runner()
        with mock.patch.object(adfu_dryrun, "nand_gate", FakeGate()), _quiet():
            with self.assertRaisesRegex(SystemExit, "no FWSC driver"):
                adfu_dryrun.dryrun(runner, self.db, self.files, self.workdir, "2157")
        self.assertEqual(len(runner.calls), 2)

    def test_unknown_driver_stops_before_load(self):
        changed = dict(self.files)
        changed["fwscf644.bin"] = self.files["fwscf644.bin"][:-1] + b"\0"
        # the bytes of one known driver under another's name are refused too
        digest = repack.sha256(self.files["fwscf644.bin"])
        for name, files, known in (
            ("changed", changed, {"fwscf644.bin": digest}),
            ("other name", self.files, {"fwscf645.bin": digest}),
        ):
            runner, gate = self._runner(), FakeGate()
            with (
                self.subTest(name),
                mock.patch.object(adfu_dryrun, "nand_gate", gate),
                mock.patch.object(adfu_dryrun, "FWSC_SHA256", known),
                _quiet(),
                self.assertRaisesRegex(SystemExit, "fwscf644.bin is not a known stock driver"),
            ):
                adfu_dryrun.dryrun(runner, self.db, files, self.workdir / name, "2157")
            self.assertEqual((len(runner.calls), gate.patched), (2, []))

    def test_unproven_loader_stops_before_load(self):
        runner = self._runner()
        bad = dict(self.files)
        bad["ADFUS.BIN"] = b"not the proven loader"
        with mock.patch.object(adfu_dryrun, "nand_gate", FakeGate()), _quiet():
            with self.assertRaises(SystemExit):
                adfu_dryrun.dryrun(runner, self.db, bad, self.workdir, "2157")
        self.assertEqual(runner.calls, [])  # stopped before any device command
        self.assertFalse(self.workdir.exists())  # no session dir for a bad loader

    def test_failed_output_stops(self):
        runner = self._runner()
        runner._replies["write_mem"][1] = ("dump failed\n", None)
        with mock.patch.object(adfu_dryrun, "nand_gate", FakeGate()), _quiet():
            with self.assertRaises(SystemExit):
                adfu_dryrun.dryrun(runner, self.db, self.files, self.workdir, "2157")
        self.assertEqual(len(runner.calls), 3)  # stopped at the load step

    def test_head_diff_is_reported_not_fatal(self):
        # per-unit fields (serial 0x4F, UID 0x50..0x80) differ from the rebuild
        full = bytearray(self.exp)
        full[0x4F:0x80] = b"\xaa" * (0x80 - 0x4F)
        runner = self._runner(full=bytes(full))
        with mock.patch.object(adfu_dryrun, "nand_gate", FakeGate()), _quiet():
            res = adfu_dryrun.dryrun(runner, self.db, self.files, self.workdir, "2157")
        self.assertTrue(res["backup"].exists())  # backup still written
        self.assertEqual(res["sectors_differ"], 1)  # diff reported, no stop

    def test_lfi_device_extent_matches_device_directory(self):
        # the real M3PL laid CONFIG BIN at the image tail, 10 sectors past the
        # rebuild; the directory (not the rebuild length) sizes the backup read
        header = bytearray(0x2000)
        header[0x200:0x20B] = b"CONFIG  BIN"
        struct.pack_into("<II", header, 0x210, 96208, 2560)
        self.assertEqual(repack.lfi_device_extent(bytes(header)), 96213 * 512)

    def test_read_length_grows_with_device_directory(self):
        # regression: sizing the backup read off the rebuild truncated the device
        # image when its directory referenced sectors past the rebuild's end
        dev_head = bytearray(0x2000)
        dev_head[0x200:0x20B] = b"CONFIG  BIN"
        struct.pack_into("<II", dev_head, 0x210, 5000, 512)
        runner = FakeRunner(
            {
                "simple_switch": ("switch ok\n", None),
                "write_mem": [
                    (_hw_scan_out(), None),
                    (_hexdump(b"\x01\x00\x00\x00"), None),
                ],
                "read_lfi": ("ok\n", bytes(dev_head)),
                "blk_size": ("ok\n", self.exp.ljust(5001 * 512, b"\0")),
            }
        )
        with mock.patch.object(adfu_dryrun, "nand_gate", FakeGate()), _quiet():
            adfu_dryrun.dryrun(runner, self.db, self.files, self.workdir, "2157")
        read_len = int(runner.calls[4][0][4], 16)
        self.assertGreater(read_len, len(self.exp))
        self.assertEqual(read_len, 5001 * 512)

    def test_incomplete_backup_stops(self):
        for full in (b"", self.exp[:-512]):
            runner = self._runner()
            runner._replies["blk_size"] = [("ok\n", full)]
            with (
                self.subTest(len(full)),
                mock.patch.object(adfu_dryrun, "nand_gate", FakeGate()),
                _quiet(),
                self.assertRaisesRegex(SystemExit, "incomplete backup: %d of 8192 bytes" % len(full)),
            ):
                adfu_dryrun.dryrun(runner, self.db, self.files, self.workdir / str(len(full)), "2157")

    def test_run_stops_when_actions_dump_reports_a_failure(self):
        tool = Path(self.tmp.name) / "actions_dump"
        with mock.patch.dict(os.environ, {"ACTIONS_DUMP_DIR": self.tmp.name}), _quiet():
            with self.assertRaisesRegex(SystemExit, "set ACTIONS_DUMP_DIR"):
                adfu_dryrun.run(["read_lfi"], "read", "2157")
            for script, ok in (
                ('echo "$@"', True), ("exit 1", False), ("echo dump failed", False), ("echo unexpected response >&2", False),
            ):  # fmt: skip
                with self.subTest(script):
                    tool.write_text("#!/bin/sh\n%s\n" % script)
                    tool.chmod(0o755)
                    if ok:
                        self.assertEqual(adfu_dryrun.run(["read_lfi", "0"], "read", "2157"),
                                         "--wait 20 chip 2157 timeout 60000 read_lfi 0\n")
                    else:
                        with self.assertRaisesRegex(SystemExit, "read did not complete"):
                            adfu_dryrun.run(["read_lfi"], "read", "2157")

    def test_backup_collision_same_instant_errors(self):
        with (
            mock.patch.object(adfu_dryrun, "datetime", _FrozenClock),
            mock.patch.object(adfu_dryrun, "nand_gate", FakeGate()),
            _quiet(),
        ):
            runner1 = self._runner()
            adfu_dryrun.dryrun(runner1, self.db, self.files, self.workdir, "2157")
            runner2 = self._runner()
            with self.assertRaises(FileExistsError):
                adfu_dryrun.dryrun(runner2, self.db, self.files, self.workdir, "2157")
        self.assertEqual(runner2.calls, [])  # collision caught before any command
        self.assertEqual(len(list((self.workdir).iterdir())), 1)  # one session dir


if __name__ == "__main__":
    unittest.main()
