import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import adfu_prep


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
        fid = b"\x00" * 512 + _record(0x89, 0x00, id8=b"\x01\x02\x03\x04\x05\x06\x07\x08")
        with self.assertRaises(ValueError):
            adfu_prep.search_id(fid, b"\x00" * 8)

    def test_align_pads(self):
        self.assertEqual(adfu_prep.align(b"ab", 4), b"ab\0\0")


if __name__ == "__main__":
    unittest.main()
