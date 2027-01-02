#!/usr/bin/env python3
"""Patch the player's own apps: song titles from tags, tags of WAV files, albums in track order,
full song info for Bluetooth receivers, volume buttons that follow the receiver, and a
screen for pairing codes.

Design and evidence: docs/research/player-metadata.md. Talks to no device.
Needs the arm-none-eabi binutils.

Usage: player_patch.py <stock.fw> <outdir> --from-device LFI [--version 0.5.0]
LFI is the lfi_full.bin backup of the unit to flash (adfu_dryrun.py). The image keeps
that unit's own touch controller firmware, see docs/recovery.md.
Settings > About Player > System Info shows the version as MDL-<version>.
Writes the seven patched apps and config.bin to <outdir>/apps, then runs repack.py, which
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
APPS = {  # stock sha256
    "mengine.ap": "bcd1295b25638599202175f85d00acdf37d6bf5df38655b7180f9cfda8c8353c",
    "music.ap": "e08155e7884fc184cf8c8e9943b24a12b9831eafd8c5e86d9741eb3e7da4d7e6",
    "playlist.ap": "6e0091a0283561d833e1291d92e8fc19d63f43405d98061664fa197ac371ddce",
    "mainmenu.AP": "bc8622e062b93103b17dfe14e23293580aa1b6380ae993e9d2066834ef00c1a0",
    "setting.ap": "b5dd72961de5adfb050fa0f0023c5ea47069d6b3541966cb1b1b0641d85bcba5",
    "btengine.ap": "cc5e970c757a76d48bcbe8bb52d5d4d4c0ea3209e172189baa52406056b26c5b",
    "bt.ap": "13f1465860cb3c589b9e1386f8ccd98ed54877925b62ad8b7334f1139c39ee33",
}
# The tag reader's copies: {app: file offsets of the title code and the blank ID3v2.2 genre entry}
READERS = {
    "mengine.ap": (0xC5D4, 0x1312C),
    "music.ap": (0x2ADD4, 0x35D2C),
    "playlist.ap": (0x185D4, 0x19D2C),
    "mainmenu.AP": (0x175D4, 0x2152C),
}
TITLE_LEN = 14
# {app: (file offset and address of the reader's bank, SHIFT in formats.s, the same two of the MP4 parser's bank, file offset of its size)}
FORMATS = {
    "mengine.ap": (0xBC00, 0x1D091E00, 0, 0x15000, 0x1DAF6500, 0x211C),
    "music.ap": (0x2A400, 0x1C0E2000, 0, 0x37C00, 0x1CAD0E00, 0x2110),
    "playlist.ap": (0x17C00, 0x1C022000, 0x4C, 0x1BC00, 0x1C910E00, 0x2068),
    "mainmenu.AP": (0x16C00, 0x1C102000, 0, 0x23400, 0x1CC10E00, 0x2188),
}
GUARD = {"mengine.ap": 0x1838, "music.ap": 0x185C, "playlist.ap": 0x1814, "mainmenu.AP": 0x1868}  # file offset of the size of the reader's bank
# {app: (file offset, address)} of the bank with the Ogg parser
OGG = {"mengine.ap": (0x14800, 0x1DAB6500), "music.ap": (0x37400, 0x1CA90E00), "playlist.ap": (0x1B400, 0x1C8D0E00), "mainmenu.AP": (0x22C00, 0x1CBD0E00)}
OGG_LEN = 0x270
FLAC_ENTRY = 0x40  # of flac in ogg.s
TRACKS = 0x29  # in mengine.s
# {app: (file offsets of the ID3v1 and the ID3v2 parser's bank, file offset of the size of the second)}
ID3 = {"mengine.ap": (0x12400, 0x12C00, 0x20D4), "music.ap": (0x35000, 0x35800, 0x20C8), "playlist.ap": (0x19000, 0x19800, 0x2020), "mainmenu.AP": (0x20800, 0x21000, 0x2140)}
ID3_LEN = 0x53C
GENRES = 0x1C0  # in the ID3v1 parser's bank: where each genre name starts, and DRUM_AND_BASS is the last one in its place
DRUM_AND_BASS = 127
# {app: file offsets of the APE parser's bank and of its size}
APE = {"mengine.ap": (0x13C00, 0x20EC), "music.ap": (0x36800, 0x20E0), "playlist.ap": (0x1A800, 0x2038), "mainmenu.AP": (0x22000, 0x2158)}
WMA = 0x1A000  # file offset of the WMA parser's bank in playlist.ap
WMA_LEN = 0x5C0
WMA_TEXT = ((0x16A, 0x2A6), (0x2CC, 0x3F0))  # the stock code that wma_text.s replaces
WMA_DISC = 0x594  # in that bank: address and size of the name of the field that holds the disc number
WMA_DISC_NAME = "WM/PartOfSet"
APE_LEN = 0x480
APE_NAME = 0x78  # of name in ape_name.s
ID3_ENTRIES = (0, 0x44, 0xD0, 0x120)  # of tag, frame, text and skip in id3.s
READER_LEN = 0x598
READER_MAX = {"mengine.ap": 0x6E0, "music.ap": 0x714, "playlist.ap": 0x714, "mainmenu.AP": 0x714}  # as PARSER_MAX, for the reader's bank
# {app: (file offset and address of the volume button code, address of the function that sets the volume, file offset of the slider's call)}
VOLUME = {
    "music.ap": (0x20E24, 0x18DA1C24, 0x18B61B60, 0x218AC),
    "mainmenu.AP": (0x105B8, 0x18DA1BB8, 0x18B61A00, 0x110AC),
    "playlist.ap": (0x1480C, 0x18DA1A0C, 0x18B61A00, 0x154AC),
    "setting.ap": (0x18A24, 0x18DA1C24, 0x18B61B08, 0x194AC),
}
VOLUME_LEN = 52
SLIDER = 0x18DE1AAC
TAKE_OVER = 0x20  # of volume.s
PARSER_LEN = 0x4E0
PARSER_MAX = 0x75C  # the largest stock bank in the same memory
# config.bin starts with 16 bytes, then (offset, size) pairs; setting.ap shows entry 0x94 as the version
CONFIG = "config.bin"
VERSION_ENTRY = 0x94
STOCK_VERSION = b"AGP-M3-V1.0\0"
VERSION_PREFIX = "MDL-"
TEXT = {"mengine.ap": 0x2134, "music.ap": 0x2128, "playlist.ap": 0x2080, "mainmenu.AP": 0x21A0}  # file offset of the size of text.s's bank
TEXT_LEN = 0x2A0
CONVERT = {"mengine.ap": 0x110C31, "music.ap": 0x1102B9, "playlist.ap": 0x110441, "mainmenu.AP": 0x110415}  # of the system call in text.s
TEXT_ENTRIES = (0, 8)  # of consumed and genre in text.s
# {app: (source, {section: (file offset, bytes available)})}
CODE = {
    "mengine.ap": ("mengine.s", {".p00110ba4": (0x2BA4, 100), ".p1a0b1890": (0x5A90, 120), ".p1a171600": (0x7800, 544), ".p1a1718a0": (0x7AA0, 422)}),
    "music.ap": ("settings.s", {".p180216c8": (0x3EC8, 0x138)}),
    "setting.ap": ("settings.s", {".p180216c8": (0x3EC8, 0x138)}),
    "playlist.ap": ("playlist.s", {".p18041004": (0x4004, 32), ".p18041270": (0x4270, 20), ".p180410a4": (0x40A4, 0xDE),
                                  ".p180416b0": (0x46B0, 0x150), ".p18081436": (0x5436, 32), ".p180815e0": (0x55E0, 0x218), ".p1cc10e00": (0x9C00, 0x80)}),
    "btengine.ap": ("btengine.s", {".p0010f314": (0x3314, 32), ".p1e88fa00": (0x5800, 84), ".p1e8efb96": (0x6996, 22)}),
    "bt.ap": ("bt.s", {".p180a15ec": (0x59EC, 0x118)}),
}


def branch(start, end, link=False):
    """Thumb-2 b.w or bl between two offsets, for distances below 16 MB."""
    distance = end - start - 4
    far = (distance >> 23 ^ distance >> 24) & 1, (distance >> 22 ^ distance >> 24) & 1
    return struct.pack("<HH", 0xF000 | (distance < 0) << 10 | distance >> 12 & 0x3FF,
                       (0xF800 if link else 0xB800) ^ far[0] << 13 ^ far[1] << 11 | distance >> 1 & 0x7FF)


# {app: {file offset: (stock bytes, new bytes)}}
DATA = {
    "mengine.ap": {
        0xC731: (b"Unknown Genre", b"Unknown".ljust(13, b"\0")),
        # No text "No Track" in place of the number of tracks that the M4A parser leaves there: bls to b
        0xC660: (b"\x08\xd9", b"\x08\xe0"),
    },
    # The genre packet grows from 20 to 52 bytes of text, and the artist packet moves up behind it.
    # A key number without a meaning goes to the playback engine (REQUEST in mengine.s). Stock drops it.
    "btengine.ap": {0x2E5C: (bytes.fromhex("ff20f0490968087000bf"), bytes.fromhex("4ef22751c0f210010d70")), 0x7392: (b"\x16\x25", b"\x36\x25"), 0x7444: (struct.pack("<I", 0x304EA2), struct.pack("<I", 0x304EC2)),
                    # Module command 0x27 and message 0x331a go to btengine.s.
                    0x2DE0: (b"\x61\x00", b"\xa7\x02"), 0x6848: (b"\x85", b"\xb0"),
                    # A receiver's volume becomes the nearest level. Stock rounds down: adds r2,#64; ubfx r0,r2,#7,#8
                    0x61E0: (bytes.fromhex("d31702eb5363c3f3c710"), bytes.fromhex("4032c2f3c710aff30080"))},
    # Call announce, poll and pair in bt.s, and add it to the size of its bank.
    "bt.ap": {0x5528: (bytes.fromhex("4ff00008"), branch(0x5528, 0x59EC, link=True)), 0x5584: (branch(0x5584, 0x54AE, link=True), branch(0x5584, 0x5A20, link=True)),
              0x592C: (bytes.fromhex("3ff052fe"), branch(0x592C, 0x5A00, link=True)), 0x844: (struct.pack("<I", 0x5EC), struct.pack("<I", 0x704))},
    # Call settings.s in place of the pointer setter, whose work it also does, and add it to the size of its bank.
    "music.ap": {0x3D56: (bytes.fromhex("80f19dd2"), bytes.fromhex("00f0b7f8")), 0x814: (struct.pack("<I", 0x6C8), struct.pack("<I", 0x6F4))},
    "setting.ap": {0x395C: (bytes.fromhex("80f150d4"), bytes.fromhex("00f0b4fa")), 0x814: (struct.pack("<I", 0x61C), struct.pack("<I", 0x6F4))},
    "playlist.ap": {
        # The reader's artist, album and genre may be 58, 58 and 38 bytes long. Call names in playlist.s to shorten them.
        0x4254: (b"\x1c", b"\x3a"), 0x425C: (b"\x54", b"\x96"), 0x4260: (b"\x1c", b"\x3a"), 0x4268: (b"\x70", b"\xd0"), 0x426C: (b"\x1c", b"\x26"),
        0x41B6: (bytes.fromhex("a0b10120"), branch(0x41B6, 0x46B0, link=True)),
        # Add names in playlist.s to the size of its bank.
        0x820: (struct.pack("<I", 0x694), struct.pack("<I", 0x780)),
        # Copy 255 bytes of the record to the library, not 244. The number of the album artist is in the spare bytes at its end.
        0x453C: (b"\xf4\x22", b"\xff\x22"),
        # Call similar in playlist.s after the sorts by album, artist and genre, and add it to the size of its bank.
        0x5020: (bytes.fromhex("00f0acfa"), branch(0x5020, 0x55E0, link=True)), 0x5128: (bytes.fromhex("00f028fa"), branch(0x5128, 0x55E4, link=True)),
        0x526C: (bytes.fromhex("00f086f9"), branch(0x526C, 0x55E8, link=True)), 0x838: (struct.pack("<I", 0x5E0), struct.pack("<I", 0x7F8)),
        # Read the tags of WAV and unknown files too: bge to nop.
        0x41AA: (b"\x20\xda", b"\x00\xbf"),
        # The reader's spare field becomes the disc number.
        0x19D16: (b"TENC", b"TPOS"),
        0x1873F: (b"Unknown Drm", bytes(11)),
        0x19D2F: (b"TEN", b"TPA"),
        # Stock stops after 7 known frames of an ID3v2 tag. Here the album artist or a repeated frame can be one more: cmp #7 to #127
        0x19994: (b"\x07\x2f", b"\x7f\x2f"),
        0x19BBC: (bytes.fromhex("b8f1070f"), bytes.fromhex("b8f17f0f")),
        0x1AC5D: (b"XXXXX", b"DISC\0"),
        0x1AC6F: (b"\x05", b"\x04"),
    },
}


def require(ok, message):
    if not ok:
        raise SystemExit("error: " + message)


def assemble(source, **symbols):
    """{section: bytes}. The code has no absolute references, so it needs no linker."""
    with tempfile.TemporaryDirectory() as tmp:
        obj, binary = str(Path(tmp) / "p.o"), Path(tmp) / "p.bin"

        def run(tool, *args):
            return subprocess.run(["arm-none-eabi-" + tool, *args], check=True, stdout=subprocess.PIPE, text=True).stdout

        run("as", "--fatal-warnings", *("--defsym=%s=%#x" % s for s in symbols.items()), str(SOURCES / source), "-o", obj)
        require("RELOCATION RECORDS" not in run("objdump", "-r", obj), source + " needs a linker")
        out = {}
        for name in re.findall(r"\.p[0-9a-f]{8}\b", run("objdump", "-h", obj)) or [".text"]:
            run("objcopy", "-O", "binary", "-j", name, obj, str(binary))
            out[name] = binary.read_bytes()
        return out


def format_edits(name):
    """{file offset: (stock bytes, new bytes)} that add formats.s and guard.s to one copy of the tag reader, and end its long lines."""
    reader, reader_address, shift, parser, parser_address, size = FORMATS[name]
    code = assemble("formats.s", READER=reader_address, PARSER=parser_address, SHIFT=shift)[".text"]
    require(PARSER_LEN + len(code) <= PARSER_MAX, "formats.s is too large")
    atom_size, mp3, parse = (parser_address + PARSER_LEN + at for at in (0x24, 0x4A, 0x4C))
    last = reader_address + shift + 0x27C  # the call of the ID3v1 parser for MP3 files
    guard = assemble("guard.s", READER=reader_address, SHIFT=shift)[".text"]
    require(READER_LEN + len(guard) <= READER_MAX[name], "guard.s is too large")
    call, read = shift + 0xCC, shift + 0x11A
    return {
        size: (struct.pack("<I", PARSER_LEN), struct.pack("<I", PARSER_LEN + len(code))),
        parser + PARSER_LEN: (bytes(len(code)), code),
        parser + 0xDA: (bytes.fromhex("fff7a0ff"), bytes.fromhex("00f001fa")),  # bl to genre
        reader + shift + 0xA6: (b"\x1f\xda", b"\x00\xbf"),  # do not skip WAV and unknown files: bge to nop
        reader + call: (bytes.fromhex("52f821008047"), branch(call, READER_LEN, link=True) + b"\x00\xbf"),  # r2: parse
        reader + read: (bytes.fromhex("2de9f843"), branch(read, READER_LEN + 0x40)),
        GUARD[name]: (struct.pack("<I", READER_LEN), struct.pack("<I", READER_LEN + len(guard))),
        reader + READER_LEN: (bytes(len(guard)), guard),
        reader + shift + 0x2A4: (struct.pack("<I", reader_address + 0x314), struct.pack("<I", parse | 1)),
        reader + shift + 0x27C: (branch(last, parser_address - 0xE0000 + 0x5E, link=True), branch(last, mp3, link=True)),
        reader + shift + 0x126: (bytes.fromhex("00eb04092646402e00d94026b9f5007f09d2"), assemble("copy.s")[".text"]),
        parser + 0x304: (branch(0x304, 0, link=True), branch(parser_address + 0x304, atom_size, link=True)),
        # An M4A track number has two bytes. Stock reads the first with the two before it, and drops it: ldrh.w r0, [sp, #1]
        parser + 0x1F6: (bytes.fromhex("81480068406800787e490968488400207d49096849680870"), bytes.fromhex("814909684968bdf801000a7810447c4a1268508400200870")),
        # A count that nothing reads follows the reader's 64-byte line buffer. Kept at 0, it ends a longer line there.
        **dict.fromkeys((reader + shift + at for at in (0x50, 0x84, 0x9A)), (b"\x40\x1c", b"\x00\x1c")),
        # A song without an artist is by "Unknown Artist" in M4A files too, not "Unknown Author" as in audiobooks: beq
        READERS[name][0] + 0xB0: (b"\x03\xd0", b"\x0b\xd0"),
        # The FLAC parser looks for the comments in the first 256 MB, not 2 MB: cmp.w r0, #0x200000 to #0x10000000
        OGG[name][0] - 0x400 + 0x134: (bytes.fromhex("b0f5001f"), bytes.fromhex("b0f1805f")),
    }


def id3_edits(name, stock):
    """{file offset: (stock bytes, new bytes)} that add id3v1.s and id3.s to the ID3 parsers."""
    _, reader_address, shift, _, parser_address, _ = FORMATS[name]
    v1, v2, size = ID3[name]
    texts = assemble("id3v1.s", READER=reader_address)[".text"]
    code = assemble("id3.s", READER=reader_address, SHIFT=shift, ID3=parser_address - 0xC0000)[".text"]
    require(ID3_LEN + len(code) <= PARSER_MAX, "id3.s is too large")
    tag, frame, text, skip = (ID3_LEN + at for at in ID3_ENTRIES)
    calls = {
        0x70: bytes.fromhex("50e0"),  # b to start in id3v2_2.s
        0xCA: bytes.fromhex("3546"),  # as at 0x268: uxtb r5, r6 to mov
        0x104: assemble("id3v2_2.s")[".text"],
        **{at: branch(at, skip, link=True) for at in (0x17C, 0x186)},
        0x1E2: branch(0x1E2, frame, link=True) + bytes.fromhex("1de0"),  # and b to 0x224
        0x268: bytes.fromhex("2e46"),  # the size of a text is not one byte: uxtb r6, r5 to mov
        # ldrb r0, [r4, #10]; subs r0, #1; cmp r0, #2; bhi to 0x2f2; bl text; b to 0x3b4
        0x29C: bytes.fromhex("a07a0138022826d8") + branch(0x2A4, text, link=True) + bytes.fromhex("84e0"),
        **{at: branch(at, skip, link=True) for at in (0x31A, 0x3A4, 0x3AE)},
        0x4DA: branch(0x4DA, tag, link=True),
        0x4EA: bytes.fromhex("01e0"),  # text.s does the work of the stock code for a genre number: ble to b
    }
    # Stock takes "Drum&BassClub-House" for one name, so the names after it have the wrong numbers
    at = v1 + GENRES + 2 * (DRUM_AND_BASS + 1)
    club_house = struct.unpack_from("<H", stock, at - 2)[0] + len("Drum&Bass")
    return {
        at: (stock[at:at + 40], struct.pack("<H", club_house) + stock[at:at + 38]),
        v1 + 0xCC: (stock[v1 + 0xCC:v1 + 0x168], texts),
        v1 + 0x17E: (bytes.fromhex("094890f87e00"), bytes.fromhex("204600bf00bf")),  # mov r0, r4
        size: (struct.pack("<I", ID3_LEN), struct.pack("<I", ID3_LEN + len(code))),
        v2 + ID3_LEN: (bytes(len(code)), code),
        **{v2 + at: (stock[v2 + at:v2 + at + len(new)], new) for at, new in calls.items()},
    }


def ape_edits(name, stock):
    """{file offset: (stock bytes, new bytes)} that add ape.s and ape_name.s to the APE parser."""
    _, reader_address, shift, _, parser_address, _ = FORMATS[name]
    bank, size = APE[name]
    symbols = {"READER": reader_address, "SHIFT": shift, "APE": parser_address - 0x80000}
    code, names = (assemble(source, **symbols)[".text"] for source in ("ape.s", "ape_name.s"))
    require(APE_LEN + len(names) <= PARSER_MAX, "ape_name.s is too large")
    return {
        **{bank + start: (stock[bank + start:bank + end], code[start:end]) for start, end in ((0x1D6, 0x282), (0x2B2, 0x336), (0x3C8, 0x3E8))},
        size: (struct.pack("<I", APE_LEN), struct.pack("<I", APE_LEN + len(names))),
        bank + APE_LEN: (bytes(len(names)), names),
        bank + 0x2A8: (branch(0x2A8, 0x16E, link=True), branch(0x2A8, APE_LEN + APE_NAME, link=True)),
        # The album artist can come after the six fields that end the search: cmp r6, #6 to #255
        bank + 0x336: (b"\x06\x2e", b"\xff\x2e"),
        # The size of the file is lost when text.s replaces this bank in memory. Loop without that check, blo to b, and read the
        # start of each item with the reader's function, which ends the parser at the end of the file.
        bank + 0x288: (branch(0x288, 0, link=True), branch(symbols["APE"] + 0x288, reader_address + shift + 0x11A, link=True)),
        bank + 0x35C: (b"\x91\xd3", b"\x91\xe7"),
        # A blank item ends the search before its name is read: cbnz to b
        bank + 0x28E: (b"\x00\xb9", b"\x00\xe0"),
        # Stock takes the character code of a genre's first digit for the number of a genre: cbz to b
        bank + 0x36A: (b"\x98\xb1", b"\x13\xe0"),
    }


def wma_edits(name, stock):
    """{file offset: (stock bytes, new bytes)} that add wma_text.s to the WMA parser, and in playlist.ap wma.s and the name of the disc number."""
    _, reader_address, shift, parser, parser_address, _ = FORMATS[name]
    address, bank = parser_address - 0xA0000, parser - 0x1C00
    texts = assemble("wma_text.s", READER=reader_address, SHIFT=shift, WMA=address)[".text"]
    require(len(texts) <= WMA_TEXT[-1][1], "wma_text.s is too large")
    edits = {bank + start: (stock[bank + start:bank + end], texts[start:end].ljust(end - start, b"\0")) for start, end in WMA_TEXT}
    if name != "playlist.ap":
        return edits
    disc = WMA_DISC_NAME.encode("utf-16-le")
    code = assemble("wma.s", READER=reader_address, SHIFT=shift, WMA=address)[".text"]
    end = WMA_LEN + len(code)
    require(end + len(disc) <= PARSER_MAX, "wma.s is too large")
    return {
        **edits,
        0x202C: (struct.pack("<I", WMA_LEN), struct.pack("<I", end + len(disc))),
        WMA + WMA_LEN: (bytes(len(code) + len(disc)), code + disc),
        WMA + 0xEE: (stock[WMA + 0xEE:WMA + 0xF2], branch(0xEE, WMA_LEN, link=True)),
        WMA + WMA_DISC: (bytes(8), struct.pack("<II", address + end, len(disc))),
    }


def ogg_edits(name, stock):
    """{file offset: (stock bytes, new bytes)} that replace the parsers of Ogg and FLAC comments with ogg.s."""
    reader, reader_address, shift = FORMATS[name][:3]
    offset, address = OGG[name]
    symbols = {"TRACKS": TRACKS} if name == "mengine.ap" else {}
    code = assemble("ogg.s", READER=reader_address, SHIFT=shift, OGG=address, **symbols)[".text"]
    require(len(code) <= OGG_LEN, "ogg.s is too large")
    return {
        offset: (stock[offset:offset + OGG_LEN], code.ljust(OGG_LEN, b"\0")),
        reader + 0x314 + 6 * 4: (struct.pack("<I", address + 0x19C | 1), struct.pack("<I", address | 1)),
        offset - 0x400 + 0x288: (branch(0x288, 0x13E, link=True), branch(address - 0x20000 + 0x288, address + FLAC_ENTRY, link=True)),
    }


def text_edits(name, stock):
    """{file offset: (stock bytes, new bytes)} that replace the UTF-8 converter with text.s."""
    reader, reader_address, shift, parser, parser_address, _ = FORMATS[name]
    guard = assemble("guard.s", READER=reader_address, SHIFT=shift)[".text"]
    bank, address, size = parser + 0xC00, parser_address + 0x40000, TEXT[name]
    code = assemble("text.s", READER=reader_address, SHIFT=shift, TEXT=address, SAVED=reader_address + READER_LEN + len(guard) - 16, CONVERT=CONVERT[name])[".text"]
    require(len(code) <= 0x400, "text.s is too large")
    consumed, genre = (address + at for at in TEXT_ENTRIES)
    call, finish = shift + 0xEC, 0x202C0
    return {
        size: (struct.pack("<I", TEXT_LEN), struct.pack("<I", len(code))),
        bank: (stock[bank:bank + len(code)], code),
        parser + 0x132: (branch(parser_address + 0x132, address + 0xF2, link=True), branch(parser_address + 0x132, consumed, link=True)),
        reader + call: (branch(call, finish, link=True), branch(reader_address + call, genre, link=True)),
    }


def volume_edits(name):
    """{file offset: (stock bytes, new bytes)} that make the volume buttons and the slider start from the receiver's level."""
    button, address, set_volume, slider = VOLUME[name]
    code = assemble("volume.s", START=address, SET_VOLUME=set_volume)[".text"]
    require(len(code) == VOLUME_LEN, "volume.s has the wrong size")
    stock = bytes.fromhex("70b505460b480068447c012d07d109480068007ca04206dd601cc4b203e0002c01dd601ec4b20348006844742046")
    return {
        button: (stock + branch(address + len(stock), set_volume, link=True) + b"\x70\xbd", code),
        # The slider's arguments are the addresses of the level (r0) and the limit (r1), and 0 (r2).
        slider: (bytes.fromhex("0022da480168103100681130"), branch(SLIDER, address + TAKE_OVER, link=True) + bytes.fromhex("1031481c002200bf")),
    }


