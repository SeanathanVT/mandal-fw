import random
import sqlite3
import struct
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
        self.assertEqual(repack._rev83(b"NOEXT      "), "NOEXT")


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


class TestLfiFormat(unittest.TestCase):
    """Fixed layout and checksums, so an error shared by build_lfi and parse_lfi shows up."""

    def setUp(self):
        self.lfi = repack.build_lfi(_roundtrip_db())

    def test_header_and_first_entry(self):
        self.assertEqual(self.lfi[:4], b"\x55\xaa\xf0\x0f")
        self.assertEqual(self.lfi[4:0x10], b"1.101.56\0\0\0\0")
        self.assertEqual(self.lfi[0x4F:0x61], b"\x014512482ADF0FEEEE\0")
        self.assertEqual(self.lfi[0x80:0x8F], b"roundtrip-test\0")
        self.assertEqual(self.lfi[0x200:0x20C], b"ALARM1  MP3\0")
        self.assertEqual(struct.unpack_from("<II", self.lfi, 0x210), (16, 7680))
        self.assertEqual(struct.unpack_from("<I", self.lfi, 0x21C)[0], 0x01010101 * 1920 & 0xFFFFFFFF)
        self.assertEqual(struct.unpack_from("<I", self.lfi, 0x230)[0], 31)  # 7680 bytes are 15 sectors
        self.assertEqual(self.lfi[0x2000:0x2004], b"\1\1\1\1")
        self.assertEqual(len(self.lfi), 0x2000 + 7680 + 1024 + 512 + 2048 + 512)

    def test_checksums(self):
        self.assertEqual(repack.sum16(struct.pack("<3H", 1, 0xFFFF, 0x0102)), 0x0102)
        self.assertEqual(repack.sum32(struct.pack("<3I", 1, 0xFFFFFFFF, 0x01020304)), 0x01020304)

    def test_damage_is_reported(self):
        for at, reason in ((0, "magic"), (0x20, "header checksum"), (0x300, "directory checksum"), (0x2000, "checksum for")):
            with self.subTest(reason):
                bad = bytearray(self.lfi)
                bad[at] ^= 1
                with self.assertRaisesRegex(ValueError, reason):
                    repack.parse_lfi(bytes(bad))
        with self.assertRaisesRegex(ValueError, "outside the image"):
            repack.parse_lfi(self.lfi[:-512])

    def test_unusable_file_lists_are_refused(self):
        db = _roundtrip_db()
        for files, reason in (
            ([("toolongname.bin", b"")], "8.3"), ([("a.long", b"")], "8.3"), ([("a.bin", b""), ("A.BIN", b"")], "duplicate"),
            ([("%d" % i, b"") for i in range(241)], "too many"),
        ):  # fmt: skip
            with self.subTest(reason), self.assertRaisesRegex(ValueError, reason):
                repack.build_lfi(db, files=files)
        self.assertEqual(len(repack.parse_lfi(repack.build_lfi(db, files=[("%d" % i, b"x") for i in range(240)]))), 240)


class TestContainer(unittest.TestCase):
    def test_wrap_and_unwrap(self):
        rng = random.Random(4)
        official, key, plain = rng.randbytes(0x8000), rng.randbytes(32), rng.randbytes(0x9001)
        out = repack.wrap(plain, official, key)
        self.assertEqual(repack.unwrap(out, key), plain.ljust(0x9200, b"\0"))
        self.assertEqual(struct.unpack_from("<I", out, 0x10)[0], len(out))
        self.assertEqual(repack.envelope(out)[1:], repack.envelope(official)[1:])

    def test_afi_header_and_checksum(self):
        self.assertEqual([repack.afi_checksum(b"\xff\xff\xff\xff\2" + tail) for tail in (b"", b"\3", b"\3\4")], [1, 0x301, 0x40301])
        afi = repack.build_afi([("A.BIN", b"\7" * 513)])
        self.assertEqual((afi[:4], struct.unpack_from("<I", afi, 0x10)[0]), (b"AFI\0", len(afi)))
        self.assertEqual(struct.unpack_from("<I", afi, 0xFFC)[0], repack.sum32(afi[:0xFFC]))
        self.assertEqual(struct.unpack_from("<I", afi, 0x3C)[0], (0x07070707 * 128 + 7) & 0xFFFFFFFF)

    def test_afi_entries_point_at_the_files(self):
        afi = repack.build_afi([("FWIMAGE.FW", b"A" * 700), ("FLASH_ID.BIN", b"B" * 5)])
        for entry, name, data in ((0x20, b"FWIMAGE FW ", b"A" * 700), (0x40, b"FLASH_IDBIN", b"B" * 5)):
            offset, size = struct.unpack_from("<II", afi, entry + 0x10)
            self.assertEqual((afi[entry : entry + 11], afi[offset : offset + size]), (name, data))


if __name__ == "__main__":
    unittest.main()