#!/usr/bin/env python3
"""M3PL ADFU session-file prep: chip-record search and image helpers.

Port of the vendor SERACH_ID rule and the a02-os prep helpers
(work/ref/a02/adfu_prep.py, git-ignored). The 128-byte chip record found by search_id
selects the flash driver (fwscfXXX); an unknown NAND ID fails closed.
Static logic only; talks to no device. Stdlib only.
"""

import struct

FLASH_TYPE_DEFAULT = 0xF644
FWSC_ADDR = 0x11E000
HWSC_ADDR = 0x11E000
NAF_PARAM_ADDR = 0x125400


def _manufacturer_type(m, d5):
    """The a02 manufacturer table (first match wins), validated offline
    against the M3PL flash_id.bin by tools/adfu_check.py."""
    for cond, t in (
        (m == 0xAD and d5 & 7 == 3, 0xF645),
        (m == 0x98, 0xF646),
        (m == 0xAD and d5 & 7 == 4, 0xF647),
        (m == 0xAD and d5 & 15 == 10, 0xF655),
        (m == 0xEC and d5 & 7 == 4, 0xF648),
        (m == 0x2C, 0xF649),
        (m == 0x89, 0xF651),
        (m == 0x45 and d5 == 0x57, 0xF650),
        (m == 0x45 and d5 == 0x50, 0xF652),
        (m == 0x45 and d5 == 0x56, 0xF653),
        (m == 0x45 and d5 & 15 == 1, 0xF654),
    ):
        if cond:
            return t
    return FLASH_TYPE_DEFAULT


def search_id(flash_id_bin: bytes, id8: bytes) -> tuple[bytes, int]:
    """SERACH_ID(): first 128-byte record (from offset 512) whose 8 ID bytes match, 0xFF = any.
    Returns (record, flash_type)."""
    for off in range(512, len(flash_id_bin) - 127, 128):
        rec = flash_id_bin[off : off + 128]
        if all(rec[i] == 0xFF or rec[i] == id8[i] for i in range(8)):
            break
    else:
        raise ValueError("NAND ID %s not in FLASH_ID.BIN" % id8.hex())
    if not rec[22] & 8:
        return rec, FLASH_TYPE_DEFAULT
    return rec, _manufacturer_type(rec[0], rec[5])


def file_by_key(db, table: str, name: str) -> bytes:
    return dict(db.files(table))[name]


def align(b: bytes, n: int) -> bytes:
    return b + b"\0" * (-len(b) % n)


def mfp_data(db) -> bytes:
    """Read_MFP_config_info(): 64 bytes of pin-config values picked out of the config file."""
    out = bytearray(b"\xff" * 64)
    idx = db.value("INF_PARSE_CONFIG_INDEX")
    cfgname = db.value("CFGF")
    if idx is None or cfgname is None:
        return bytes(out)
    idx = str(idx).zfill(5)
    cnt, start = int(idx[0:2]), int(idx[2:5])
    cfg = dict(db.files("CFGF"))[cfgname]
    for loop in range(cnt):
        off = struct.unpack_from("<I", cfg, 16 + (start + loop) * 8)[0]
        out[loop] = cfg[off]
    return bytes(out)


def brec_image(db, lfi_sectors: int, flash_type: int) -> tuple[bytes, bytes]:
    """BREC(subtype) as the script builds it (header fields only matter for validation here)."""
    name = [
        r
        for r in db.db.execute("select FileName, NumberD from BREC")
        if r[1] == flash_type
    ][0][0]
    brec = bytearray(align(file_by_key(db, "BREC", name), 1024))
    # guard the welcome slice below, which silently extends a shorter bytearray
    assert len(brec) >= 0x1000 + 512, "stock BREC must be >= 0x1000+512 bytes"
    welcome = align(file_by_key(db, "PLOG", db.value("PLOG")), 512)
    brec[0x1000 : 0x1000 + len(welcome)] = welcome
    res = align(file_by_key(db, "WELD", db.value("WELD")), 512)
    struct.pack_into("<HH", brec, 12, len(brec) // 512, len(res) // 512)
    struct.pack_into("<H", brec, 4, len(brec) // 512)
    struct.pack_into("<H", brec, 6, (len(brec) + len(res)) // 512)
    brec[24] = db.value("INF_REC_RDN_SUPPORT") or 0
    brec[64:128] = mfp_data(db)
    struct.pack_into("<I", brec, 8, lfi_sectors)
    return bytes(brec), res


def fwsc_image(db, driver: bytes, brec_cap: int, lfi_sectors: int) -> bytes:
    """FWSC(subtype) + AdfuUpgrade's patches. `driver` = fwscfXXX bytes (read-only copy)."""
    f = bytearray(driver)
    f[128:192] = mfp_data(db)
    if db.value("INF_AUTOREBOOT") is not None:
        f[255] = db.value("INF_AUTOREBOOT")
    if db.value("INF_FWSC_IC_CHECK") is not None:
        f[254] = db.value("INF_FWSC_IC_CHECK")
    if db.value("INF_PROG_SPEEDUP") is not None:
        f[253] = db.value("INF_PROG_SPEEDUP")
    struct.pack_into("<H", f, 6, brec_cap)
    struct.pack_into("<I", f, 8, lfi_sectors)
    f[2] = 0  # FLASH_ERASE flag: never erase
    return bytes(f)
