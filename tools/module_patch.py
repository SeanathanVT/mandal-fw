#!/usr/bin/env python3
"""Build ATS2851 Bluetooth module update files (btupg.hex) from the stock A09/A16 image.

Format and cipher: docs/research/bt-upgrade-format.md. Patch design:
docs/research/avrcp-module-patch.md. Talks to no device. Needs the
mips64-linux-gnu toolchain for the dump and avrcp images. Debian calls it mips64-linux-gnuabi64.

Usage: module_patch.py {stock,dump,avrcp} OUT [--debug] [--version-code 0x70701]
  stock  the vendor image with only its version code raised
  dump   stock + flash read-out over Bluetooth, for a backup
  avrcp  stock + song info, player settings and battery status over AVRCP, and the right device type and roles
--debug adds a log of pairing, AVRCP and volume messages to avrcp, read by module_trace.py. The docs call that image avrcp-debug.
The module's updater refuses a version code that is not higher than the
installed one. Every build is re-read, and its CRCs and changed byte
ranges are checked before OUT is written.

User-supplied inputs (git-ignored):
  firmware/btupg.hex                   from the A09 or A16 vendor package
  firmware/actions-cipher-matrix.json  from scottmconway/ats2833-and-family-firmware-tools
"""

import argparse
import collections
import hashlib
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "patches" / "module_avrcp"
STOCK = ROOT / "firmware" / "btupg.hex"
MATRIX = ROOT / "firmware" / "actions-cipher-matrix.json"

KNOWN_IMAGES = {
    "83518a9a62d272e880b3371ff5377e9b7ea1a8ae53ee644ad3d690380413bb6f": "A09/A16 7.7.0_2211110908",
}
# SHA-256 of zephyr.bin as Debian 13 and Rocky Linux 10 build it, the same for every version code: (image, whether it has run on a player).
KNOWN_BUILDS = {
    "93865c7ca7d501935a19db3af6e780f05cbae6521eec423685316de71bfe6cbf": ("dump", True),
    "b6dbe051977faa61245d9b39f9b674a0a7bae86b6bcae773b469dc5f9b736e10": ("avrcp", False),
    "cd885ac68373283f2183f65d7de485d2d147a09b8ca581a5d4c1bd243ca4eb0b": ("avrcp-debug", True),
}
# Update file layout. The updater refuses an ota.xml of 1,536 bytes or more (0xbf032128).
DATA_START, ALIGN, XML_LIMIT = 0x400, 0x200, 1536
BASE = 0xBF000000
# The UART-master app's thread, unused when the player drives the module. Its body holds the new code.
CODE_STUB, CODE, CODE_END = 0xBF00DFE4, 0xBF00DFE8, 0xBF00F96C
# The factory self-test app, from its first function to its last. The images with the player list have browse.c here.
SELF_TEST, SELF_TEST_END = 0xBF00B794, 0xBF00C188
ADD_SELF_TEST_APP, START_SELF_TEST = 0xBF0096F8, 0xBF00B6B4
ADD_UART_MASTER_APP = 0xBF0096E8
KEY_7_NEXT_APP = 0xBF09AC6C
KEY_42_RECEIVER_MODE = 0xBF09ACF8
VENDOR_PTR, OLD_VENDOR = 0xBF0B2450, 0xBF04C2B5
# {UART command case: its handler in avrcp.c}. Stock only prints a debug message there.
UART_CASES, UART_CASE_LEN = {0xBF012B34: "meta_rx", 0xBF012B58: "position_rx"}, 0x16
PLAY_STATE_CALL, OLD_PLAY_STATE = 0xBF04CFA2, 0xBF04C7AC
PASS_THROUGH_PTR, OLD_PASS_THROUGH = 0xBF0B2468, 0xBF04BF99
OTHER_OPCODES = 0xBF04C15C  # the branch that drops a frame with an unknown AV/C opcode
DISCONNECTED_PTR, OLD_DISCONNECTED = 0xBF0B2824, 0xBF04BCA1
SDP_FEATURES, CONTROLLER_FEATURES = 0xBF0B00A4, 0xBF0B05A0
DEVICE_CLASS = 0xBF059F98
# {call address: the function that registers an A2DP Sink, Hands-Free or Hands-Free Gateway record}
OTHER_ROLE_RECORDS = {0xBF06F5DC: 0xBF045A98, 0xBF06F5F4: 0xBF045B44, 0xBF06F5FA: 0xBF045B6C}
# {where a new or a stored connection takes over "connect hands-free": (srl of the flag, li 0)}
WANT_HANDS_FREE = {0xBF0377D6: ("8a34", "006c"), 0xBF038AD0: ("ba35", "006d")}
SDP_RECORD_PTR, OLD_SDP_RECORD, SDP_RECORD_COUNT = 0xBF045B40, 0xBF0B0040, 0xBF045B2E
SETTING_CALL, READ_SETTING = 0xBF055F7E, 0xBF056150
# {call address: (original function, its wrapper in avrcp-debug.c)}
TRACE_CALLS = {
    0xBF04BF1C: (0xBF069250, "trace_send"),
    0xBF012408: (0xBF05D8D0, "trace_get_volume"),
    0xBF0124C0: (0xBF05D920, "trace_set_volume"),
    0xBF010572: (0xBF00FA88, "trace_volume_event"),
    0xBF062812: (0xBF07010C, "trace_hci"),
}
# How long the module waits for the receiver's yes to a pairing code: 5 s, or 21 s. li a0,255; sll a0,8; addu v1,a0
CODE_WAIT, OLD_WAIT, LONG_WAIT = 0xBF079A1A, bytes.fromhex("87f6004b0210"), bytes.fromhex("ff6c80348de3")
# Volume to volume step: (v + 1) * steps / 128, rounded down in stock and to the nearest step here, so v = 0 is tested first.
VOLUME_STEP, OLD_STEP, NEAREST_STEP = 0xBF05A814, bytes.fromhex("6267006a09207f5843670660014878e812ea5e32012a016a"), bytes.fromhex("7f5809600720014858e812ea404a5e32022a016850670065")
# The browsing channel: {call address: (original function, its replacement in browse.c)}, the feature mask, and the
# length check of a configuration request with its debug message, which makes room for the call to check_mode.
BROWSING_CALLS = {0xBF04C864: (0xBF0455D8, "register_channels"), 0xBF044B9A: (0xBF0702BC, "request_mode")}
L2CAP_FEATURES, CONFIGURATION_REQUEST = 0xBF044EE4, 0xBF0451B4
OLD_LENGTH_CHECK = bytes.fromhex("045a0760b2b240a2bff50922c7b5c8b48115")
BSS_END_LITERAL, BSS_END = 0xBF073E14, 0xBFC2B53C
TOOLCHAIN = "mips64-linux-gnuabi64-" if shutil.which("mips64-linux-gnuabi64-gcc") else "mips64-linux-gnu-"
GCC = ("-std=gnu17 -mabi=32 -EL -march=mips32r2 -msoft-float -ffreestanding -fno-pic -mno-abicalls -G0 "
       "-fno-jump-tables -fno-builtin -fno-tree-loop-distribute-patterns -Os -Wall -Werror").split()