def patch(name, stock):
    """The patched app; the caller has checked the hash of the stock one."""
    out = bytearray(stock)

    def put(offset, new, room):
        require(len(new) <= room, "%s: code at %#x is too large" % (name, offset))
        out[offset:offset + len(new)] = new

    def replace(offset, old, new):
        require(stock[offset:offset + len(old)] == old, "unexpected bytes at %#x" % offset)
        put(offset, new, len(old))

    if name in READERS:
        title, genre = READERS[name]
        put(title, assemble("title.s")[".text"], TITLE_LEN)
        replace(genre, b"XXX", b"TCO")
        for offset, (old, new) in {**format_edits(name), **ogg_edits(name, stock), **id3_edits(name, stock), **ape_edits(name, stock), **wma_edits(name, stock), **text_edits(name, stock)}.items():
            replace(offset, old, new)
    if name in VOLUME:
        for offset, (old, new) in volume_edits(name).items():
            replace(offset, old, new)
    if name in CODE:
        source, places = CODE[name]
        for section, code in assemble(source).items():
            put(places[section][0], code, places[section][1])
    for offset, (old, new) in DATA.get(name, {}).items():
        replace(offset, old, new)
    return bytes(out)


def stock_apps(fw):
    """{app: bytes} from a stock .fw, with every hash checked."""
    require(fw[:16] == fwu.FWU_SIG, "not a firmware package")
    plain, _, _ = fwu.decrypt_body(fw, fwu.get_key(fw)[0])
    files = dict(repack.FirmwareDB(plain).files("FWIM"))
    for name, digest in APPS.items():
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
    require(not args.outdir.exists(), "%s exists" % args.outdir)
    apps = args.outdir / "apps"
    stock = stock_apps(args.fw.read_bytes())
    lfi = args.from_device.read_bytes()
    check_device(lfi, stock)
    config = patch_version(dict(repack.lfi_device_files(lfi))[CONFIG.upper()], args.version)
    apps.mkdir(parents=True)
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
