#!/usr/bin/env python3
"""Repack Actions FWU v3 firmware: no-op round trip + LFI/UPGRADE.HEX build.

Phase 3 of docs/research/strategy.md. LFI/AFI/updater-check logic ported
from a02-os tools/flash/{a02fw,mkupgrade}.py (MIT, (c) 2026 A02-OS
contributors); container crypto from tools/fwu.py (Rockbox-derived, see
its docstring). Static analysis only; talks to no device. Stdlib only.

Usage: repack.py <stock.fw> <outdir> [--replace NAME=PATH] [--from-device LFI]
  1. decrypt the stock .fw, re-encrypt it, assert the result is
     byte-identical (no-op round trip of the container)
  2. build the LFI (FWIMAGE.FW) from the FWIM set exactly like the vendor
     Maker, verify it the way fwupdate.AP does; --replace swaps one FWIM
     file's bytes (the Phase 5 patch hook)
  3. build AFI{FWIMAGE.FW, FLASH_ID.BIN} + UPGRADE.HEX, verify by an
     independent unwrap replaying the on-device updater's checks
Writes repacked.fw, FWIMAGE.FW, UPGRADE.HEX; prints sha256 + sizes.
Exits nonzero on any failed check.
"""

import argparse
import hashlib
import sqlite3
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fwu  # noqa: E402