def require(ok, message):
    if not ok:
        raise SystemExit("error: " + message)


class Cipher:
    """ciphertext = A * plaintext XOR K over GF(2), in 32-byte blocks."""

    def __init__(self, matrix, key):
        self.key = int.from_bytes(key, "little")
        columns = [int.from_bytes(bytes.fromhex(c), "little") for c in matrix]
        self.enc = self._table(columns)
        self.dec = self._table(self._invert(columns))

    @staticmethod
    def _invert(columns):
        rows = [(c, 1 << i) for i, c in enumerate(columns)]
        for bit in range(256):
            pivot = next(i for i in range(bit, 256) if rows[i][0] >> bit & 1)
            rows[bit], rows[pivot] = rows[pivot], rows[bit]
            for i in range(256):
                if i != bit and rows[i][0] >> bit & 1:
                    rows[i] = (rows[i][0] ^ rows[bit][0], rows[i][1] ^ rows[bit][1])
        return [r[1] for r in rows]

    @staticmethod
    def _table(columns):
        table = []
        for byte in range(32):
            row = [0] * 256
            for value in range(1, 256):
                low = value & -value
                row[value] = row[value ^ low] ^ columns[8 * byte + low.bit_length() - 1]
            table.append(row)
        return table

    def _run(self, data, table, before, after):
        require(len(data) % 32 == 0, "partition is not a whole number of cipher blocks")
        out = bytearray()
        for o in range(0, len(data), 32):
            block = (int.from_bytes(data[o:o + 32], "little") ^ before).to_bytes(32, "little")
            word = after
            for row, value in zip(table, block):
                word ^= row[value]
            out += word.to_bytes(32, "little")
        return bytes(out)

    def decrypt(self, data):
        return self._run(data, self.dec, self.key, 0)

    def encrypt(self, data):
        return self._run(data, self.enc, 0, self.key)


