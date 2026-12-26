#!/usr/bin/env python3
"""Check a Bluetooth module flash dump: is the original firmware still in it?

DUMP is the output of tools/module_dump.py. INSTALLED is the update file that was
flashed. Passes only if one firmware slot holds INSTALLED byte for byte and the
other holds a complete older image. Talks to no device.

Usage: module_check.py DUMP INSTALLED [--matrix firmware/actions-cipher-matrix.json]
"""

import argparse
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

import module_patch as mp

FLASH_SIZE = 0x200000
# Partition table in param.bin: docs/research/avrcp-module-patch.md#backup-and-recovery-2026-12-25
SLOTS = (
    {"mbrec.bin": 0x0000, "param.bin": 0x1000, "zephyr.bin": 0x4000, "sdfs.bin": 0xEC000},
    {"mbrec.bin": 0x2000, "param.bin": 0x3000, "zephyr.bin": 0xFE000, "sdfs.bin": 0x1E6000},
)
SYSTEM_SIZE = 0xE8000
MAGIC = {"mbrec.bin": b"ACTHHTCA", "param.bin": b"ACPT", "zephyr.bin": b"ACTHHTCA", "sdfs.bin": b"sdfs.bin"}


def text(field):
    return field.split(b"\0")[0].decode("ascii", "replace")


def read_slot(dump, slot, matrix):
    """(version code, version name, board name); SystemExit if the image is incomplete."""
    system = dump[slot["zephyr.bin"]:slot["zephyr.bin"] + SYSTEM_SIZE]
    blocks = [system[o:o + 32] for o in range(0, len(system), 32)]
    written = b"".join(b for b in blocks if b != b"\xff" * 32)
    mp.require(written, "slot is empty")
    decrypt = mp.cipher_for({"zephyr.bin": (0, 0, written)}, matrix).decrypt
    for name, magic in MAGIC.items():
        mp.require(decrypt(dump[slot[name]:slot[name] + 32]).startswith(magic), name + " header is missing")
    version = decrypt(dump[slot["param.bin"]:slot["param.bin"] + 0x200])[0x180:]
    mp.require(version.startswith(b"FVER") and zlib.crc32(version[:0x7C]) == struct.unpack_from("<I", version, 0x7C)[0],
               "version block is damaged")
    return struct.unpack_from("<I", version, 4)[0], text(version[0x0C:0x4C]), text(version[0x4C:0x7C])


def check(dump, installed, matrix):
    """[(slot number, role, version)] with the original last; SystemExit if either is not intact."""
    mp.require(len(dump) == FLASH_SIZE, "dump is not 2 MiB")
    files = mp.parse_aota(installed)
    holds = [all(dump[at:at + len(files[name][2])] == files[name][2] for name, at in slot.items()) for slot in SLOTS]
    mp.require(holds.count(True) == 1, "%d slots hold the installed file, expected 1" % holds.count(True))
    ours = holds.index(True)
    result = [(n, role, read_slot(dump, SLOTS[n], matrix)) for n, role in ((ours, "installed"), (1 - ours, "original"))]
    mp.require(result[1][2][0] < result[0][2][0], "the other slot is not older than the installed file")
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dump", type=Path)
    ap.add_argument("installed", type=Path)
    ap.add_argument("--matrix", type=Path, default=mp.MATRIX)
    args = ap.parse_args()
    dump = args.dump.read_bytes()
    for number, role, version in check(dump, args.installed.read_bytes(), json.loads(args.matrix.read_text())["columns"]):
        print("slot %d  %-9s  version %#x  %s  %s" % (number, role, *version))
    print("dump sha256 %s" % hashlib.sha256(dump).hexdigest())
    print("PASS: the original firmware is in the dump")


if __name__ == "__main__":
    sys.exit(main())
