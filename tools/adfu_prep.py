#!/usr/bin/env python3
"""M3PL ADFU session-file prep: chip-record search and image helpers.

Port of the vendor SERACH_ID rule and the a02-os prep helpers
(work/ref/a02/adfu_prep.py). The 128-byte chip record found by search_id
selects the flash driver (fwscfXXX); an unknown NAND ID fails closed.
Static logic only; talks to no device. Stdlib only.
"""

FLASH_TYPE_DEFAULT = 0xF644
FWSC_ADDR = 0x11E000
HWSC_ADDR = 0x11E000
NAF_PARAM_ADDR = 0x125400


def search_id(flash_id_bin: bytes, id8: bytes) -> tuple[bytes, int]:
    """SERACH_ID(): first 128-byte record (from offset 512) whose 8 ID bytes match, 0xFF = any.
    Returns (record, flash_type)."""
    for off in range(512, len(flash_id_bin) - 127, 128):
        rec = flash_id_bin[off:off + 128]
        if all(rec[i] == 0xFF or rec[i] == id8[i] for i in range(8)):
            break
    else:
        raise ValueError("NAND ID %s not in FLASH_ID.BIN" % id8.hex())
    if not rec[22] & 8:
        return rec, FLASH_TYPE_DEFAULT
    m, d5 = rec[0], rec[5]
    # Manufacturer table is the a02 table, validated offline against the M3PL flash_id.bin in Task 4.
    table = [
        (m == 0xAD and d5 & 7 == 3, 0xF645), (m == 0x98, 0xF646), (m == 0xAD and d5 & 7 == 4, 0xF647),
        (m == 0xAD and d5 & 15 == 10, 0xF655), (m == 0xEC and d5 & 7 == 4, 0xF648), (m == 0x2C, 0xF649),
        (m == 0x89, 0xF651), (m == 0x45 and d5 == 0x57, 0xF650), (m == 0x45 and d5 == 0x50, 0xF652),
        (m == 0x45 and d5 == 0x56, 0xF653), (m == 0x45 and d5 & 15 == 1, 0xF654)]
    for cond, t in table:
        if cond:
            return rec, t
    return rec, FLASH_TYPE_DEFAULT


def file_by_key(db, table: str, name: str) -> bytes:
    return dict(db.files(table))[name]


def align(b: bytes, n: int) -> bytes:
    return b + b"\0" * (-len(b) % n)
