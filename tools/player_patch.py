#!/usr/bin/env python3
"""Patch the player's own apps: song titles from tags, albums in track order, and full song
info for Bluetooth receivers.

Design and evidence: docs/research/player-metadata.md. Talks to no device.
Needs the arm-none-eabi binutils.

Usage: player_patch.py <stock.fw> <outdir> --from-device LFI [--version 0.5.0]
LFI is the lfi_full.bin backup of the unit to flash (adfu_dryrun.py). The image keeps
that unit's own touch controller firmware, see docs/recovery.md.
Settings > About Player > System Info shows the version as MDL-<version>.
Writes the four patched apps and config.bin to <outdir>/apps, then runs repack.py, which
builds and checks <outdir>/FWIMAGE.FW and UPGRADE.HEX. Only firmware 20250704 is supported.
"""

import argparse
import hashlib
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import fwu  # noqa: E402
import repack  # noqa: E402

SOURCES = ROOT / "patches" / "player_tags"
# {app: (stock sha256, file offset of the title code, file offset of the UTF-8 branch)}
APPS = {
    "mengine.ap": ("bcd1295b25638599202175f85d00acdf37d6bf5df38655b7180f9cfda8c8353c", 0xC5D4, 0x15D0C),
    "music.ap": ("e08155e7884fc184cf8c8e9943b24a12b9831eafd8c5e86d9741eb3e7da4d7e6", 0x2ADD4, 0x3890C),
    "playlist.ap": ("6e0091a0283561d833e1291d92e8fc19d63f43405d98061664fa197ac371ddce", 0x185D4, 0x1C90C),
    "mainmenu.AP": ("bc8622e062b93103b17dfe14e23293580aa1b6380ae993e9d2066834ef00c1a0", 0x175D4, 0x2410C),
}
TITLE_LEN = 14
# config.bin starts with 16 bytes, then (offset, size) pairs; setting.ap shows entry 0x94 as the version
CONFIG = "config.bin"
VERSION_ENTRY = 0x94
STOCK_VERSION = b"AGP-M3-V1.0\0"
VERSION_PREFIX = "MDL-"
# A one-character UTF-8 tag makes the stock reader write to address 1. Always skip that code: bne to b.
UTF8_BRANCH = (b"\x02\xd1", b"\x02\xe0")
# The tag table for ID3v2.2 has no genre: {app: file offset of the blank entry}
GENRE_TAG = {"mengine.ap": 0x1312C, "music.ap": 0x35D2C, "playlist.ap": 0x19D2C, "mainmenu.AP": 0x2152C}
UNKNOWN_GENRE = 0xC731  # in mengine.ap
# {app: (source, {section: (file offset, bytes available)})}
CODE = {
    "mengine.ap": ("mengine.s", {".p00110ba4": (0x2BA4, 100), ".p1a0b1890": (0x5A90, 120), ".p1a171600": (0x7800, 544)}),
    "playlist.ap": ("playlist.s", {".p18041004": (0x4004, 32), ".p18041270": (0x4270, 20), ".p180410a4": (0x40A4, 0xDE)}),
}
# {file offset: (stock bytes, new bytes)} in playlist.ap
SCAN_DATA = {
    # The reader's spare field becomes the disc number.
    0x19D16: (b"TENC", b"TPOS"),
    0x19D2F: (b"TEN", b"TPA"),
    0x1AC5D: (b"XXXXX", b"DISC\0"),
    0x1AC6F: (b"\x05", b"\x04"),
    0x1B322: (bytes(12), b"DISCNUMBER=\0"),
    0x1B340: (b"\0", b"\x0b"),
    # Compare the one-byte sort keys as unsigned: ldrsb to ldrb.
    0x9C14: (b"\x76\x56", b"\x76\x5c"),
    0x9C1A: (b"\xbf\x56", b"\xbf\x5c"),
    0x9C28: (b"\x76\x56", b"\x76\x5c"),
    0x9C2E: (b"\xbf\x56", b"\xbf\x5c"),
}


def require(ok, message):
    if not ok:
        raise SystemExit("error: " + message)


def assemble(source):
    """{section: bytes}. The code has no absolute references, so it needs no linker."""
    with tempfile.TemporaryDirectory() as tmp:
        obj, binary = str(Path(tmp) / "p.o"), Path(tmp) / "p.bin"

        def run(tool, *args):
            return subprocess.run(["arm-none-eabi-" + tool, *args], check=True, stdout=subprocess.PIPE, text=True).stdout

        run("as", "--fatal-warnings", str(SOURCES / source), "-o", obj)
        require("RELOCATION RECORDS" not in run("objdump", "-r", obj), source + " needs a linker")
        out = {}
        for name in re.findall(r"\.p[0-9a-f]{8}\b", run("objdump", "-h", obj)) or [".text"]:
            run("objcopy", "-O", "binary", "-j", name, obj, str(binary))
            out[name] = binary.read_bytes()
        return out


