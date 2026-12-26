#!/usr/bin/env python3
"""Check a Bluetooth module flash dump, and turn the original firmware in it into an update file.

DUMP is a 2 MiB flash image from tools/module_shell.py, module_adfu.py or
module_dump.py. Without INSTALLED, lists both firmware slots and passes if at
least one is complete. INSTALLED is the update file that was flashed. With it,
passes only if one slot holds INSTALLED byte for byte and the other holds a
complete older image. --restore then writes that older image as an update file,
with only its version code raised. --fits passes only if UPDATE matches the running
firmware: a higher version code, and the same board, partition table, cipher key and
boot signing key. With --fits, --restore writes that running firmware. Talks to no device.

Usage: module_check.py DUMP [INSTALLED [--restore OUT --version-code 0x70702]]
       module_check.py DUMP --fits UPDATE [--restore OUT --version-code 0x70702]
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
SYSTEM_SIZE, SDFS_SIZE = 0xE8000, 0x12000
ERASED = b"\xff" * 32
# RSA-2048 public key in the boot block: -1/n mod 2^32, n, R^2 mod n
BOOT_KEY = slice(0x3C, 0x240)


def word_sum(data):
    return sum(struct.unpack("<%dI" % (len(data) // 4), data)) & 0xFFFFFFFF


def text(field):
    return field.split(b"\0")[0].decode("ascii", "replace")


class Slot:
    """One firmware image as stored in flash; SystemExit if it is incomplete."""

    def __init__(self, dump, offsets, matrix):
        def region(name, size):
            return bytes(dump[offsets[name]:offsets[name] + size])

        system = region("zephyr.bin", SYSTEM_SIZE)
        blocks = [system[o:o + 32] for o in range(0, len(system), 32)]
        while blocks and blocks[-1] == ERASED:
            blocks.pop()
        mp.require(blocks, "slot is empty")
        system = b"".join(blocks)
        self.cipher = mp.cipher_for({"zephyr.bin": (0, 0, system)}, matrix)
        head = self.cipher.decrypt(region("sdfs.bin", 32))
        mp.require(head.startswith(b"sdfs.bin"), "sdfs.bin header is missing")
        count, size, directory_sum, data_sum = struct.unpack_from("<4xII4xII", head, 8)
        mp.require(32 * (count + 1) <= size <= SDFS_SIZE and size % 32 == 0, "sdfs.bin header is damaged")
        self.parts = {
            "mbrec.bin": region("mbrec.bin", 0x1000),
            "param.bin": region("param.bin", 0x200),
            "zephyr.bin": system,
            "sdfs.bin": region("sdfs.bin", size),
        }
        sdfs = self.cipher.decrypt(self.parts["sdfs.bin"])
        data = 32 * (count + 1)
        mp.require(word_sum(sdfs[32:data]) == directory_sum and word_sum(sdfs[data:]) == data_sum, "sdfs.bin is damaged")
        mp.require(self.cipher.decrypt(self.parts["mbrec.bin"][:32]).startswith(b"ACTHHTCA"), "mbrec.bin header is missing")
        self.param = self.cipher.decrypt(self.parts["param.bin"])
        for magic, start, end in ((b"ACPT", 0, 0x17C), (b"FVER", 0x180, 0x1FC)):
            mp.require(self.param.startswith(magic, start)
                       and zlib.crc32(self.param[start:end]) == struct.unpack_from("<I", self.param, end)[0],
                       "param.bin is damaged")
        self.code = struct.unpack_from("<I", self.param, 0x184)[0]
        self.name, self.board = text(self.param[0x18C:0x1CC]), text(self.param[0x1CC:0x1FC])


def survey(dump, matrix):
    """For each slot, its Slot or the reason it is incomplete."""
    mp.require(len(dump) == FLASH_SIZE, "dump is not 2 MiB")
    found = []
    for offsets in SLOTS:
        try:
            found.append(Slot(dump, offsets, matrix))
        except SystemExit as error:
            found.append(str(error).removeprefix("error: "))
    return found


def describe(number, role, slot):
    return "slot %d  %-9s  version %#x  %s  %s" % (number, role, slot.code, slot.name, slot.board)


def check(dump, installed, matrix):
    """((slot number, installed Slot), (slot number, original Slot)); SystemExit if either is not intact."""
    mp.require(len(dump) == FLASH_SIZE, "dump is not 2 MiB")
    files = mp.parse_aota(installed)
    holds = [all(dump[at:at + len(files[name][2])] == files[name][2] for name, at in slot.items()) for slot in SLOTS]
    mp.require(holds.count(True) == 1, "%d slots hold the installed file, expected 1" % holds.count(True))
    n = holds.index(True)
    ours, original = Slot(dump, SLOTS[n], matrix), Slot(dump, SLOTS[1 - n], matrix)
    mp.require(original.code < ours.code, "the other slot is not older than the installed file")
    mp.require(original.board == ours.board, "the two slots are for different boards")
    mp.require(original.param[:0x180] == ours.param[:0x180], "the two slots have different partition tables")
    return (n, ours), (1 - n, original)


def check_fits(dump, update, matrix):
    """(slot number, running Slot, update's Slot); SystemExit if the update does not match the running firmware."""
    slots = [(n, slot) for n, slot in enumerate(survey(dump, matrix)) if isinstance(slot, Slot)]
    mp.require(slots, "no complete firmware in the dump")
    n, running = max(slots, key=lambda item: item[1].code)
    image = bytearray(b"\xff" * FLASH_SIZE)
    files = mp.parse_aota(update)
    for name, at in SLOTS[0].items():
        image[at:at + len(files[name][2])] = files[name][2]
    new = Slot(image, SLOTS[0], matrix)
    mp.require(new.code > running.code, "the update's version code %#x is not above the running %#x" % (new.code, running.code))
    for what, a, b in (
        ("board name", new.board, running.board),
        ("partition table", new.param[:0x180], running.param[:0x180]),
        ("cipher key", new.cipher.key, running.cipher.key),
        ("boot signing key", *(s.cipher.decrypt(s.parts["mbrec.bin"])[BOOT_KEY] for s in (new, running))),
    ):
        mp.require(a == b, "the update has a different %s, do not flash it" % what)
    return n, running, new


def restore(installed, original, code):
    """The original firmware as an update file, re-read and compared."""
    param = original.cipher.encrypt(mp.set_version(original.param, code))
    out = mp.build_aota(installed, {**original.parts, "param.bin": param}, code, original.name.encode())
    again = mp.parse_aota(out)
    mp.require(all(again[n][2] == data for n, data in original.parts.items() if n != "param.bin"), "re-read image differs")
    changed = {i for i, (a, b) in enumerate(zip(original.param, original.cipher.decrypt(again["param.bin"][2]))) if a != b}
    mp.require(changed <= {*range(0x184, 0x188), *range(0x1FC, 0x200)}, "param.bin changed beyond its version")
    return out


def write_restore(args, installed, installed_code, original):
    mp.require(installed_code < args.version_code <= 0xFFFFF, "--version-code must be above the installed one, up to 0xfffff")
    mp.require(not args.restore.exists(), "%s exists" % args.restore)
    out = restore(installed, original, args.version_code)
    args.restore.write_bytes(out)
    print("wrote %s, %d bytes, version %#x, sha256 %s" % (args.restore, len(out), args.version_code, hashlib.sha256(out).hexdigest()))


def check_backup(args, dump, matrix):
    """A dump with no installed update to look for: list its slots, and compare it with --fits."""
    slots = survey(dump, matrix)
    for number, slot in enumerate(slots):
        print(describe(number, "complete", slot) if isinstance(slot, Slot) else "slot %d  %s" % (number, slot))
    print("dump sha256 %s" % hashlib.sha256(dump).hexdigest())
    mp.require(any(isinstance(slot, Slot) for slot in slots), "no complete firmware in the dump")
    if args.fits:
        update = args.fits.read_bytes()
        number, running, new = check_fits(dump, update, matrix)
        print(describe(number, "running", running))
        print("PASS: the update fits this module")
        if args.restore:
            write_restore(args, update, new.code, running)
        return
    print("PASS: the dump holds complete firmware")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dump", type=Path)
    ap.add_argument("installed", type=Path, nargs="?")
    ap.add_argument("--restore", type=Path, metavar="OUT")
    ap.add_argument("--version-code", type=lambda s: int(s, 0), help="for --restore: higher than any image flashed so far")
    ap.add_argument("--fits", type=Path, metavar="UPDATE")
    ap.add_argument("--matrix", type=Path, default=mp.MATRIX)
    args = ap.parse_args()
    mp.require((args.restore is None) == (args.version_code is None), "--restore and --version-code go together")
    mp.require(args.installed or args.fits or not args.restore, "--restore needs INSTALLED or --fits")
    mp.require(not (args.installed and args.fits), "--fits takes no INSTALLED")
    dump, matrix = args.dump.read_bytes(), json.loads(args.matrix.read_text())["columns"]
    if not args.installed:
        return check_backup(args, dump, matrix)
    installed = args.installed.read_bytes()
    slots = check(dump, installed, matrix)
    for role, (number, slot) in zip(("installed", "original"), slots):
        print(describe(number, role, slot))
    print("dump sha256 %s" % hashlib.sha256(dump).hexdigest())
    print("PASS: the original firmware is in the dump")
    if args.restore:
        write_restore(args, installed, slots[0][1].code, slots[1][1])


if __name__ == "__main__":
    sys.exit(main())
