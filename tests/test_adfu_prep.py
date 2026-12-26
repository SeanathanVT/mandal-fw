import sqlite3
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import adfu_prep
import repack


def _record(manuf, d5, id8=b"\x00" * 8, gated=True):
    """One 128-byte flash_id record: id8 at [0:8], manuf at [0], d5 at [5],
    gate bit rec[22]&8, zero-filled. The manuf byte is part of the ID, so a
    matching query id8 must start with manuf (byte 0 is not a wildcard)."""
    rec = bytearray(128)
    rec[0:8] = id8
    rec[0] = manuf
    rec[5] = d5
    rec[22] = 8 if gated else 0
    return bytes(rec)


class TestSearchId(unittest.TestCase):
    def test_exact_match_returns_record_and_type(self):
        # manuf 0x89 -> 0xF651 (gated); first record sits at offset 512.
        # Byte 0 of the ID is the manuf, so the query id8 starts with it.
        fid = b"\x00" * 512 + _record(0x89, 0x00)
        rec, ftype = adfu_prep.search_id(fid, b"\x89" + b"\x00" * 7)
        self.assertEqual(ftype, 0xF651)
        self.assertEqual(len(rec), 128)

    def test_wildcard_record_matches(self):
        # rec id bytes 1-7 are 0xFF (any); byte 0 is the manuf (d5=0xFF
        # keeps rec[5] a wildcard), so the query starts with manuf 0x2C
        fid = b"\x00" * 512 + _record(0x2C, 0xFF, id8=b"\xff" * 8)
        _, ftype = adfu_prep.search_id(fid, b"\x2c\x22\x33\x44\x55\x66\x77\x88")
        self.assertEqual(ftype, 0xF649)  # manuf 0x2C

    def test_ungated_record_defaults(self):
        # rec[22]&8 clear -> FLASH_TYPE_DEFAULT regardless of manuf
        fid = b"\x00" * 512 + _record(0x89, 0x00, gated=False)
        _, ftype = adfu_prep.search_id(fid, b"\x89" + b"\x00" * 7)
        self.assertEqual(ftype, adfu_prep.FLASH_TYPE_DEFAULT)

    def test_unknown_id_raises(self):
        # no record has a matching id8 -> fail closed
        fid = b"\x00" * 512 + _record(
            0x89, 0x00, id8=b"\x01\x02\x03\x04\x05\x06\x07\x08"
        )
        with self.assertRaises(ValueError):
            adfu_prep.search_id(fid, b"\x00" * 8)

    def test_manufacturer_table(self):
        for manuf, d5, want in (
            (0xAD, 0x03, 0xF645), (0xAD, 0xFB, 0xF645), (0x98, 0x00, 0xF646), (0xAD, 0x0C, 0xF647),
            (0xAD, 0x5A, 0xF655), (0xEC, 0x54, 0xF648), (0x2C, 0x00, 0xF649), (0x89, 0xA5, 0xF651),
            (0x45, 0x57, 0xF650), (0x45, 0x50, 0xF652), (0x45, 0x56, 0xF653), (0x45, 0x51, 0xF654),
            (0xAD, 0x02, 0xF644), (0xEC, 0x02, 0xF644), (0x45, 0x58, 0xF644), (0x46, 0x57, 0xF644),
        ):  # fmt: skip
            with self.subTest("%#x %#x" % (manuf, d5)):
                fid = bytes(512) + _record(manuf, d5)
                self.assertEqual(adfu_prep.search_id(fid, _record(manuf, d5)[:8])[1], want)

    def test_later_record_is_returned_whole(self):
        want = _record(0x2C, 0x11)[:100] + bytes(range(28))
        fid = bytes(512) + _record(0x89, 0) + want
        self.assertEqual(adfu_prep.search_id(fid, want[:8]), (want, 0xF649))

    def test_align_pads(self):
        self.assertEqual(adfu_prep.align(b"ab", 4), b"ab\0\0")


def _db(scalars=(), files=(), brec=()):
    """Synthetic fixture DB: FileTable + BREC + the given scalar tables, so a
    missing scalar table exercises the value() -> None (absent) path."""
    con = sqlite3.connect(":memory:")
    con.execute("create table FileTable(Keyword, FileName, File)")
    con.execute("create table BREC(FileName, NumberD)")
    con.executemany("insert into FileTable values (?,?,?)", files)
    con.executemany("insert into BREC values (?,?)", brec)
    for table, val in scalars:
        con.execute("create table %s(val)" % table)
        con.execute("insert into %s values (?)" % table, (val,))
    return repack.FirmwareDB(con.serialize())