def patch(name, stock):
    """The patched app; the caller has checked the hash of the stock one."""
    out = bytearray(stock)

    def put(offset, new, room):
        require(len(new) <= room, "%s: code at %#x is too large" % (name, offset))
        out[offset:offset + len(new)] = new

    def replace(offset, old, new):
        require(stock[offset:offset + len(old)] == old, "unexpected bytes at %#x" % offset)
        put(offset, new, len(old))

    put(APPS[name][1], assemble("title.s")[".text"], TITLE_LEN)
    replace(APPS[name][2], *UTF8_BRANCH)
    replace(GENRE_TAG[name], b"XXX", b"TCO")
    if name in CODE:
        source, places = CODE[name]
        for section, code in assemble(source).items():
            put(places[section][0], code, places[section][1])
    if name == "mengine.ap":
        replace(UNKNOWN_GENRE, b"Unknown Genre", b"Unknown".ljust(13, b"\0"))
    if name == "playlist.ap":
        for offset, (old, new) in SCAN_DATA.items():
            replace(offset, old, new)
    return bytes(out)


def stock_apps(fw):
    """{app: bytes} from a stock .fw, with every hash checked."""
    require(fw[:16] == fwu.FWU_SIG, "not a firmware package")
    plain, _, _ = fwu.decrypt_body(fw, fwu.get_key(fw)[0])
    files = dict(repack.FirmwareDB(plain).files("FWIM"))
    for name, (digest, *_) in APPS.items():
        require(hashlib.sha256(files.get(name, b"")).hexdigest() == digest, "%s is not from firmware 20250704" % name)
    return {name: files[name] for name in APPS}


def check_device(lfi, stock):
    """The apps in the backup must be the stock ones, or the patch does not fit them."""
    files = {name.upper(): data for name, data in repack.lfi_device_files(lfi)}
    for name, data in stock.items():
        require(files.get(name.upper(), b"").rstrip(b"\0") == data.rstrip(b"\0"), "%s in the backup is not from firmware 20250704" % name)


def version_span(config):
    """(start, end) of the version text in config.bin, including its terminator."""
    offset, size = struct.unpack_from("<II", config, 16 + VERSION_ENTRY * 8)
    require(size == len(STOCK_VERSION) and offset + size <= len(config), "unexpected version entry in config.bin")
    return offset, offset + size


def patch_version(config, version):
    """The unit's config.bin with the version text replaced in place."""
    start, end = version_span(config)
    require(config[start:end] == STOCK_VERSION, "config.bin in the backup does not hold the stock version")
    text = VERSION_PREFIX + version
    require(re.fullmatch(r"[0-9A-Za-z.+-]+", version) and len(text) < end - start, "version %r does not fit" % version)
    return config[:start] + text.encode().ljust(end - start, b"\0") + config[end:]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("fw", type=Path)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--from-device", type=Path, required=True, metavar="LFI")
    ap.add_argument("--version", default="dev", help="shown as MDL-<version>, at most 7 characters (default: dev)")
    args = ap.parse_args()
    apps = args.outdir / "apps"
    stock = stock_apps(args.fw.read_bytes())
    lfi = args.from_device.read_bytes()
    check_device(lfi, stock)
    config = patch_version(dict(repack.lfi_device_files(lfi))[CONFIG.upper()], args.version)
    apps.mkdir(parents=True, exist_ok=True)
    replace = ["--from-device", str(args.from_device)]
    for name, data in stock.items():
        new = patch(name, data)
        (apps / name).write_bytes(new)
        print("%-12s %s  %d bytes changed" % (name, hashlib.sha256(new).hexdigest(), sum(a != b for a, b in zip(data, new))))
        replace += ["--replace", "%s=%s" % (name, apps / name)]
    (apps / CONFIG).write_bytes(config)
    print("%-12s version %s%s" % (CONFIG, VERSION_PREFIX, args.version))
    replace += ["--replace", "%s=%s" % (CONFIG, apps / CONFIG)]
    sys.stdout.flush()
    return subprocess.run([sys.executable, str(ROOT / "tools" / "repack.py"), str(args.fw), str(args.outdir), *replace]).returncode


if __name__ == "__main__":
    sys.exit(main())
