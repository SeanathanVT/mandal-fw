import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import repack


def _roundtrip_db():
    """Synthetic firmware DB: a handful of FWIM files covering the 8.3 padding
    cases (short/long base, short/long ext, a sub-sector body) plus the header
    fields build_lfi reads. Enough to exercise the device round trip."""
    con = sqlite3.connect(":memory:")
    con.execute("create table FileTable(Keyword, FileName, File)")
    con.executemany(
        "insert into FileTable values (?,?,?)",
        [
            ("FWIM", "alarm1.mp3", b"\x01" * 7680),
            ("FWIM", "kernel.drv", b"\x02" * 1024),
            ("FWIM", "KER_TEXT.BIN", b"\x03" * 512),
            ("FWIM", "fwupdate.ap", b"\x04" * 2048),
            ("FWIM", "short.bin", b"\x05" * 300),  # not a whole sector
        ],
    )
    for table, val in (
        ("SDK_VER", "1.10"),
        ("VER", "1.56"),
        ("INF_USERDEFINED_ID_48", "4512482ADF0FEEEE"),
        ("SDK_DESCRIPTION", "roundtrip-test"),
    ):
        con.execute("create table %s(val)" % table)
        con.execute("insert into %s values (?)" % table, (val,))
    con.execute("create table INF_UDISK_SN_SP(val)")
    con.execute("insert into INF_UDISK_SN_SP values (1)")
    return repack.FirmwareDB(con.serialize())


class TestRev83(unittest.TestCase):
    def test_rev83_inverts_name83(self):
        for name in ("alarm1.mp3", "kernel.drv", "KER_TEXT.BIN", "fwupdate.ap"):
            self.assertEqual(repack._rev83(repack.name83(name)).upper(), name.upper())

    def test_rev83_no_extension(self):
        self.assertEqual(repack._rev83(b"NOEXT     "), "NOEXT")


class TestDeviceRoundTrip(unittest.TestCase):
    def setUp(self):
        self.db = _roundtrip_db()
        self.lfi = repack.build_lfi(self.db)
        # the source LFI must itself be valid, or the round trip proves nothing
        repack.parse_lfi(self.lfi)

    def test_extract_returns_every_file_in_directory_order(self):
        files = repack.lfi_device_files(self.lfi)
        db_files = self.db.files("FWIM")
        # on-NAND names are upper 8.3; the DB keeps mixed case, so compare
        # case-insensitively. Extracted bodies are the sector-padded payloads.
        self.assertEqual([n.upper() for n, _ in files], [n.upper() for n, _ in db_files])
        self.assertEqual([b for _, b in files], [repack.pad512(b) for _, b in db_files])

    def test_rebuild_from_device_files_is_byte_identical(self):
        """The config-preserving guarantee: laying a unit's own LFI back out
        reproduces it exactly, so a flash image built this way keeps that
        unit's config."""
        files = repack.lfi_device_files(self.lfi)
        self.assertEqual(repack.build_lfi(self.db, files=files), self.lfi)

    def test_replace_still_applies_over_device_files(self):
        files = repack.lfi_device_files(self.lfi)
        new = b"\xEE" * 7680
        rebuilt = repack.build_lfi(self.db, {"ALARM1.MP3": new}, files)
        self.assertNotEqual(rebuilt, self.lfi)  # something changed
        # only the alarm body + its two checksums move; the rest is preserved
        d_old = dict((n, b) for n, b in repack.lfi_device_files(self.lfi))
        d_new = dict((n, b) for n, b in repack.lfi_device_files(rebuilt))
        self.assertEqual(set(d_old), set(d_new))  # same file set
        changed = {n for n in d_old if d_old[n] != d_new[n]}
        self.assertEqual(changed, {"ALARM1.MP3"})

    def test_unknown_replace_key_is_rejected(self):
        files = repack.lfi_device_files(self.lfi)
        with self.assertRaises(ValueError):
            repack.build_lfi(self.db, {"NOPE.BIN": b"\x00"}, files)


if __name__ == "__main__":
    unittest.main()