def parse_aota(raw):
    """{name: (table offset, data offset, bytes)}; raises on any bad CRC."""
    require(raw[:4] == b"AOTA", "not an AOTA file")
    header_crc, count, table, start, end, data_crc = struct.unpack_from("<I4xH2xHHII", raw, 4)
    require(end == len(raw), "wrong file length")
    require(zlib.crc32(raw[8:start]) == header_crc, "header CRC mismatch")
    require(zlib.crc32(raw[start:end]) == data_crc, "data CRC mismatch")
    files = {}
    for at in range(table, table + 32 * count, 32):
        name, offset, size, crc = struct.unpack_from("<12s4xII4xI", raw, at)
        name = name.rstrip(b"\0").decode()
        files[name] = (at, offset, raw[offset:offset + size])
        require(zlib.crc32(files[name][2]) == crc, name + " CRC mismatch")
    return files


def cipher_for(files, matrix):
    zephyr = files["zephyr.bin"][2]
    blocks = collections.Counter(zephyr[o:o + 32] for o in range(0, len(zephyr), 32))
    cipher = Cipher(matrix, blocks.most_common(1)[0][0])
    require(cipher.decrypt(zephyr[:32]).startswith(b"ACTHHTCA"), "zephyr.bin does not decrypt")
    return cipher


def set_version(param, code):
    require(param[0x180:0x184] == b"FVER" and zlib.crc32(param[0x180:0x1FC]) == struct.unpack_from("<I", param, 0x1FC)[0],
            "unexpected version block in param.bin")
    param = bytearray(param)
    struct.pack_into("<I", param, 0x184, code)
    struct.pack_into("<I", param, 0x1FC, zlib.crc32(param[0x180:0x1FC]))
    return bytes(param)


def build_aota(raw, parts, code, version_name=None):
    """Replace encrypted partitions, set the version, and redo the layout and every CRC."""
    files = parse_aota(raw)
    files = {name: (at, parts.get(name, data)) for name, (at, _, data) in files.items()}
    out, xml = bytearray(raw[:DATA_START]), files["ota.xml"][1]

    def edit(before, value):
        nonlocal xml
        xml, count = re.subn(rb"(" + before + rb")[^<]*", lambda m: m[1] + value, xml)
        require(count == 1, "cannot edit ota.xml at %r" % before)

    edit(rb"<version_code>", b"%#x" % code)
    if version_name is not None:
        require(0 < len(version_name) < 32 and re.fullmatch(rb"[\w.-]+", version_name), "unusable version name")
        edit(rb"<version_name>", version_name)
        out[0x40:0x60] = version_name.ljust(32, b"\0")
    for name, data in parts.items():
        size = rb"<file_name>" + re.escape(name.encode()) + rb"</file_name>\s*<file_size>"
        edit(size, b"%#x" % len(data))
        edit(size + rb"[^<]*</file_size>\s*<checksum>", b"0x%08x" % zlib.crc32(data))
    require(len(xml) < XML_LIMIT, "ota.xml is too long for the updater")
    for name, (at, data) in files.items():
        data = xml if name == "ota.xml" else data
        out += bytes(-len(out) % ALIGN)
        struct.pack_into("<II4xI", out, at + 16, len(out), len(data), zlib.crc32(data))
        out += data
    struct.pack_into("<I", out, 0x7C, code)
    struct.pack_into("<II", out, 0x14, len(out), zlib.crc32(out[DATA_START:]))
    struct.pack_into("<I", out, 4, zlib.crc32(out[8:DATA_START]))
    return bytes(out)


def compile_patch(source, address=CODE, entry="vendor", flags=("-mips16",)):
    """(code bytes, {symbol: address}) linked at an address."""
    with tempfile.TemporaryDirectory() as tmp:
        obj, elf, binary = (str(Path(tmp) / n) for n in ("p.o", "p.elf", "p.bin"))

        def run(tool, *args):
            return subprocess.run([TOOLCHAIN + tool, *args], check=True, stdout=subprocess.PIPE, text=True).stdout

        run("gcc", *GCC, *flags, "-c", str(SOURCES / source), "-o", obj)
        run("ld", "--no-warn-mismatch", "-m", "elf32ltsmip", "-Ttext=%#x" % address, "-e", entry, obj, "-o", elf)
        # Only .text is copied into the image, so constants and variables elsewhere would be lost.
        extra = [w[0] for w in map(str.split, run("size", "-A", elf).splitlines())
                 if len(w) == 3 and w[0].startswith((".rodata", ".data", ".bss", ".sbss", ".sdata")) and int(w[1])]
        run("objcopy", "-O", "binary", "-j", ".text", *("-j%s" % s for s in extra if s.startswith(".rodata")), elf, binary)
        require(all(s.startswith(".rodata") for s in extra), "patch has static variables: %s" % extra)
        symbols = {w[2]: int(w[0], 16) & 0xFFFFFFFF for w in map(str.split, run("nm", elf).splitlines()) if len(w) == 3}
        return Path(binary).read_bytes(), symbols