LFI_MAGIC = 0x0FF0AA55
LFI_DIR_MAX = (0x2000 - 0x200) // 0x20  # 240 entries


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def sum16(b):
    return sum(struct.unpack_from("<%dH" % (len(b) // 2), b)) & 0xFFFF


def sum32(b):
    return sum(struct.unpack_from("<%dI" % (len(b) // 4), b)) & 0xFFFFFFFF


def name83(fn):
    base, _, ext = fn.upper().rpartition(".")
    if not base:
        base, ext = ext, ""
    if len(base) > 8 or len(ext) > 3:
        raise ValueError("not an 8.3 name: %r" % fn)
    return (base.ljust(8) + ext.ljust(3)).encode("ascii")


def pad512(b, fill=b"\0"):
    return b + fill * (-len(b) % 512)


# ---------------------------------------------------------------- firmware database


class FirmwareDB:
    """The decrypted .fw body is an SQLite database; FileTable holds every file.
    Lives in memory (3.11+ deserialize); nothing is written back to disk."""

    def __init__(self, body):
        self.db = sqlite3.connect(":memory:")
        self.db.deserialize(body)

    def value(self, table):
        try:
            row = self.db.execute("select * from %s" % table).fetchone()
        except sqlite3.OperationalError:
            return None  # table absent on this device (cross-device port)
        return None if row is None else row[0]

    def files(self, keyword):
        return [
            (name, bytes(blob))
            for name, blob in self.db.execute(
                "select FileName, File from FileTable where Keyword=? order by rowid",
                (keyword,),
            )
        ]


# ---------------------------------------------------------------- LFI (FWIMAGE.FW)


def build_lfi(db, replace=None, files=None):
    """Build the LFI exactly like the vendor Maker: FWIM files in table order,
    zero-padded to 512-byte sectors, packed from sector 16. `replace` maps an
    8.3 name to new bytes (the patch hook); unused keys are an error.

    `files` overrides the source with an explicit (name, bytes) list; the
    --from-device path passes a device's own LFI files so the rebuild keeps
    that unit's factory provisioning (user settings are not in the LFI;
    verified 2026-12-24). Header fields always come from the firmware DB."""
    replace = {k.upper(): v for k, v in (replace or {}).items()}
    source = db.files("FWIM") if files is None else files
    files = []
    for name, blob in source:
        files.append((name, replace.pop(name.upper(), blob)))
    if replace:
        raise ValueError("replace: not in the firmware: %s" % ", ".join(replace))
    if len(files) > LFI_DIR_MAX:
        raise ValueError("too many files for the LFI directory")

    hdr = bytearray(0x2000)
    body = bytearray()
    sector = 0x2000 // 512
    seen = set()
    for i, (name, blob) in enumerate(files):
        n = name83(name)
        if n in seen:
            raise ValueError("duplicate file %s" % name)
        seen.add(n)
        data = pad512(blob)
        e = 0x200 + i * 0x20
        hdr[e : e + 11] = n
        struct.pack_into("<II", hdr, e + 0x10, sector, len(data))
        struct.pack_into("<I", hdr, e + 0x1C, sum32(data))
        body += data
        sector += len(data) // 512

    struct.pack_into("<I", hdr, 0, LFI_MAGIC)
    version = (db.value("SDK_VER") + db.value("VER")).encode("ascii")  # "1.10"+"1.56"
    hdr[4 : 4 + len(version)] = version
    struct.pack_into("<I", hdr, 0x10, sum32(bytes(hdr[0x200:0x2000])))
    hdr[0x4F] = db.value("INF_UDISK_SN_SP") or 0
    uid = (db.value("INF_USERDEFINED_ID_48") or "").encode("ascii")
    hdr[0x50 : 0x50 + len(uid)] = uid
    desc = (db.value("SDK_DESCRIPTION") or "").encode("ascii")
    hdr[0x80 : 0x80 + len(desc)] = desc
    struct.pack_into("<H", hdr, 0x1FE, sum16(bytes(hdr[:0x1FE])))
    return bytes(hdr) + bytes(body)


def parse_lfi(lfi):
    """Check an LFI the way the updater's verify pass does; return its directory."""
    if struct.unpack_from("<I", lfi, 0)[0] != LFI_MAGIC:
        raise ValueError("LFI: bad magic")
    if sum16(lfi[:0x1FE]) != struct.unpack_from("<H", lfi, 0x1FE)[0]:
        raise ValueError("LFI: bad header checksum")
    if sum32(lfi[0x200:0x2000]) != struct.unpack_from("<I", lfi, 0x10)[0]:
        raise ValueError("LFI: bad directory checksum")
    out = []
    for e in range(0x200, 0x2000, 0x20):
        if lfi[e] == 0:
            break
        sec, length = struct.unpack_from("<II", lfi, e + 0x10)
        chk = struct.unpack_from("<I", lfi, e + 0x1C)[0]
        data = lfi[
            sec * 512 : sec * 512 + (length >> 9) * 512
        ]  # updater sums whole sectors
        if sec * 512 + length > len(lfi):
            raise ValueError("LFI: %s outside the image" % lfi[e : e + 11])
        if sum32(data) != chk:
            raise ValueError("LFI: bad checksum for %s" % lfi[e : e + 11])
        out.append((lfi[e : e + 11].decode("ascii"), sec, length, chk))
    return out


def lfi_device_extent(header):
    """Bytes the device's own LFI directory claims.

    The device can lay files past the rebuild's end (CONFIG BIN/TXT at the
    image tail), so a read sized only off the rebuild truncates the backup.
    """
    end = 0
    for e in range(0x200, 0x2000, 0x20):
        if header[e] == 0:
            break
        sec, length = struct.unpack_from("<II", header, e + 0x10)
        end = max(end, sec * 512 + length)
    return (end + 511) // 512 * 512


def _rev83(raw):
    """An on-NAND 8.3 name (11 bytes, space padded) back to the DB's dotted
    form, e.g. b"ALARM1  MP3" -> "ALARM1.MP3". Case is lost on-NAND; the
    --replace lookup is case-insensitive so this is sufficient."""
    base = raw[0:8].decode("ascii").strip()
    ext = raw[8:11].decode("ascii").strip()
    return base + ("." + ext if ext else "")


def lfi_device_files(lfi):
    """A device LFI's files as (dotted name, bytes) in directory order. The
    bytes are the on-NAND sector-padded payloads, so laying them back out with
    build_lfi(files=...) is byte-faithful to the unit -- config preserved."""
    out = []
    for raw, sec, length, _chk in parse_lfi(lfi):
        out.append((_rev83(raw.encode("ascii")), lfi[sec * 512 : sec * 512 + length]))
    return out


# ---------------------------------------------------------------- AFI container


def build_afi(files):
    """AFI archive (Actions/Rockbox layout): 0x20 header, 126 x 0x20 entries,
    0x20 post header, data 512-aligned. The updater only looks for the 8.3
    names and the +0x10 offset / +0x14 size."""
    head = bytearray(0x1000)
    data = bytearray()
    off = len(head)
    for i, (name, blob) in enumerate(files):
        e = 0x20 + i * 0x20
        head[e : e + 11] = name83(name)
        head[e + 11] = ord("I")
        struct.pack_into("<III", head, e + 0x0C, 0, off, len(blob))
        struct.pack_into("<I", head, e + 0x1C, afi_checksum(blob))
        chunk = pad512(blob)
        data += chunk
        off += len(chunk)
    head[0:4] = b"AFI\0"
    struct.pack_into("<I", head, 0x10, len(head) + len(data))
    struct.pack_into("<I", head, 0x1000 - 4, afi_checksum(bytes(head[: 0x1000 - 4])))
    return bytes(head) + bytes(data)


def afi_checksum(b):
    n = len(b) & ~3
    s = sum32(b[:n])
    rest = b[n:]
    if len(rest) == 1:
        s += rest[0]
    elif len(rest) == 2:
        s += struct.unpack("<H", rest)[0]
    elif len(rest) == 3:
        s += struct.unpack("<H", rest[:2])[0] + (rest[2] << 16)
    return s & 0xFFFFFFFF


# ---------------------------------------------------------------- FWU v3 envelope + cipher


def rounds_for(file_size):
    return max(1, 16 - (file_size >> 25))


def envelope(official):
    """Sector 0, block A and block B of an FWU v3 file, plus the A/B selectors."""
    a, b = official[0x1EE] & 15, official[0x1FE] & 15
    offa, offb = 512 * (1 + a), 512 * (1 + b)
    sec0 = official[:512]
    blk_a = official[512 + offa : 512 + offa + 1024]
    blk_b = official[512 + offa + 1024 + offb : 512 + offa + 1024 + offb + 512]
    return sec0, blk_a, blk_b, offa, offb


def wrap(plain, official, key):
    """Encrypt `plain` (AFI) and interleave it with the official envelope ->
    UPGRADE.HEX bytes. The player derives the same session key it already
    accepts because sector 0 / block A / block B are reused verbatim."""
    plain = pad512(plain)
    sec0, blk_a, blk_b, offa, offb = envelope(official)
    size = len(plain) + 0x800
    ct = fwu.atj2127_encrypt(plain, key, rounds_for(size))
    out = (
        bytearray(sec0)
        + ct[:offa]
        + blk_a
        + ct[offa : offa + offb]
        + blk_b
        + ct[offa + offb :]
    )
    struct.pack_into("<I", out, 0x10, len(out))  # fw_size (not covered by any check)
    assert len(out) == size
    return bytes(out)


def unwrap(hexfile, key):
    """Inverse of wrap(), for verification: returns the decrypted AFI."""
    a, b = hexfile[0x1EE] & 15, hexfile[0x1FE] & 15
    offa, offb = 512 * (1 + a), 512 * (1 + b)
    ct = (
        hexfile[512 : 512 + offa]
        + hexfile[512 + offa + 1024 : 512 + offa + 1024 + offb]
        + hexfile[512 + offa + 1024 + offb + 512 :]
    )
    return fwu.atj2127_decrypt(ct, key, rounds_for(len(hexfile)))


def repack_fw(stock, keybuf):
    """Decrypt + re-encrypt the whole container; returns (repacked, plaintext, is_atj)."""
    plain, is_atj, rounds = fwu.decrypt_body(stock, keybuf)
    if is_atj:
        ct = fwu.atj2127_encrypt(plain, keybuf, rounds)
    else:
        ct = fwu.rc4_stream(plain, fwu.rc4_key_schedule(keybuf))
    sec0, blk_a, blk_b, offa, offb = envelope(stock)
    out = (
        bytearray(sec0)
        + ct[:offa]
        + blk_a
        + ct[offa : offa + offb]
        + blk_b
        + ct[offa + offb :]
    )
    return bytes(out), plain, is_atj


# ---------------------------------------------------------------- updater check replay


def device_check(h, nand_id=None, log=print):
    """Replay what fwupdate.AP + FWDec.al do with the file, fail on anything
    they would reject (a02-os mkupgrade.device_check, ported)."""
    if len(h) < 0x4800:
        raise ValueError("file shorter than the 0x4800-byte first read")
    if len(h) % 512:
        raise ValueError(
            "file size is not a whole number of 512-byte sectors (truncated copy?)"
        )
    if h[:16] != fwu.FWU_SIG:
        raise ValueError("FWU magic")
    if (
        struct.unpack_from("<I", h, 0x14)[0] != 0x200
        or h[0x18] != 0x7E
        or h[0x19] != 0xE1
    ):
        raise ValueError("FWU header (block size / version / type)")
    if h[0x1A:0x2A] != fwu.SIG2_V3:
        raise ValueError("FWU second signature")
    key, _, _, checks = fwu.get_key(h)  # ECIES check on OUR file's envelope
    failed = [k for k, v in checks.items() if v is False]
    if failed:
        raise ValueError("envelope self-checks failed: %s" % ", ".join(failed))
    log("  envelope + session key: ok")

    plain = unwrap(h, key)
    first = plain[:0x4000]
    ents = {}
    for off in range(0, 0x4000, 0x20):
        n = first[off : off + 11]
        if n in (b"FWIMAGE FW ", b"FLASH_IDBIN") and n not in ents:
            ents[n] = struct.unpack_from("<II", first, off + 0x10)
    if len(ents) != 2:
        raise ValueError(
            "FWIMAGE.FW / FLASH_ID.BIN not found in the first 0x4000 bytes"
        )
    (fo, fl), (io, il) = ents[b"FWIMAGE FW "], ents[b"FLASH_IDBIN"]
    for o, ln in ((fo, fl), (io, il)):
        if o % 512 or o + 0x800 + ln > len(h):
            raise ValueError("entry offset/size out of range")
    log("  directory: FWIMAGE.FW %d bytes, FLASH_ID.BIN %d bytes" % (fl, il))

    if nand_id is None:
        log("  NAND ID check skipped (this project has no unit-specific NAND ID yet)")
    elif nand_id not in plain[io : io + il]:
        raise ValueError("this unit's NAND ID is not in FLASH_ID.BIN")
    else:
        log("  NAND ID %s listed in FLASH_ID.BIN: ok" % nand_id.hex())

    lfi = plain[fo : fo + fl]
    d = parse_lfi(lfi)
    log("  LFI: header/dir checksums ok, %d files, every file checksum ok" % len(d))
    end = max(sec * 512 + ln for _, sec, ln, _ in d)
    if end > fl:
        raise ValueError("LFI files extend past FWIMAGE.FW")
    return lfi


# ---------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser(
        description="Repack an Actions FWU v3 firmware (see module docstring)."
    )
    ap.add_argument("fw")
    ap.add_argument("outdir")
    ap.add_argument(
        "--replace",
        action="append",
        default=[],
        metavar="NAME=PATH",
        help="swap one FWIM file's bytes (Phase 5 patch hook)",
    )
    ap.add_argument(
        "--from-device",
        metavar="LFI",
        help="lay a device's own LFI backup back out instead of the "
        "factory-provided FWIM set, keeping the 12 files that differ from the "
        "stock baseline. Needed for any image that will be flashed: they "
        "include the touch controller firmware (docs/recovery.md). The .fw still supplies the envelope, key, header fields "
        "and FLASH_ID.BIN",
    )
    a = ap.parse_args()
    stock = Path(a.fw).read_bytes()
    outdir = Path(a.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    # cipher self-check: no official UPGRADE.HEX exists to test against, so
    # prove encrypt ∘ decrypt == identity on a probe sector first
    probe = bytes(range(256)) * 2
    pkey = bytes(range(32))
    if (
        fwu.atj2127_decrypt_sector(
            fwu.atj2127_encrypt_sector(probe, pkey, 15), pkey, 15
        )
        != probe
    ):
        print("ATJ2127 encrypt/decrypt are not inverses — aborting")
        return 1

    print("== container ==")
    if stock[:16] != fwu.FWU_SIG or stock[0x1A:0x2A] != fwu.SIG2_V3:
        print("not an FWU v3 file")
        return 1
    fw_size = struct.unpack_from("<I", stock, 0x10)[0]
    print("  fw_size  : %d (file %d)" % (fw_size, len(stock)))
    keybuf, _, _, checks = fwu.get_key(stock)
    failed = [k for k, v in checks.items() if v is False]
    print(
        "  envelope : %s"
        % ("all self-checks ok" if not failed else "FAILED: " + ", ".join(failed))
    )
    if failed:
        return 1

    print("== no-op round trip ==")
    repacked, plain, is_atj = repack_fw(stock, keybuf)
    same = repacked == stock
    print("  cipher   : %s" % ("ATJ2127 sector" if is_atj else "RC4"))
    print("  byte-identical to stock:", same)
    print("  stock    : sha256 %s" % sha256(stock))
    print("  repacked : sha256 %s" % sha256(repacked))
    if not same:
        return 1
    (outdir / "repacked.fw").write_bytes(repacked)

    print("== LFI build ==")
    db = FirmwareDB(plain)
    rep = {k: Path(p).read_bytes() for k, p in (x.split("=", 1) for x in a.replace)}
    if rep:
        print("  replaced :", ", ".join(sorted(rep)))
    src_files = None
    if a.from_device:
        dev = Path(a.from_device).read_bytes()
        src_files = lfi_device_files(dev)
        stock_names = {n.upper() for n, _ in db.files("FWIM")}
        dev_names = {n.upper() for n, _ in src_files}
        if stock_names != dev_names:
            print(
                "REFUSED: device LFI file set differs from the stock .fw "
                "(device-only: %s; stock-only: %s). Wrong backup or wrong "
                "firmware?"
                % (
                    ", ".join(sorted(dev_names - stock_names)) or "none",
                    ", ".join(sorted(stock_names - dev_names)) or "none",
                )
            )
            return 1
        print("  source   : device LFI %s" % a.from_device)
        print("             %d files, file set matches the stock .fw" % len(src_files))
    lfi = build_lfi(db, rep, src_files)
    d = parse_lfi(lfi)
    print("  files    : %d (LFI dir max %d)" % (len(d), LFI_DIR_MAX))
    print("  dir sum  : 0x%08x" % sum32(lfi[0x200:0x2000]))
    print("  size     : %d (0x%x)" % (len(lfi), len(lfi)))
    print("  sha256   : %s" % sha256(lfi))
    (outdir / "FWIMAGE.FW").write_bytes(lfi)

    print("== UPGRADE.HEX ==")
    flash_id = dict(db.files("NAND_ID"))["flash_id.bin"]
    afi = build_afi([("FWIMAGE.FW", lfi), ("FLASH_ID.BIN", flash_id)])
    upg = wrap(afi, stock, keybuf)
    try:
        device_check(upg)
    except ValueError as e:
        print("REFUSED: %s" % e)
        return 1
    print("  sha256   : %s" % sha256(upg))
    (outdir / "UPGRADE.HEX").write_bytes(upg)
    print("OK  artifacts in %s" % outdir)
    if not a.from_device:
        print("WARNING: do not flash this image. It can overwrite the touch controller's firmware")
        print("         with an older one. Use --from-device, see docs/recovery.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