# INF_PARSE_CONFIG_INDEX "02000": cnt=2, start=0. Pointer entries at cfg[16]
# and cfg[24] point at bytes 32/33, so mfp_data picks 0xA5 and 0x5A into
# out[0]/out[1].
_MFP_SCALARS = [
    ("INF_PARSE_CONFIG_INDEX", "02000"),
    ("CFGF", "cfg.bin"),
]
_MFP_CFG = (
    b"\0" * 16
    + struct.pack("<I", 32)
    + b"\0" * 4
    + struct.pack("<I", 33)
    + b"\0" * 4
    + b"\xa5\x5a"
)


class TestImageBuilders(unittest.TestCase):
    def test_mfp_data_all_ff_when_absent(self):
        # no INF_PARSE_CONFIG_INDEX / CFGF tables at all -> 64 bytes of 0xFF
        db = _db()
        mfp = adfu_prep.mfp_data(db)
        self.assertEqual(len(mfp), 64)
        self.assertEqual(mfp, b"\xff" * 64)

    def test_mfp_data_reads_cfg_pointers(self):
        db = _db(_MFP_SCALARS, [("CFGF", "cfg.bin", _MFP_CFG)])
        mfp = adfu_prep.mfp_data(db)
        self.assertEqual(len(mfp), 64)
        self.assertEqual(mfp[0], 0xA5)
        self.assertEqual(mfp[1], 0x5A)
        self.assertEqual(mfp[2:], b"\xff" * 62)

    def test_fwsc_image_header_patches(self):
        driver = bytes(range(256))
        db = _db(
            _MFP_SCALARS
            + [
                ("INF_PROG_SPEEDUP", 0x11),
                ("INF_FWSC_IC_CHECK", 0x22),
                ("INF_AUTOREBOOT", 0x33),
            ],
            [("CFGF", "cfg.bin", _MFP_CFG)],
        )
        f = adfu_prep.fwsc_image(db, driver, 0x1234, 0xAABBCCDD)
        self.assertEqual(f[2], 0)  # FLASH_ERASE flag: never erase
        self.assertEqual(struct.unpack_from("<H", f, 6)[0], 0x1234)
        self.assertEqual(struct.unpack_from("<I", f, 8)[0], 0xAABBCCDD)
        self.assertEqual(f[128:192], adfu_prep.mfp_data(db))
        self.assertEqual(f[253], 0x11)
        self.assertEqual(f[254], 0x22)
        self.assertEqual(f[255], 0x33)
        # untouched bytes stay as the stock driver
        self.assertEqual(f[0:2], driver[0:2])
        self.assertEqual(f[200:253], driver[200:253])

    def test_fwsc_image_leaves_speed_bytes_without_tables(self):
        driver = bytes(range(256))
        f = adfu_prep.fwsc_image(_db(), driver, 1, 2)
        self.assertEqual(f[2], 0)
        self.assertEqual(f[253:256], driver[253:256])

    def test_brec_image(self):
        # real BREC files are >= 0x1000+512 so the welcome lands at +0x1000
        brec_body = b"\x51" * 0x1200
        plog = b"\x50" * 300
        weld = b"\x57" * 700
        db = _db(
            _MFP_SCALARS
            + [("PLOG", "plog.bin"), ("WELD", "weld.bin"), ("INF_REC_RDN_SUPPORT", 3)],
            [
                ("CFGF", "cfg.bin", _MFP_CFG),
                ("BREC", "brec.bin", brec_body),
                ("PLOG", "plog.bin", plog),
                ("WELD", "weld.bin", weld),
            ],
            brec=[("brec.bin", 0xF651)],
        )
        brec, res = adfu_prep.brec_image(db, 100, 0xF651)
        # 0x1200-byte body aligns to 0x1400; the 512-byte welcome lands at +0x1000
        self.assertEqual(len(brec), 0x1400)
        self.assertEqual(len(res), 1024)
        self.assertEqual(res, b"\x57" * 700 + b"\0" * 324)  # align() zero-pads
        self.assertEqual(struct.unpack_from("<H", brec, 4)[0], len(brec) // 512)
        self.assertEqual(
            struct.unpack_from("<H", brec, 6)[0], (len(brec) + len(res)) // 512
        )
        self.assertEqual(struct.unpack_from("<I", brec, 8)[0], 100)
        self.assertEqual(struct.unpack_from("<H", brec, 12)[0], len(brec) // 512)
        self.assertEqual(struct.unpack_from("<H", brec, 14)[0], len(res) // 512)
        self.assertEqual(brec[24], 3)
        self.assertEqual(brec[64:128], adfu_prep.mfp_data(db))
        self.assertEqual(brec[0x1000:0x1200], b"\x50" * 300 + b"\0" * 212)


if __name__ == "__main__":
    unittest.main()