def jal(address):
    target = (address & ~1) >> 2 & 0x3FFFFFF
    return struct.pack("<HH", 0x1800 | (target >> 16 & 0x1F) << 5 | target >> 21 & 0x1F, target & 0xFFFF)


def patch_zephyr(stock, image):
    """Apply an image's edits; each site's original bytes are checked first."""
    out = bytearray(stock)
    sites = []

    def put(address, old, new):
        o = address - BASE
        require(old is None or stock[o:o + len(old)] == old, "unexpected bytes at %#x" % address)
        out[o:o + len(new)] = new
        sites.append((o, o + len(new)))

    code, symbols = compile_patch(image + ".c")
    require(CODE + len(code) <= CODE_END, "patch is too large")
    put(CODE_STUB, None, bytes.fromhex("20e80065"))  # jr ra; nop
    put(CODE, None, code)
    # Keep "next app" (a key input on the module) from entering the app whose thread is gone.
    put(ADD_UART_MASTER_APP, bytes.fromhex("3e18cb5c"), bytes.fromhex("00650065"))  # jal app_switch_add_app
    # Key map entry {key 7, short press, ...}: with no press type it never matches.
    put(KEY_7_NEXT_APP, struct.pack("<II", 7, 0x04000000), struct.pack("<II", 7, 0))
    put(VENDOR_PTR, struct.pack("<I", OLD_VENDOR), struct.pack("<I", symbols["vendor"] | 1))
    if image in ("avrcp", "avrcp-debug"):
        for address, handler in UART_CASES.items():
            hook = bytes.fromhex("8299") + jal(symbols[handler])  # lw a0,8(s1); jal; nop...
            put(address, None, hook + bytes.fromhex("0065") * ((UART_CASE_LEN - len(hook)) // 2))
        put(PLAY_STATE_CALL, jal(OLD_PLAY_STATE), jal(symbols["play_state"]))
        put(SETTING_CALL, jal(READ_SETTING), jal(symbols["get_setting"]))
        put(PASS_THROUGH_PTR, struct.pack("<I", OLD_PASS_THROUGH), struct.pack("<I", symbols["pass_through"] | 1))
        put(DISCONNECTED_PTR, struct.pack("<I", OLD_DISCONNECTED), struct.pack("<I", symbols["disconnected"] | 1))
        put(SDP_FEATURES, b"\x02\x00", b"\x51\x00")  # AVRCP Target category 1 (player) with player settings and browsing
        put(CONTROLLER_FEATURES, b"\x01\x00", b"\x02\x00")  # category 2, which sends the volume
        put(DEVICE_CLASS, struct.pack("<I", 0x2F042C), struct.pack("<I", 0x28041C))  # VCR to portable audio player
        # A music player is no speaker, headset or phone, and must not become a receiver without those records.
        for address, register in OTHER_ROLE_RECORDS.items():
            put(address, jal(register), bytes.fromhex("00650065"))
        for address, (old, new) in WANT_HANDS_FREE.items():
            put(address, bytes.fromhex(old), bytes.fromhex(new))
        put(KEY_42_RECEIVER_MODE, struct.pack("<II", 42, 0x04000000), struct.pack("<II", 42, 0))
        put(SDP_RECORD_PTR, struct.pack("<I", OLD_SDP_RECORD), struct.pack("<I", symbols["target_record"]))
        put(SDP_RECORD_COUNT, bytes.fromhex("056a"), bytes.fromhex("096a"))  # li v0, number of attributes
        put(OTHER_OPCODES, bytes.fromhex("a961"), bytes.fromhex("0065"))  # to pass_through, which refuses it
        put(CODE_WAIT, OLD_WAIT, LONG_WAIT)
        put(VOLUME_STEP, OLD_STEP, NEAREST_STEP)
        put(BSS_END_LITERAL, struct.pack("<I", BSS_END), struct.pack("<I", BSS_END + 4))
        links = {"PLAYER_STATE": "player_state"} | ({"LOG_BROWSING": "log_browsing"} if image == "avrcp-debug" else {})
        browsing, names = compile_patch("browse.c", SELF_TEST, "check_mode", ("-mips16", *("-D%s=%#x" % (k, symbols[v]) for k, v in links.items())))
        require(SELF_TEST + len(browsing) <= SELF_TEST_END, "player list is too large")
        symbols = names | symbols
        put(SELF_TEST, None, browsing)
        put(ADD_SELF_TEST_APP, jal(0xBF05732C), bytes.fromhex("00650065"))
        put(START_SELF_TEST, bytes.fromhex("f464"), bytes.fromhex("20e80065"))  # jr ra; nop
        for address, (function, replacement) in BROWSING_CALLS.items():
            put(address, jal(function), jal(symbols[replacement]))
        put(L2CAP_FEATURES, bytes.fromhex("006d"), bytes.fromhex("086d"))  # li a1, Enhanced Retransmission Mode
        # lw a1,24(sp); move a0,s0; jal check_mode; move a2,s1; bnez v0, end of the handler; nop; nop
        put(CONFIGURATION_REQUEST, OLD_LENGTH_CHECK, bytes.fromhex("06959067") + jal(symbols["check_mode"]) + bytes.fromhex("d167bff5082a00650065"))
    if image == "avrcp-debug":
        for address, (function, wrapper) in TRACE_CALLS.items():
            put(address, jal(function), jal(symbols[wrapper]))
    return bytes(out), sites, symbols


def build(raw, matrix, image, code):
    """(update file, plaintext zephyr.bin, symbols), after re-reading and checking the result."""
    files = parse_aota(raw)
    cipher = cipher_for(files, matrix)
    stock = cipher.decrypt(files["zephyr.bin"][2])
    zephyr, sites, symbols = (stock, [], {}) if image == "stock" else patch_zephyr(stock, image)
    param = set_version(cipher.decrypt(files["param.bin"][2]), code)
    out = build_aota(raw, {"zephyr.bin": cipher.encrypt(zephyr), "param.bin": cipher.encrypt(param)}, code)

    again = parse_aota(out)
    require(cipher.decrypt(again["zephyr.bin"][2]) == zephyr and cipher.decrypt(again["param.bin"][2]) == param,
            "re-read image differs")
    require(all(again[n][2] == files[n][2] for n in ("mbrec.bin", "sdfs.bin")), "an untouched partition changed")
    stray = [i for i in range(len(stock)) if stock[i] != zephyr[i] and not any(a <= i < b for a, b in sites)]
    require(not stray, "bytes changed outside the patch sites")
    return out, zephyr, symbols


def verdict(image, digest):
    if image == "stock":
        return "the vendor's code, unchanged"
    name, on_player = KNOWN_BUILDS.get(digest, (None, False))
    if name != image:
        return "unknown build: another compiler or a changed patch. Run tools/run_tests.sh before you flash it"
    return "known build, has run on a player" if on_player else "known build, passes the emulator tests, but not on a player yet"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image", choices=("stock", "dump", "avrcp"))
    ap.add_argument("out", type=Path)
    ap.add_argument("--debug", action="store_true", help="add a log of pairing, AVRCP and volume messages to avrcp")
    ap.add_argument("--version-code", type=lambda s: int(s, 0), default=0x70701)
    ap.add_argument("--stock-file", type=Path, default=STOCK)
    ap.add_argument("--matrix", type=Path, default=MATRIX)
    args = ap.parse_args()
    if args.debug and args.image != "avrcp":
        ap.error("--debug works only with avrcp")
    image = "avrcp-debug" if args.debug else args.image
    require(not args.out.exists(), "%s exists" % args.out)
    raw = args.stock_file.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    require(digest in KNOWN_IMAGES, "unknown module image, sha256 " + digest)
    stock_code = struct.unpack_from("<I", raw, 0x7C)[0]
    require(stock_code < args.version_code <= 0xFFFFF, "--version-code must be above the stock %#x, up to 0xfffff" % stock_code)
    out, zephyr, _ = build(raw, json.loads(args.matrix.read_text())["columns"], image, args.version_code)
    args.out.write_bytes(out)
    print("stock       %s  %s" % (digest, KNOWN_IMAGES[digest]))
    print("%-11s %s  %d bytes, version %#x" % (image, hashlib.sha256(out).hexdigest(), len(out), args.version_code))
    digest = hashlib.sha256(zephyr).hexdigest()
    print("zephyr      %s" % digest)
    print("%-11s %s" % ("status", verdict(image, digest)))


if __name__ == "__main__":
    sys.exit(main())
