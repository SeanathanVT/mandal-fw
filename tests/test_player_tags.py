"""Run the player's own tag reader and library scan, stock and patched, in an ARM emulator.

Needs the user-supplied firmware/m3pl-20250704.fw, the arm-none-eabi binutils
and `pip install unicorn`; skipped without them.
"""

import itertools
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import player_patch as pp

try:
    from unicorn import (
        UC_ARCH_ARM,
        UC_HOOK_BLOCK,
        UC_HOOK_INTR,
        UC_MODE_MCLASS,
        UC_MODE_THUMB,
        Uc,
        UcError,
    )
    from unicorn.arm_const import (
        UC_ARM_REG_LR,
        UC_ARM_REG_PC,
        UC_ARM_REG_R0,
        UC_ARM_REG_R4,
        UC_ARM_REG_SP,
    )
except ImportError:
    Uc = None

STOCK = pp.ROOT / "firmware" / "m3pl-20250704.fw"
READY = Uc and shutil.which("arm-none-eabi-as") and STOCK.exists()
STOP, STACK = 0x13F000, 0x207F00
FIELDS, BUFFERS, SIZES = 0x208000, 0x208100, (92, 52, 52, 20, 0, 8)
# {app: address of the tag reader}
READERS = {"mengine.ap": 0x1D091E00, "music.ap": 0x1C0E2000, "playlist.ap": 0x1C02204C, "mainmenu.AP": 0x1C102000}
AAC, M4A, APE, FLAC, MP3, OGG, WMA, WAV = 1, 2, 3, 4, 5, 6, 7, 8  # files named .m4a have the kind 1, and 2 is for audiobooks
TAGS = {"title": "Stupid Little Things", "artist": "Mi6", "album": "Alcoholiday", "track": "3/12"}
AUDIO = b"\xff\xfb\x90\x00" + bytes(413)


def setUpModule():
    global STOCK_APPS, PATCHED_APPS
    if READY:
        STOCK_APPS = pp.stock_apps(STOCK.read_bytes())
        PATCHED_APPS = {name: pp.patch(name, data) for name, data in STOCK_APPS.items()}


# ---------------------------------------------------------------- tagged files


def synchsafe(n):
    return bytes(n >> s & 127 for s in (21, 14, 7, 0))


def id3(version, encoding, tags):
    ids = {"title": "TT2 TIT2", "artist": "TP1 TPE1", "album": "TAL TALB", "track": "TRK TRCK", "disc": "TPA TPOS", "genre": "TCO TCON", "owner": "TP2 TPE2"}
    codec = ("cp1252", "utf-16", "utf-16-be", "utf-8")[encoding]  # Windows programs write that for Latin-1
    body = b""
    for key, text in tags.items():
        data = bytes([encoding]) + text.encode(codec)
        name = ids[key].split()[version > 2].encode()
        size = synchsafe(len(data)) if version == 4 else struct.pack(">I", len(data))
        body += name + (size[1:] if version == 2 else size + b"\0\0") + data
    body += bytes(64)
    return b"ID3" + bytes([version, 0, 0]) + synchsafe(len(body)) + body + AUDIO * 20


def id3_frames(version, tags, encode, flags=0, before=b"", extended=b"", tag_flags=0, whole=lambda data: data):
    """An ID3v2.3 or v2.4 tag. encode: text to the content of a frame."""
    ids = {"title": b"TIT2", "artist": b"TPE1", "album": b"TALB", "genre": b"TCON", "track": b"TRCK"}
    frames = [(b"APIC", before)] * bool(before) + [(ids[k], encode(v)) for k, v in tags.items()]
    size = synchsafe if version == 4 else struct.Struct(">I").pack
    body = whole(extended + b"".join(name + size(len(data)) + bytes([0, flags]) + data for name, data in frames)) + bytes(64)
    return b"ID3" + bytes([version, 0, tag_flags]) + synchsafe(len(body)) + body + AUDIO * 20


def unsynchronise(data):
    return re.sub(rb"\xff(?=[\0\xe0-\xff])", b"\xff\0", data)


def id3v1(tags):
    text = b"".join(tags[k].encode("latin1")[:30].ljust(30, b"\0") for k in ("title", "artist", "album"))
    return AUDIO * 20 + b"TAG" + text + b"2010" + bytes(29) + bytes([int(tags["track"].split("/")[0]), 43])


def comments(tags):
    names = {"track": "TRACKNUMBER", "disc": "DISCNUMBER", "owner": "ALBUMARTIST", "total": "TRACKTOTAL"}
    lines = [("%s=%s" % (names.get(k, k), v.split("/")[0] if k in ("track", "disc") else v)).encode() for k, v in tags.items()]
    return struct.pack("<I4sI", 4, b"test", len(lines)) + b"".join(struct.pack("<I", len(x)) + x for x in lines)


def flac(tags):
    c = comments(tags)
    return b"fLaC\0\0\0\x22" + bytes(34) + b"\x84" + struct.pack(">I", len(c))[1:] + c + bytes(2000)


def ogg(tags, segments=255):
    """segments: in one page, 255 at most. Longer comments go on in the next page."""
    def packet(data):
        lacing = bytes([255] * (len(data) // 255) + [len(data) % 255])
        for at in range(0, len(lacing), segments):
            part = lacing[at:at + segments]
            head = struct.pack("<4sBBQIII", b"OggS", 0, at > 0, 0, 1, at, 0)
            yield head + bytes([len(part)]) + part + data[at * 255:][:sum(part)]

    return b"".join(part for data in (b"\x01vorbis" + bytes(23), b"\x03vorbis" + comments(tags) + b"\x01", bytes(200)) for part in packet(data))


def ape(tags, audio=b"MAC " + bytes(3000), owner="Album Artist"):
    items = b"".join(struct.pack("<II", len(v.encode()), 0) + (k.capitalize() if k != "owner" else owner).encode() + b"\0" + v.encode()
                     for k, v in tags.items())

    def block(flags):
        return b"APETAGEX" + struct.pack("<IIII", 2000, len(items) + 32, len(tags), flags) + bytes(8)

    return audio + block(0xA0000000) + items + block(0x80000000)


def mp4(tags):
    def atom(name, data):
        return struct.pack(">I", len(data) + 8) + name + data

    names = {"title": b"\xa9nam", "artist": b"\xa9ART", "album": b"\xa9alb", "owner": b"aART"}
    items = b"".join(atom(names[k], atom(b"data", struct.pack(">II", 1, 0) + v.encode())) for k, v in tags.items() if k in names)
    if "track" in tags:
        number, total = (int(x) for x in (tags["track"] + "/0").split("/")[:2])
        items += atom(b"trkn", atom(b"data", struct.pack(">II4H", 0, 0, 0, number, total, 0)))
    if "disc" in tags:
        items += atom(b"disk", atom(b"data", struct.pack(">II3H", 0, 0, 0, int(tags["disc"].split("/")[0]), 12)))
    if "genre" in tags:
        kind, name, data = (0, b"gnre", b"\0" + bytes([tags["genre"]])) if isinstance(tags["genre"], int) else (1, b"\xa9gen", tags["genre"].encode())
        items += atom(name, atom(b"data", struct.pack(">II", kind, 0) + data))
    meta = atom(b"meta", bytes(4) + atom(b"hdlr", bytes(8) + b"mdirappl" + bytes(9)) + atom(b"ilst", items))
    return atom(b"ftyp", b"M4A " + bytes(12)) + atom(b"moov", atom(b"mvhd", bytes(100)) + atom(b"udta", meta)) + atom(b"mdat", bytes(2000))


def riff(*chunks):
    body = b"".join(name + struct.pack("<I", len(data)) + data + bytes(len(data) & 1) for name, data in chunks)
    return b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body


WAV_FORMAT = (b"fmt ", struct.pack("<HHIIHH", 1, 2, 44100, 176400, 4, 16))
WAV_AUDIO = (b"data", bytes(range(256)) * 40)


def info_list(tags):
    names = {"title": b"INAM", "artist": b"IART", "album": b"IPRD", "genre": b"IGNR", "track": b"ITRK"}
    texts = [(names[k], v.encode("cp1252") + b"\0") for k, v in tags.items()]
    return b"LIST", b"INFO" + riff(*texts)[12:]


def id3_chunk(version, encoding, tags):
    return b"id3 ", id3(version, encoding, tags)[:-len(AUDIO) * 20]


def wma(tags, notice="", number=False):
    """notice: the copyright. number: store the track number as one, not as text."""
    def text(s):
        return (s + "\0").encode("utf-16-le")

    def obj(guid, data):
        return bytes.fromhex(guid) + struct.pack("<Q", len(data) + 24) + data

    title, artist, notice = text(tags["title"]), text(tags.get("artist", "")), text(notice)
    names = {"album": "WM/AlbumTitle", "genre": "WM/Genre", "track": "WM/TrackNumber", "disc": "WM/PartOfSet", "owner": "WM/AlbumArtist"}
    extra = [(names[k], 3, struct.pack("<I", int(v))) if k == "track" and number else (names[k], 0, text(v)) for k, v in tags.items() if k in names]
    count = len(extra)
    extra = b"".join(struct.pack("<H", len(text(n))) + text(n) + struct.pack("<HH", kind, len(v)) + v for n, kind, v in extra)
    body = obj("a1dcab8c47a9cf118ee400c00c205365", bytes(80))
    body += obj("3326b2758e66cf11a6d900aa0062ce6c", struct.pack("<5H", len(title), len(artist), len(notice), 0, 0) + title + artist + notice)
    body += obj("40a4d0d207e3d21197f000a0c95ea850", struct.pack("<H", count) + extra)
    return bytes.fromhex("3026b2758e66cf11a6d900aa0062ce6c") + struct.pack("<QIH", len(body) + 30, 3, 0x201) + body + bytes(2000)


def decode(raw):
    if raw[:2] == b"\xff\xfe":
        return raw[2:len(raw) // 2 * 2].decode("utf-16-le").split("\0")[0]
    return raw.split(b"\0")[0].decode("cp1252", "replace")


# ---------------------------------------------------------------- emulator


class Player:
    """One app, with only the system calls and the storage helpers replaced."""

    def __init__(self, app, image):
        self.app, self.image, self.name, self.data, self.pos = app, image, "", b"", 0
        self.code_page = "cp1252"
        self.hooks, self.loaded = {}, {}
        uc = self.uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        code, code_len, code_at, data, data_len, data_at = struct.unpack_from("<6I", image, 8)
        # Overlay tables: {file offset, address, size}. The high address bits are a bank number.
        self.banks = [(code_at, code, code_len)]
        for o in range(0x800, 0x2800, 4):
            offset, address, size = struct.unpack_from("<3I", image, o)
            if 0x2800 < offset < len(image) and offset % 512 == 0 and 0x10 <= address >> 24 < 0x20 and 0 < size <= 0x800:
                self.banks.append((address, offset, size))
        pages = {page for at, _, size in self.banks for page in range(at & ~0xFFF, at + size, 0x1000)}
        for start, size in ((0x100000, 0x40000), (0x200000, 0x10000), (0x8C0000, 0x40000)):
            uc.mem_map(start, size)
        for page in pages:
            if not 0x100000 <= page < 0x140000:
                uc.mem_map(page, 0x1000)
        for at, offset, size in [*self.banks, (data_at, data, data_len)]:
            uc.mem_write(at, image[offset:offset + size])
        uc.hook_add(UC_HOOK_BLOCK, self._block)
        uc.hook_add(UC_HOOK_INTR, self._system_call)

    def u16(self, address, count=1):
        values = struct.unpack("<%dH" % count, self.uc.mem_read(address, 2 * count))
        return values if count > 1 else values[0]

    def args(self):
        return [self.uc.reg_read(UC_ARM_REG_R0 + i) for i in range(4)]

    def ret(self, value=0):
        self.uc.reg_write(UC_ARM_REG_R0, value & 0xFFFFFFFF)
        self.uc.reg_write(UC_ARM_REG_PC, self.uc.reg_read(UC_ARM_REG_LR) | 1)

    def call(self, address, *args):
        for i, value in enumerate(args):
            self.uc.reg_write(UC_ARM_REG_R0 + i, value)
        self.uc.reg_write(UC_ARM_REG_SP, STACK)
        self.uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        self.uc.emu_start(address | 1, STOP, count=100_000_000)
        assert self.uc.reg_read(UC_ARM_REG_PC) & ~1 == STOP, "%s stopped at %#x" % (self.app, self.uc.reg_read(UC_ARM_REG_PC))

    def _block(self, uc, address, size, _):
        """Banks that share memory are read from flash again on each switch, which clears their variables."""
        if address in self.hooks:
            self.hooks[address]()
            return
        for at, offset, length in self.banks:
            if at <= address < at + length and at >= 0x10000000:
                if self.loaded.get(at & 0x1FFFF) != at:
                    self.loaded[at & 0x1FFFF] = at
                    uc.mem_write(at, self.image[offset:offset + length])
                return

    def _system_call(self, uc, _number, _):
        number = uc.mem_read(uc.reg_read(UC_ARM_REG_PC) - 2, 1)[0]
        a, b, c, d = self.args()
        if number == 0x10 and d == 0:
            uc.mem_write(a, bytes(uc.mem_read(b, c)))
            self.ret(a)
        elif number == 0x10 and d == 1:
            uc.mem_write(a, bytes([b & 255]) * c)
            self.ret(a)
        elif number == 0x10 and d in (2, 5):
            x, y = uc.mem_read(a, c), uc.mem_read(b, c)
            self.ret(next((i - j for i, j in zip(x, y) if i != j), 0))
        elif number == 0x11:
            self._file_system(struct.unpack("<I", uc.mem_read(uc.reg_read(UC_ARM_REG_SP), 4))[0], b, c)
        elif number == 6 and d == 0x1A:  # UTF-16 to the code page of the menu language
            text = bytes(uc.mem_read(a, b // 2 * 2)).decode("utf-16-le", "replace").split("\0")[0]
            uc.mem_write(a, text.encode(self.code_page, "replace") + b"\0")
            self.ret(1)
        elif number == 6 and d == 0x1B:  # and back
            text = bytes(uc.mem_read(b, c)).split(b"\0")[0]
            if self.code_page == "gbk":  # a byte of 0x80 or more takes the next one with it, also 0x80, which is a letter of its own
                text = "".join("\u20ac" if x[0] == 0x80 else x.decode("gbk", "replace")[0] for x in re.findall(rb"[\x80-\xff].?|.", text, re.DOTALL))
            else:
                text = text.decode(self.code_page, "replace")
            uc.mem_write(a, text.encode("utf-16-le") + b"\0\0")
            self.ret(1)
        elif number == 0x10 and d == 0xB:  # debug print
            self.ret()
        elif number == 0x42:
            self._decoder(b, c)
        else:
            raise AssertionError("system call %#x, function %#x" % (number, d))

    def _decoder(self, command, argument):
        if command == 0x1C:
            self.uc.mem_write(argument, struct.pack("<4I", self.status, 0, self.status_2, self.elapsed))
        else:
            data = bytes(self.uc.mem_read(argument, 12)) if 0x200000 <= argument < 0x210000 else argument
            self.log.append((command, data))
        self.ret()

    def _file_system(self, function, b, c):
        if function == 2:  # file name, as UTF-16 with a byte-order mark
            self.uc.mem_write(b, b"\xff\xfe" + self.name[:c - 2].encode("utf-16-le") + b"\0\0")
        elif function == 9:
            self.uc.mem_write(b, struct.pack("<I", len(self.data)))
        elif function == 0xB:  # as fat32n.drv does it: a seek outside the file fails and changes nothing
            target = (0, self.pos, len(self.data))[c] + b - (b >> 31 << 32)
            if not 0 <= target <= len(self.data):
                self.ret(0)
                return
            self.pos = target
        elif function == 0xD:  # a read stops at the end of the file and leaves the rest of the buffer
            chunk = self.data[self.pos:self.pos + c]
            self.uc.mem_write(b, bytes(chunk))
            self.pos += len(chunk)
            self.ret(len(chunk))
            return
        else:
            assert function in (1, 3, 5, 7), function
        self.ret(function != 1)

    def read_tags(self, name, data, kind):
        self.name, self.data, self.pos = name, data, 0
        for i, size in enumerate(SIZES):
            self.uc.mem_write(FIELDS + 4 * i, struct.pack("<I", BUFFERS + 0x100 * i if size else 0))
            self.uc.mem_write(FIELDS + 0x18 + i, bytes([size]))
        self.call(READERS[self.app], FIELDS, 0, kind)
        return [decode(bytes(self.uc.mem_read(BUFFERS + 0x100 * i, max(size, 2)))) for i, size in enumerate(SIZES)]

    def scan(self, files):
        """(records, album order, album number per song) for (name, extension, data) files."""
        library, queue = bytearray(512), iter(files)  # the header comes first
        self.uc.mem_write(0x200092, struct.pack("<H", 1))
        self.uc.mem_write(0x2000A0, struct.pack("<H", 1))

        def next_file():
            entry = next(queue, None)
            if entry:
                self.name, extension, self.data = entry
                self.pos = 0
                self.uc.mem_write(self.args()[0], extension.encode()[:3].ljust(4, b"\0"))
            self.ret(entry is not None)

        def write_sectors():
            address, length, *_ = self.args()
            count = (length + 511) // 512
            assert self.data is not library or self.pos == len(library), "the library is written at %#x" % self.pos
            library.extend(self.uc.mem_read(address, count * 512))
            if self.data is library:
                self.pos = len(library)
            self.uc.mem_write(0x200092, struct.pack("<H", self.u16(0x200092) + count))
            self.ret(1)

        def copy_sectors():
            to, source, length, _ = self.args()
            self.uc.mem_write(to, bytes(self.uc.mem_read(source, (length + 511) // 512 * 512)))
            self.ret(1)

        self.hooks = {0x110220: self.ret, 0x110628: next_file, 0x1102AC: write_sectors,
                      0x110720: copy_sectors, 0x110740: copy_sectors}
        for step in (0x18021398, 0x18021400, 0x18041234):  # clear, set up, read files
            self.call(step)
        self.data, self.pos = library, len(library)
        self.call(0x180813D4)  # sort

        def index(table):
            return struct.unpack_from("<%dH" % len(files), library, 512 * self.u16(table))

        # Song order and group number of each song, by album, artist and genre
        self.lists = {field: (index(0x200260 + at), index(0x200278 + at)) for field, at in (("album", 2), ("artist", 4), ("genre", 6))}
        records = [bytes(library[512 + 256 * i:768 + 256 * i]) for i in range(len(files))]
        return records, *self.lists["album"]


@unittest.skipUnless(READY, "needs firmware/m3pl-20250704.fw, arm-none-eabi binutils and unicorn")
class TestTitle(unittest.TestCase):
    FILES = [
        (id3(2, 0, TAGS), MP3), (id3(2, 1, TAGS), MP3), (id3(3, 0, TAGS), MP3), (id3(3, 1, TAGS), MP3),
        (id3(4, 3, TAGS), MP3), (id3v1(TAGS), MP3), (flac(TAGS), FLAC), (ogg(TAGS), OGG), (ape(TAGS), APE),
        (mp4(TAGS), M4A), (mp4(TAGS), AAC), (wma(TAGS), WMA),
    ]

    def test_stock_replaces_the_title_with_the_file_name(self):
        for app in READERS:
            for data, kind in self.FILES:
                with self.subTest(app=app, kind=kind):
                    fields = Player(app, STOCK_APPS[app]).read_tags("103 - Song.mp3", data, kind)
                    self.assertEqual(fields[:3], ["103 - Song.mp3", "Mi6", "Alcoholiday"])

    def test_patched_keeps_the_title_in_every_app_and_format(self):
        for app in READERS:
            for data, kind in self.FILES:
                with self.subTest(app=app, kind=kind):
                    fields = Player(app, PATCHED_APPS[app]).read_tags("103 - Song.mp3", data, kind)
                    self.assertEqual(fields[:3], ["Stupid Little Things", "Mi6", "Alcoholiday"])

    def test_one_character_utf8_text(self):
        """Stock writes to address 1 here, which the emulator reports as an error."""
        for app in READERS:
            for tags in (dict(TAGS, track="2"), dict(TAGS, title="7")):
                with self.subTest(app=app, tags=tags):
                    with self.assertRaises(UcError):
                        Player(app, STOCK_APPS[app]).read_tags("Song.mp3", id3(4, 3, tags), MP3)
                    fields = Player(app, PATCHED_APPS[app]).read_tags("Song.mp3", id3(4, 3, tags), MP3)
                    self.assertEqual(fields[:3], [tags["title"], "Mi6", "Alcoholiday"])
                    self.assertEqual(fields[5][:1], tags["track"][0])

    def test_file_name_without_a_title(self):
        blank = id3(3, 1, dict(TAGS, title="   "))
        for app in READERS:
            for data, kind in ((AUDIO * 20, MP3), (blank, MP3), (id3(3, 1, TAGS), WAV)):
                with self.subTest(app=app, kind=kind):
                    self.assertEqual(Player(app, PATCHED_APPS[app]).read_tags("Song.mp3", data, kind)[0], "Song.mp3")


@unittest.skipUnless(READY, "needs firmware/m3pl-20250704.fw, arm-none-eabi binutils and unicorn")
class TestFormats(unittest.TestCase):
    """What the stock reader cannot read, in all four apps."""

    TAGS = dict(TAGS, genre="Trip Hop")
    WANT = ["Stupid Little Things", "Mi6", "Alcoholiday", "Trip Hop"]

    def read(self, data, kind, name="Song.wav"):
        """The texts and the track number from the patched apps. They must agree."""
        fields = [Player(app, PATCHED_APPS[app]).read_tags(name, data, kind) for app in READERS]
        for other in fields[1:]:
            self.assertEqual(other[:3] + other[4:], fields[0][:3] + fields[0][4:])
            self.assertEqual(other[3].replace("Unknown Genre", "Unknown"), fields[0][3])
        return fields[0]

    def test_long_titles_end_cleanly(self):
        for make, kind in ((flac, FLAC), (ogg, OGG), (ape, APE), (mp4, AAC)):
            for text, size in (("x", 91), ("é", 91), ("日", 44)):
                self.assertEqual(self.read(make({"title": text * 120}), kind)[0], text * size, kind)

    def test_wav(self):
        tags = self.TAGS
        for chunks in ((WAV_FORMAT, info_list(tags), WAV_AUDIO), (WAV_FORMAT, WAV_AUDIO, info_list(tags)),
                       (WAV_FORMAT, WAV_AUDIO, id3_chunk(2, 0, tags)), (WAV_FORMAT, id3_chunk(3, 1, tags), WAV_AUDIO),
                       (WAV_FORMAT, WAV_AUDIO, id3_chunk(4, 3, tags)), (WAV_FORMAT, info_list({"title": tags["title"]}), WAV_AUDIO, id3_chunk(3, 0, tags))):
            with self.subTest(chunks=[name for name, _ in chunks]):
                fields = self.read(riff(*chunks), WAV)
                self.assertEqual((fields[:4], fields[5][:2]), (self.WANT, "3/"))

    def test_other_track_name_in_a_wav(self):
        name, data = info_list(self.TAGS)
        fields = self.read(riff(WAV_FORMAT, (name, data.replace(b"ITRK", b"IPRT")), WAV_AUDIO), WAV)
        self.assertEqual((fields[:4], fields[5][:2]), (self.WANT, "3/"))

    def test_id3_ends_with_its_chunk(self):
        """The tag claims to be longer than the chunk, and another title follows."""
        def tag(tags):
            return id3(3, 0, tags)[10:-len(AUDIO) * 20 - 64]

        body = tag({"artist": "Mi6"})
        song = riff(WAV_FORMAT, (b"id3 ", b"ID3\3\0\0" + synchsafe(4000) + body)) + tag({"title": "Wrong"}) + bytes(4000)
        self.assertEqual(self.read(song, WAV)[:2], ["Song.wav", "Mi6"])

    def test_wav_texts_fit_their_fields(self):
        fields = self.read(riff(WAV_FORMAT, info_list(dict.fromkeys(("title", "artist", "album", "genre", "track"), "x" * 201)), WAV_AUDIO), WAV)
        self.assertEqual([len(text) for text in fields], [91, 51, 51, 19, 0, 7])

    def test_empty_text_in_a_wav(self):
        chunk = (b"LIST", b"INFO" + riff((b"INAM", b""), (b"IART", b"\0"), (b"IPRD", b"Post"))[12:])
        self.assertEqual(self.read(riff(chunk, WAV_AUDIO), WAV)[:3], ["Song.wav", "Unknown Artist", "Post"])

    def test_wav_without_usable_tags(self):
        whole = riff(WAV_FORMAT, WAV_AUDIO)
        endless = b"\xff\xff\xff\x7f"
        for data in (whole, b"", bytes(3000), b"RIFF" + bytes(4) + b"AVI " + bytes(3000), whole[:36] + b"data" + b"\xff" * 4 + bytes(500),
                     whole + b"LIST" + endless + b"INFO", whole + b"LIST" + endless + b"INFOIXXX\0\0\0\0", whole + b"id3 " + endless + b"ID3",
                     whole + b"LIST\4\0\0\0INFO", riff(WAV_FORMAT, (b"LIST", b"adtl" + bytes(40)))):
            with self.subTest(size=len(data), tail=data[-16:]):
                self.assertEqual(self.read(data, WAV), ["Song.wav", "Unknown Artist", "Unknown Album", "Unknown", "", ""])

    def test_wav_cut_off_at_every_byte(self):
        """Each must end, and leave whole or shortened texts."""
        player = Player("mengine.ap", PATCHED_APPS["mengine.ap"])
        for chunk in (info_list(self.TAGS), id3_chunk(3, 0, self.TAGS)):
            data = riff(WAV_FORMAT, chunk)
            for size in range(12, len(data)):
                title, artist = player.read_tags("Song.wav", data[:size], WAV)[:2]
                self.assertTrue(title == "Song.wav" or self.WANT[0].startswith(title), (size, title))
                self.assertTrue(artist == "Unknown Artist" or "Mi6".startswith(artist), (size, artist))

    def test_damaged_files_end(self):
        """The stock parsers loop forever on all but "in a long atom". A song still downloading ends early, too."""
        def atom(name, data):
            return struct.pack(">I", len(data) + 8) + name + data

        blank = ["Song.wav", "Unknown Author", "Unknown Album", "Unknown", "", ""]
        whole = mp4(self.TAGS)
        moov = whole.index(b"moov") - 4
        audio = b"".join(struct.pack(">I", i * 2654435761 % 2**32) for i in range(5000))
        for name, data in (("in the audio", whole[:moov] + struct.pack(">I", 10**6) + b"mdat" + audio),
                           ("in a long atom", whole[:moov] + atom(b"moov", atom(b"trak", bytes(9000)))[:3000]),
                           ("size 0", whole[:moov] + atom(b"moov", atom(b"mvhd", b"") + bytes(4) + b"trak" + bytes(500)))):
            with self.subTest(name):
                self.assertEqual(self.read(data, M4A), blank)
        song = flac(self.TAGS)
        picture = song[:42] + b"\6" + struct.pack(">I", 200000)[1:] + bytes(200000) + song[42:]
        self.assertEqual(self.read(picture, FLAC)[:4], self.WANT)
        self.assertEqual(self.read(picture[:9000], FLAC)[0], "Song.wav")

    def test_cut_file_keeps_accents(self):
        song = ogg({"title": "Jóga", "artist": "Björk", "comment": "x" * 200})
        self.assertEqual(self.read(song[:song.index(b"x" * 200) + 100], OGG)[:2], ["Jóga", "Björk"])

    def test_long_comments_do_not_hide_tags(self):
        """An embedded picture of 1.5 MB behind the texts."""
        tags = comments(self.TAGS)
        picture = b"METADATA_BLOCK_PICTURE=" + b"QUJD" * 500000
        block = tags[:8] + struct.pack("<I", len(self.TAGS) + 1) + tags[12:] + struct.pack("<I", len(picture)) + picture
        song = b"fLaC\0\0\0\x22" + bytes(34) + b"\x84" + struct.pack(">I", len(block))[1:] + block + bytes(2000)
        self.assertEqual(self.read(song, FLAC)[:4], self.WANT)

    def test_tags_behind_long_lyrics(self):
        """The comment ends in each part of the reader's 512-byte sector, and up to ten sectors on."""
        for make, kind in ((flac, FLAC), (ogg, OGG)):
            for pad in range(0, 512, 64):
                for size in (500, 700, 900, 1020, 5000):
                    with self.subTest(kind=kind, pad=pad, size=size):
                        song = make({"comment": "x" * pad, "lyrics": "x" * size, **self.TAGS})
                        self.assertEqual(self.read(song, kind)[:4], self.WANT)

    def test_id3v1_fields_end_at_their_last_letter(self):
        """Each field has 30 bytes, filled with zeros or spaces, and may have no end mark."""
        for text, want in (("x" * 30, "x" * 30), ("a b".ljust(30), "a b"), ("a b\0" + " " * 26, "a b"), ("a b\0junk", "a b")):
            fields = self.read(id3v1({**dict.fromkeys(("title", "artist", "album"), text), "track": "3"}), MP3)
            self.assertEqual(fields[:3], [want] * 3)
        self.assertEqual(self.read(id3v1({"title": " " * 30, "artist": "", "album": "", "track": "3"}), MP3)[0], "Song.wav")

    def test_a_long_id3v1_comment_is_no_track_number(self):
        song = id3v1({**dict.fromkeys(("title", "artist", "album"), "x"), "track": "3"})
        for comment, track in ((b"c" * 30, 255), (b" " * 30, 255), (bytes(29) + b"\3", 3)):
            records = Player("playlist.ap", PATCHED_APPS["playlist.ap"]).scan([("x", "MP3", song[:-31] + comment + song[-1:])])[0]
            self.assertEqual(records[0][0x9A], track)

    def test_other_forms_of_id3v2(self):
        def text(encoding, codec, start=b"", change=lambda data: data, length=False):
            def encode(value):
                data = bytes([encoding]) + start + value.encode(codec)
                return synchsafe(len(data)) * length + change(data)
            return encode

        def swapped(value):
            return b"\1\xfe\xff" + value.encode("utf-16-be")

        picture = b"\0image/jpeg\0\3\0" + b"\xff\xd8\xff\xe0\xff\0" * 500
        plain, utf16 = text(0, "latin1"), text(1, "utf-16-le", b"\xff\xfe")
        extended_3, extended_4 = struct.pack(">IHI", 6, 0, 0), synchsafe(6) + b"\1\0"
        latin = {**self.TAGS, "track": "3"}
        wide = {"title": "ÿ Ａ 日本 ÿÿ", "artist": "Кино", "album": "Ａÿ", "genre": "Trip Hop", "track": "3"}
        for name, tags, song in (
                ("big-endian", wide, (3, wide, swapped)),
                ("UTF-16BE", wide, (4, wide, text(2, "utf-16-be"))),
                ("extended header", latin, (3, latin, plain, 0, b"", extended_3, 0x40)),
                ("extended header", latin, (4, latin, plain, 0, b"", extended_4, 0x40)),
                ("length", latin, (4, latin, text(0, "latin1", length=True), 1)),
                ("length", wide, (4, wide, text(3, "utf-8", length=True), 1)),
                ("length and group", wide, (4, wide, lambda v: b"g" + text(1, "utf-16-le", b"\xff\xfe", length=True)(v), 0x41)),
                ("unsynchronised", wide, (3, wide, utf16, 0, b"", b"", 0x80, unsynchronise)),
                ("unsynchronised after a picture", wide, (3, wide, utf16, 0, picture, b"", 0x80, unsynchronise)),
                ("unsynchronised", wide, (4, wide, text(1, "utf-16-le", b"\xff\xfe", unsynchronise, True), 3, b"", b"", 0x80)),
                ("unsynchronised, only in the frames", wide, (4, wide, text(1, "utf-16-le", b"\xff\xfe", unsynchronise), 2)),
                ("UTF-16", wide, (3, wide, utf16)), ("UTF-16", wide, (4, wide, utf16))):
            data = id3_frames(*song)
            for kind, song in ((MP3, data), (WAV, riff(WAV_FORMAT, (b"id3 ", data[:-len(AUDIO) * 20]), WAV_AUDIO))):
                with self.subTest(name, version=data[3], kind=kind):
                    fields = self.read(song, kind)
                    self.assertEqual((fields[:4], fields[5][:1]), ([tags[k] for k in ("title", "artist", "album", "genre")], "3"))

    def test_other_forms_of_id3v2_2(self):
        ids = {"title": b"TT2", "artist": b"TP1", "album": b"TAL", "genre": b"TCO", "track": b"TRK"}
        wide = {"title": "ÿ Ａ 日本 ÿÿ", "artist": "Кино", "album": "Ａÿ", "genre": "Trip Hop", "track": "3"}
        picture = b"\0JPG\3\0" + b"\xff\xd8\xff\xe0\xff\0" * 500
        for name, codec, mark, flags, whole in (("big-endian", "utf-16-be", b"\xfe\xff", 0, bytes), ("little-endian", "utf-16-le", b"\xff\xfe", 0, bytes),
                                                ("unsynchronised", "utf-16-le", b"\xff\xfe", 0x80, unsynchronise)):
            frames = [(b"PIC", picture)] + [(ids[k], b"\1" + mark + v.encode(codec)) for k, v in wide.items()]
            body = whole(b"".join(key + struct.pack(">I", len(data))[1:] + data for key, data in frames)) + bytes(64)
            tag = b"ID3\2\0" + bytes([flags]) + synchsafe(len(body)) + body
            for kind, song in ((MP3, tag + AUDIO * 20), (WAV, riff(WAV_FORMAT, (b"id3 ", tag), WAV_AUDIO))):
                with self.subTest(name, kind=kind):
                    fields = self.read(song, kind)
                    self.assertEqual((fields[:4], fields[5][:1]), ([wide[k] for k in ("title", "artist", "album", "genre")], "3"))
                    for cut in range(3100, len(tag) - 64, 9) if kind == MP3 else ():
                        self.assertIn(Player("playlist.ap", PATCHED_APPS["playlist.ap"]).read_tags("x", song[:cut], MP3)[2], ("Unknown Album", "", "Ａ", "Ａÿ"))

    def test_id3v2_4_sizes_written_as_in_v2_3(self):
        """Only a size with a byte of 128 or more shows it."""
        for size in (128, 200, 255, 33000):
            tag = b"".join(name + struct.pack(">IH", len(data), 0) + data for name, data in (
                (b"TXXX", b"\0" + b"x" * (size - 1)), (b"TPE1", b"\3Mi6"), (b"TIT2", b"\3Song"))) + bytes(64)
            self.assertEqual(self.read(b"ID3\4\0\0" + synchsafe(len(tag)) + tag + AUDIO * 20, MP3)[:2], ["Song", "Mi6"], size)

    def test_ape_tags_in_mp3_files(self):
        """The order is ID3v2, APE, ID3v1. A tag without a known field does not count."""
        old = id3v1({"title": "Old", "artist": "Bjö", "album": "Old", "track": "9"})[-128:]
        tags = {**self.TAGS, "artist": "Björk"}
        want = ["Stupid Little Things", "Björk", "Alcoholiday", "Trip Hop"]
        for end in (b"", old):
            for pad in range(0, 512, 100):
                fields = self.read(ape(tags, AUDIO * 20 + bytes(pad)) + end, MP3)
                self.assertEqual((fields[:4], fields[5][:2]), (want, "3/"), (len(end), pad))
            fields = self.read(ape({"title": "Wrong"}, id3(3, 0, self.TAGS)) + end, MP3)
            self.assertEqual(fields[:3], self.WANT[:3])
        for gain in (ape({"mp3gain_minmax": "129,210"}, AUDIO * 20), AUDIO * 20):
            self.assertEqual(self.read(gain + old, MP3)[:3], ["Old", "Bjö", "Old"])

    def test_long_texts_in_ape_tags(self):
        """The text ends in each part of the reader's 512-byte sector, and up to ten sectors on."""
        for size in (*range(400, 1100, 50), 5000):
            fields = self.read(ape({"title": "Song", "artist": "x" * size, "album": "Post", "track": "3"}), APE)
            self.assertEqual((fields[0], set(fields[1]), fields[2], fields[5]), ("Song", {"x"}, "Post", "3"), size)

    def test_ambiguous_id3v2_4_sizes(self):
        """A size such as 00 00 01 00 is 128 bytes, or 256 if it is written as in v2.3. The frame behind it decides."""
        plain = struct.Struct(">I").pack
        for size in (plain, synchsafe):
            for picture in (256, 257, 383, 1000 // 256 * 256, 0x017F, 0x4000, 0x10101, 0x7F7F):
                for after in ({"title": "Song", "artist": "Mi6"}, {}):
                    ids = {"title": b"TIT2", "artist": b"TPE1"}
                    frames = [(b"TALB", b"\3Post"), (b"APIC", b"\xee" * picture)] + [(ids[k], b"\3" + v.encode()) for k, v in after.items()]
                    for padding in (0, 100):
                        body = b"".join(name + size(len(data)) + b"\0\0" + data for name, data in frames) + bytes(padding)
                        with self.subTest(size=size, picture=picture, after=len(after), padding=padding):
                            fields = self.read(b"ID3\4\0\0" + synchsafe(len(body)) + body + AUDIO * 20, MP3, "x")
                            self.assertEqual(fields[:3], [after.get("title", "x"), after.get("artist", "Unknown Artist"), "Post"])

    def test_the_album_artist_is_no_other_field(self):
        """Its name in APE tags starts like that of the album, and in M4A files it ends like that of the artist."""
        for make, kind in ((ape, APE), (mp4, M4A), (wma, WMA), (flac, FLAC), (ogg, OGG), (lambda t: id3(3, 0, t), MP3)):
            fields = self.read(make({"owner": "Wrong", **TAGS}), kind)
            self.assertEqual(fields[:3], self.WANT[:3], kind)

    def test_ape_names_that_start_like_others(self):
        for name in ("Titlesort", "Artistsort", "Artists", "Albumartistsort", "Album artist sort", "Albumsort", "Tracktotal", "Genres"):
            fields = self.read(ape({name: "Wrong", **self.TAGS}), APE)
            self.assertEqual((fields[:4], fields[5][:2]), (self.WANT, "3/"), name)
        self.assertEqual(self.read(ape({"title": "Song", "tracknumber": "7"}), APE)[5], "7")

    def test_a_blank_ape_item_does_not_hide_the_others(self):
        for blank in ("title", "artist", "album", "genre", "track", "Comment"):
            for data, kind in ((ape({blank: ""} | {k: v for k, v in self.TAGS.items() if k != blank}), APE), (ape({blank: ""} | {k: v for k, v in self.TAGS.items() if k != blank}, AUDIO * 20), MP3)):
                with self.subTest(blank=blank, kind=kind):
                    want = [{"title": "Song.wav", "artist": "Unknown Artist", "album": "Unknown Album", "genre": "Unknown"}.get(k) if k == blank else self.TAGS[k]
                            for k in ("title", "artist", "album", "genre")]
                    self.assertEqual(self.read(data, kind)[:4], want)

    def test_a_genre_that_starts_with_a_digit_in_an_ape_tag(self):
        """Stock takes the character code of the digit for the number of a genre."""
        for genre, want in (("17", "Rock"), ("80s Pop", "80s Pop")):
            self.assertEqual(self.read(ape(dict(self.TAGS, genre=genre)), APE)[3], want)

    def test_every_format_names_a_missing_artist_alike(self):
        tags = {k: v for k, v in self.TAGS.items() if k not in ("artist", "album")}
        for data, kind in ((id3(3, 1, tags), MP3), (flac(tags), FLAC), (ogg(tags), OGG), (ape(tags), APE), (mp4(tags), AAC), (wma(tags), WMA)):
            with self.subTest(kind=kind):
                self.assertEqual(self.read(data, kind)[1:3], ["Unknown Artist", "Unknown Album"])
        self.assertEqual(self.read(mp4(tags), M4A)[1], "Unknown Author", "an audiobook")

    def test_wma_track_numbers(self):
        for data, text in ((wma(self.TAGS), "3/12"), (wma(dict(self.TAGS, track="3"), number=True), "")):
            self.assertEqual(self.read(data, WMA), [*self.WANT, "", text])

    def test_a_long_name_in_a_wma_file_does_not_hide_the_others(self):
        name, value = ((text + "\0").encode("utf-16-le") for text in ("x" * 700, "Other"))
        song, count = wma(self.TAGS), struct.pack("<H", 3)
        at = song.index(count + struct.pack("<H", 28) + "WM/Album".encode("utf-16-le"))
        extra = struct.pack("<HH", 4, len(name)) + name + struct.pack("<HH", 0, len(value)) + value
        size = song.rindex(bytes.fromhex("40a4d0d207e3d21197f000a0c95ea850"), 0, at) + 16
        song = song[:size] + struct.pack("<Q", struct.unpack_from("<Q", song, size)[0] + len(extra) - 2) + extra + song[at + 2:]
        self.assertEqual(self.read(song, WMA)[:4], self.WANT)

    def test_ape_tags_before_an_id3v1_tag(self):
        old = id3v1({"title": "Old", "artist": "Bjö", "album": "Old", "track": "9"})[-128:]
        fields = self.read(ape(self.TAGS) + old, APE)
        self.assertEqual((fields[:4], fields[5][:2]), (self.WANT, "3/"))
        self.assertEqual(self.read(b"MAC " + bytes(3000) + old, APE)[:3], ["Old", "Bjö", "Old"])

    def test_short_ape_tags(self):
        """All of it is in the last 128 bytes of the file."""
        for kind, audio in ((APE, b"MAC " + bytes(3000)), (MP3, AUDIO * 20), (AAC, AUDIO * 20)):
            self.assertEqual(self.read(ape({"title": "x"}, audio), kind)[0], "x")

    def test_damaged_ape_tags_end(self):
        player = Player("playlist.ap", PATCHED_APPS["playlist.ap"])
        blank = ["x", "Unknown Artist", "Unknown Album", "Unknown Genre"]
        song = ape(self.TAGS, AUDIO * 20)
        for size, count in ((0, 5), (32, 5), (2**32 - 1, 5), (len(song) + 1, 5), (150, 0), (150, 2**32 - 1), (len(song), 2**32 - 1)):
            data = song[:-20] + struct.pack("<II", size, count) + song[-12:]
            for kind in (MP3, APE):
                with self.subTest(size=size, count=count, kind=kind):
                    fields = player.read_tags("x", data, kind)
                    if not count or size > len(song):
                        self.assertEqual(fields[:4], blank)
        for size in (0, 100, 511, 512, 600):
            self.assertEqual(player.read_tags("x", bytes(size), MP3)[:4], blank)

    def test_m4a_with_a_64_bit_size(self):
        """Written by some recorders and encoders for the sound, here before the tags."""
        whole = mp4(self.TAGS)
        moov = whole.index(b"moov") - 4
        for size, title in ((3016, self.WANT[0]), (3, "x"), (8, "x"), (2**32 + 3016, "x"), (10**6, "x")):
            song = whole[:moov] + struct.pack(">I4sQ", 1, b"mdat", size) + bytes(3000) + whole[moov:]
            self.assertEqual(self.read(song, M4A, "x")[0], title, size)

    def test_utf16_without_a_byte_order_mark(self):
        for name, frame in (("v2.3", lambda k, v: k + struct.pack(">IH", len(v), 0) + v), ("v2.2", lambda k, v: k + struct.pack(">I", len(v))[1:] + v)):
            texts = {b"TPE1": "", b"TIT2": "Jóga 日本", b"TALB": "Post"}
            ids = {b"TPE1": b"TP1", b"TIT2": b"TT2", b"TALB": b"TAL"} if name == "v2.2" else {k: k for k in texts}
            body = b"".join(frame(ids[k], b"\1" + v.encode("utf-16-le")) for k, v in texts.items()) + bytes(64)
            fields = self.read(b"ID3" + bytes([int(name[-1]), 0, 0]) + synchsafe(len(body)) + body + AUDIO * 20, MP3)
            self.assertEqual(fields[:3], ["Jóga 日本", "Unknown Artist", "Post"], name)

    def test_spaces_around_a_text(self):
        """Stock drops the byte-order mark with the spaces before a UTF-16 text."""
        makes = ((lambda t: id3(3, 0, t), MP3), (lambda t: id3(3, 1, t), MP3), (lambda t: id3(4, 3, t), MP3), (flac, FLAC), (ogg, OGG), (ape, APE), (mp4, M4A), (wma, WMA))
        for app in READERS:
            for make, kind in makes:
                for text in (" %s", "   %s", "%s  ", "  %s "):
                    with self.subTest(app=app, kind=kind, text=text):
                        want = ["A Song", "B", "Two  Words"]
                        fields = Player(app, PATCHED_APPS[app]).read_tags("x", make(dict(zip(("title", "artist", "album"), (text % w for w in want)))), kind)
                        self.assertEqual(fields[:3], want)
            for text in (" 日本", "  é 日 "):
                self.assertEqual(Player(app, PATCHED_APPS[app]).read_tags("x", id3(3, 1, {"title": text}), MP3)[0], text.strip())

    def test_letters_of_four_bytes_in_utf8(self):
        """Stock repeats the letter before them four times."""
        makes = ((flac, FLAC), (ogg, OGG), (ape, APE), (mp4, M4A), (lambda t: id3(4, 3, t), MP3), (lambda t: id3(3, 1, t), MP3), (wma, WMA))
        for app in READERS:
            for make, kind in makes:
                with self.subTest(app=app, kind=kind):
                    fields = Player(app, PATCHED_APPS[app]).read_tags("x", make({"title": "Song 🎵é", "artist": "𝄞", "album": "日本🎶"}), kind)
                    self.assertEqual(fields[:3], ["Song 🎵é", "𝄞", "日本🎶"])

    def test_latin1_where_utf8_belongs(self):
        for text, want in ((b"Bj\xf6rk", "Björk"), (b"caf\xe9 x", "café x"), (b"\xe9t\xe9 x", "été x"), (b"a\x80\xffb", "a€ÿb"), (b"ab\xf0\x9f\x8e", "ab"), (b"ab\xc3", "ab")):
            body = b"TIT2" + synchsafe(len(text) + 1) + b"\0\0\3" + text + bytes(64)
            self.assertEqual(self.read(b"ID3\4\0\0" + synchsafe(len(body)) + body + AUDIO * 20, MP3)[0], want)

    def test_accents_in_wav_info(self):
        """The text has no declared encoding. Only valid UTF-8 is taken for it."""
        tags = {"title": "Jóga 日本 é", "artist": "Björk", "album": "Café", "genre": "Ballade"}
        for codec in ("utf-8", "latin1"):
            want = {k: v.encode(codec, "ignore").decode(codec) for k, v in tags.items()}
            names = {"title": b"INAM", "artist": b"IART", "album": b"IPRD", "genre": b"IGNR"}
            texts = [(names[k], v.encode(codec) + b"\0") for k, v in want.items()]
            fields = self.read(riff(WAV_FORMAT, (b"LIST", b"INFO" + riff(*texts)[12:]), WAV_AUDIO), WAV)
            self.assertEqual(fields[:4], list(want.values()), codec)
        for make, kind in ((ogg, OGG), (ape, APE), (lambda t: riff(WAV_FORMAT, (b"LIST", b"INFO" + riff((b"INAM", t["title"].encode() + b"\0"))[12:])), WAV)):
            self.assertEqual(self.read(make({"title": "\ufeffJóga"}), kind)[0], "Jóga", kind)
        for raw in (b"\xc3", b"a\xe9\xa4b", b"\xa9 1999", b"\xc1\xa1", b"\xf5\x80\x80\x80"):
            fields = self.read(riff(WAV_FORMAT, (b"LIST", b"INFO" + riff((b"INAM", raw + b"\0"))[12:]), WAV_AUDIO), WAV)
            self.assertEqual(fields[0], raw.decode("cp1252"))

    def test_tags_behind_a_long_unsynchronised_text(self):
        """The size of the frame does not count the added zeros."""
        for text in ("ÿ" * 99, "ÿ" * 400):
            tags = {"title": "Song", "artist": text, "album": "Post"}
            song = id3_frames(3, tags, lambda v: b"\1" + v.encode("utf-16"), 0, b"", b"", 0x80, unsynchronise)
            self.assertEqual(self.read(song, MP3)[:3], ["Song", "ÿ" * 51, "Post"])

    def test_long_utf16_texts_fit_their_fields(self):
        for encode in (lambda v: b"\2" + v.encode("utf-16-be"), lambda v: b"\1" + v.encode("utf-16")):
            fields = self.read(id3_frames(4, dict.fromkeys(("title", "artist", "album"), "x" * 99), encode), MP3)
            self.assertEqual([len(text) for text in fields[:3]], [91, 51, 51])
        for encode in (lambda v: b"\1" + v.encode("utf-16"), lambda v: b"\0" + v.encode()):
            for size in (99, 256, 300):
                tag = b"".join(name + struct.pack(">I", len(data))[1:] + data for name, data in (
                    (b"TT2", encode("Song")), (b"TP1", encode("x" * size)), (b"TAL", encode("Post")))) + bytes(64)
                fields = self.read(b"ID3\2\0\0" + synchsafe(len(tag)) + tag + AUDIO * 20, MP3)
                self.assertEqual((fields[0], set(fields[1]), fields[2]), ("Song", {"x"}, "Post"), size)
                self.assertGreater(len(fields[1]), 23)

    def test_id3v2_texts_of_over_255_bytes(self):
        for encoding, version, codec in ((0, 3, "latin1"), (1, 3, "utf-16"), (3, 4, "utf-8")):
            for size in (256, 300):
                tags = {**self.TAGS, "artist": "x" * size}
                fields = self.read(id3_frames(version, tags, lambda v: bytes([encoding]) + v.encode(codec)), MP3)
                self.assertEqual((fields[0], set(fields[1]), fields[2]), (self.TAGS["title"], {"x"}, "Alcoholiday"), (encoding, size))
                self.assertGreater(len(fields[1]), 23)

    def test_damaged_id3v2_tags_end(self):
        player = Player("playlist.ap", PATCHED_APPS["playlist.ap"])
        whole = id3_frames(3, self.TAGS, lambda v: b"\1" + v.encode("utf-16"), tag_flags=0x80, whole=unsynchronise)
        for size in range(10, whole.index(AUDIO), 5):
            self.assertIn(player.read_tags("x", whole[:size], MP3)[1], [x[:n] for x in ("Unknown Artist", "Mi6") for n in range(1, 15)], size)
        for data in (b"ID3\4\0\xff" + b"\x7f" * 4 + b"\xff" * 3000, b"ID3\3\0\xff" + b"\x7f" * 4 + b"\xff" * 3000,
                     b"ID3\4\0\0" + b"\x7f" * 4 + (b"TPE1\0\0\0\2\0\x43xx" * 200)):
            player.read_tags("x", data, MP3)

    def test_id3v2_texts_of_over_2_gb(self):
        for version in (3, 4):
            for encoding in range(4):
                for size in (0x80000000, 0x80000001, 0xFFFFFFFF):
                    with self.subTest(version=version, encoding=encoding, size=size):
                        frames = b"TIT2\0\0\0\5\0\0\0Song" + b"TPE1" + struct.pack(">IHB", size, 0, encoding) + bytes(300)
                        song = b"ID3" + bytes([version, 0, 0]) + synchsafe(len(frames)) + frames + AUDIO * 20
                        self.assertEqual(self.read(song, MP3)[0], "Song")

    def test_flac_tags_after_a_large_picture(self):
        song = flac(self.TAGS)
        picture = song[:42] + b"\6" + struct.pack(">I", 3000000)[1:] + bytes(3000000) + song[42:]
        self.assertEqual(self.read(picture, FLAC)[:4], self.WANT)

    def test_ogg_comments_of_every_length(self):
        """The page header ends with the length modulo 255, and 3 is also the first byte of the comments."""
        player = Player("playlist.ap", PATCHED_APPS["playlist.ap"])
        for size in range(255):
            self.assertEqual(player.read_tags("x", ogg({**self.TAGS, "comment": "x" * size}), OGG)[:4], self.WANT, size)

    def test_ogg_comments_over_several_pages(self):
        """The header of the next page is inside a length, a name or a text."""
        for app in ("playlist.ap", "mengine.ap"):
            player = Player(app, PATCHED_APPS[app])
            for size in range(255):
                fields = player.read_tags("x", ogg({"comment": "x" * size, **self.TAGS}, 1), OGG)
                self.assertEqual((fields[:4], fields[5][:1]), (self.WANT, "3"), (app, size))
        for size in (70000, 200000):
            self.assertEqual(self.read(ogg({"metadata_block_picture": "x" * size, **self.TAGS}), OGG)[:4], self.WANT)

    def test_a_cover_at_the_end_of_ogg_comments_is_not_read(self):
        """Its pages would each take a read from the card."""
        player = Player("playlist.ap", PATCHED_APPS["playlist.ap"])
        self.assertEqual(player.read_tags("x", ogg({**self.TAGS, "metadata_block_picture": "x" * 500000}, 17), OGG)[:4], self.WANT)
        self.assertLess(player.pos, 5000)

    def test_a_missing_page_ends_an_ogg_comment(self):
        song = ogg(self.TAGS | {"lyrics": "x" * 900, "comment": ""}, 1)
        cut = song.index(b"x" * 200) + 200
        self.assertEqual(self.read(song[:cut] + bytes(len(song) - cut), OGG)[:4], self.WANT)

    def test_ogg_with_another_stream(self):
        """Its first page comes before the comments."""
        song = ogg(self.TAGS)
        other = song[:27] + b"\xff" + b"fishead\0".ljust(255, b"\0")
        first = song.index(b"OggS", 4)
        self.assertEqual(self.read(song[:first] + other + song[first:], OGG)[:4], self.WANT)

    def test_damaged_ogg_files_end(self):
        song = ogg({"comment": "x" * 300, **self.TAGS}, 1)
        size = song.index(b"\x03vorbis") + 7
        blank = ["x", "Unknown Artist", "Unknown Album", "Unknown Genre"]
        player = Player("playlist.ap", PATCHED_APPS["playlist.ap"])
        for data in (song[:size], b"OggS", b"OggS" * 2000, song[:size] + b"\xff" * 3000, song[:26] + bytes(5000), song[:size - 7] + bytes(3000)):
            self.assertEqual(player.read_tags("x", data, OGG)[:4], blank)
        for cut in range(size, len(song), 7):
            self.assertIn(player.read_tags("x", song[:cut], OGG)[1], ("Unknown Artist", "M", "Mi", "Mi6"), cut)

    def test_no_format_needs_more_stack_than_stock(self):
        def deepest(app, apps, files):
            used = []
            for data, kind in files:
                player = Player(app, apps[app])
                player.uc.mem_write(STACK - 0x400, b"\xa5" * 0x400)
                player.read_tags("x", data, kind)
                used.append(len(bytes(player.uc.mem_read(STACK - 0x400, 0x400)).lstrip(b"\xa5")))
            return max(used)

        wav = [(riff(WAV_FORMAT, WAV_AUDIO, chunk), WAV) for chunk in (info_list(self.TAGS), id3_chunk(2, 0, self.TAGS), id3_chunk(4, 3, self.TAGS))]
        accents = [(make(dict.fromkeys(TAGS, "é" * 90)), kind) for make, kind in ((flac, FLAC), (ogg, OGG), (lambda t: ogg(t, 1), OGG), (ape, APE))]
        odd = [(id3_frames(3, self.TAGS, lambda v: b"\1" + v.encode("utf-16"), 0, bytes(300), struct.pack(">IHI", 6, 0, 0), 0xC0, unsynchronise), MP3),
               (id3_frames(4, self.TAGS, lambda v: synchsafe(9) + b"\3" + v.encode(), 1, b"", synchsafe(6) + b"\1\0", 0x40), MP3)]
        frames = b"TP1\0\0\x09\1\xff\0\xfeM\0i\0006\0" + bytes(64)
        tail = ape(dict.fromkeys(TAGS, "é" * 28), AUDIO * 20)
        odd += [(b"ID3\2\0\x80" + synchsafe(len(frames)) + frames + AUDIO * 20, MP3), (tail, MP3), (tail, AAC), (tail + id3v1(TAGS)[-128:], MP3)]
        aac = [(id3(3, 1, dict.fromkeys(TAGS, "é" * 90)), AAC), (id3(4, 3, dict.fromkeys(TAGS, "é" * 90)), AAC)]
        for app in READERS:
            with self.subTest(app=app):
                self.assertLessEqual(deepest(app, PATCHED_APPS, TestTitle.FILES + accents + odd + wav), deepest(app, STOCK_APPS, TestTitle.FILES))
                self.assertLessEqual(deepest(app, PATCHED_APPS, aac), deepest(app, STOCK_APPS, aac))

        full = dict.fromkeys(("title", "artist", "album", "genre"), "é" * 90) | {"track": "3", "disc": "2", "owner": "é" * 90}
        plain = b"".join(name + struct.pack(">IH", len(data), 0) + data for name, data in ((b"APIC", bytes(256)), (b"TPE2", b"\3Abba"), (b"TPOS", b"\0002")))
        plain = b"ID3\4\0\0" + synchsafe(len(plain)) + plain
        files = [(ape(full), APE), (ape(full, AUDIO * 20), MP3), (mp4(full), M4A), (wma(full), WMA), (ogg(full, 1), OGG), (flac(full), FLAC),
                 (id3(2, 1, full), MP3), (id3(4, 3, full), MP3), (plain + AUDIO * 20, MP3), (riff(WAV_FORMAT, WAV_AUDIO, (b"id3 ", plain)), WAV)]
        with mock.patch.dict(globals(), SIZES=(*SIZES[:4], 8, 8)):  # the library scan, with a disc number and an album artist
            self.assertLessEqual(deepest("playlist.ap", PATCHED_APPS, files), deepest("playlist.ap", STOCK_APPS, TestTitle.FILES))

    def test_m4a_genre(self):
        for genre, want in (("Trip Hop", "Trip Hop"), (18, "Rock")):
            self.assertEqual(self.read(mp4(dict(TAGS, genre=genre)), M4A)[3], want)
        self.assertEqual(Player("music.ap", STOCK_APPS["music.ap"]).read_tags("x", mp4(self.TAGS), M4A)[3], "Unknown Genre")

    def test_accents(self):
        tags = {"title": "Jóga", "artist": "Björk", "album": "Кино 日本", "genre": "Électro"}
        for make, kind in ((ogg, OGG), (ape, APE), (flac, FLAC)):
            with self.subTest(kind=kind):
                self.assertEqual(self.read(make(tags), kind)[:4], list(tags.values()))
                for letter, sizes in (("é", [28, 28, 28, 19]), ("日", [28, 24, 24, 8])):
                    self.assertEqual(self.read(make(dict.fromkeys(tags, letter * 28)), kind)[:4], [letter * size for size in sizes])


@unittest.skipUnless(READY, "needs firmware/m3pl-20250704.fw, arm-none-eabi binutils and unicorn")
class TestLibrary(unittest.TestCase):
    NAMES = ["Zebra", "Mango", "Apple", "Lemon"]

    def scan(self, files, apps=None):
        return Player("playlist.ap", (apps or PATCHED_APPS)["playlist.ap"]).scan(files)

    def album(self, make, extension, tracks=("1/12", "2/12", "3/12", "10/12"), discs=None, prefix=""):
        """Songs in track order whose titles and file names sort in another order."""
        files = []
        for i, title in enumerate(self.NAMES):
            tags = dict(TAGS, title="T " + title)
            tags.pop("track")
            if tracks:
                tags["track"] = tracks[i]
            if discs:
                tags["disc"] = discs[i]
            files.append(((prefix and prefix % (i + 1)) + title, extension, make(tags)))
        return files

    FORMATS = [
        (lambda t: id3(2, 0, t), "MP3"), (lambda t: id3(3, 0, t), "MP3"), (lambda t: id3(3, 1, t), "MP3"),
        (lambda t: id3(4, 3, t), "MP3"), (flac, "FLA"), (ogg, "OGG"), (ape, "APE"),
        (lambda t: ape(t, AUDIO * 20), "MP3"), (mp4, "M4A"), (wma, "WMA"),
    ]

    def test_stock_uses_file_names_and_ignores_utf16_track_numbers(self):
        records, order, _ = self.scan(self.album(lambda t: id3(3, 1, t), "MP3"), STOCK_APPS)
        self.assertEqual([decode(r[:56]) for r in records], self.NAMES)
        self.assertEqual(order, (2, 3, 1, 0))

    def test_titles_and_track_order(self):
        for make, extension in [*self.FORMATS, (id3v1, "MP3"), (mp4, "M4A"), (wma, "WMA")]:
            with self.subTest(extension=extension):
                records, order, _ = self.scan(self.album(make, extension))
                self.assertEqual([decode(r[:56]) for r in records], ["T " + n for n in self.NAMES])
                self.assertEqual(order, (0, 1, 2, 3))

    def test_genre_in_every_id3_version(self):
        for version in (2, 3, 4):
            files = [("x", "MP3", id3(version, 0, dict(TAGS, genre="Punk Rock")))]
            self.assertEqual(decode(self.scan(files)[0][0][0x70:0x8C]), "Punk Rock")
        files = [("x", "MP3", id3(2, 0, dict(TAGS, genre="Punk Rock")))]
        self.assertEqual(decode(self.scan(files, STOCK_APPS)[0][0][0x70:0x8C]), "Unknown Genre")

    def test_disc_numbers(self):
        for make, extension in self.FORMATS:
            with self.subTest(extension=extension):
                files = self.album(make, extension, ("2", "1", "2", "1"), ("2/2", "2/2", "1/2", "1/2"))
                self.assertEqual(self.scan(files)[1], (3, 2, 1, 0))

    def test_a_copyright_is_no_disc_number(self):
        """The stock WMA parser puts it into the field that holds the disc number here."""
        for notice in ("2010 Label", "Label"):
            for disc, want in ((None, 0), ("2", 1)):
                with self.subTest(notice=notice, disc=disc):
                    records, *_ = self.scan([("Song", "WMA", wma(TAGS | ({"disc": disc} if disc else {}), notice))])
                    self.assertEqual(struct.unpack_from("<H", records[0], 0x9A)[0], want << 10 | 3)

    def test_order_in_albums_with_many_tracks_or_discs(self):
        songs = [(1, 1), (1, 2), (1, 10), (1, 40), (1, 99), (1, 100), (1, 103), (1, 120), (1, 255), (1, 300), (1, 999), (2, 1), (2, 4), (7, 30), (8, 1), (8, 3), (12, 110)]
        shuffled = random.Random(3).sample(songs, len(songs))
        for make, extension in self.OWNED:
            with self.subTest(extension=extension):
                files = [("x", extension, make(dict(TAGS, title="T", track="%d/999" % track, disc="%d/12" % disc))) for disc, track in shuffled]
                self.assertEqual([shuffled[i] for i in self.scan(files)[1]], songs)

    def test_the_file_name_orders_songs_without_a_track_tag(self):
        self.assertEqual(self.scan(self.album(ogg, "OGG", None, prefix="%02d - "))[1], (0, 1, 2, 3))
        self.assertEqual(self.scan(self.album(flac, "FLA", None, prefix="10%d - "))[1], (0, 1, 2, 3))

    def test_no_number_at_all_sorts_last_by_title(self):
        files = self.album(flac, "FLA", None) + [("x", "FLA", flac(dict(TAGS, title="Z", track="200")))]
        self.assertEqual(self.scan(files)[1], (4, 2, 3, 1, 0))

    def test_large_and_odd_track_numbers(self):
        files = self.album(lambda t: id3(3, 0, t), "MP3", ("130", "9999", "A1", "127"))
        records, order, _ = self.scan(files)
        self.assertEqual([struct.unpack_from("<H", r, 0x9A)[0] for r in records], [130, 1023, 0xFFFF, 127])
        self.assertEqual(order, (3, 0, 1, 2))

    def test_wav_files_join_their_album(self):
        tags = [dict(TAGS, title="T%d" % i, track=str(i)) for i in range(1, 5)]
        files = [("z", "WAV", riff(WAV_FORMAT, WAV_AUDIO, info_list(tags[0]))), ("y", "MP3", id3(3, 0, tags[1])),
                 ("x", "WAV", riff(WAV_FORMAT, id3_chunk(3, 1, tags[2]), WAV_AUDIO)), ("w", "MP3", id3(3, 1, tags[3])),
                 ("v", "WAV", riff(WAV_FORMAT, WAV_AUDIO)), ("u", "AVI", b"RIFF" + bytes(4) + b"AVI " + bytes(3000))]
        records, order, albums = self.scan(files)
        self.assertEqual([decode(r[:56]) for r in records], ["T1", "T2", "T3", "T4", "v", "u"])
        self.assertEqual([i for i in order if i < 4], [0, 1, 2, 3])
        self.assertEqual(len({albums[order.index(i)] for i in range(4)}), 1)

    def test_a_file_that_does_not_open_gets_its_name(self):
        player = Player("playlist.ap", PATCHED_APPS["playlist.ap"])
        file_system = player._file_system
        player._file_system = lambda function, b, c: player.ret(0) if function == 5 else file_system(function, b, c)
        records, _, _ = player.scan([("Song", "MP3", id3(3, 0, TAGS))])
        self.assertEqual(decode(records[0][:56]), "Song")

    WIDE = [(lambda t: id3(3, 1, t), "MP3"), (lambda t: id3(4, 3, t), "MP3"), (flac, "FLA"), (mp4, "M4A"), (wma, "WMA")]
    NARROW = [(lambda t: id3(3, 0, t), "MP3"), (ogg, "OGG"), (ape, "APE")]

    def names(self, make, extension, apps=None, **tags):
        """The library's artist, album and genre of one song, as raw bytes."""
        record = self.scan([("x", extension, make(dict(TAGS, **tags)))], apps)[0][0]
        return [record[at:at + 28] for at in (0x38, 0x54, 0x70)]

    def test_long_names_in_the_lists(self):
        tags = {"artist": "Crosby, Stills, Nash & Young and Friends", "album": "Harvest Moon Deluxe Anniversary Edition", "genre": "Singer-Songwriter"}
        want = [text[:27].encode().ljust(28, b"\0") for text in tags.values()]
        for make, extension in self.WIDE + self.NARROW:
            with self.subTest(extension=extension):
                fields = 2 if make is wma else 3  # the WMA helper writes no genre
                self.assertEqual(self.names(make, extension, owner="Abba", **tags)[:fields], want[:fields])
        self.assertEqual(decode(self.names(flac, "FLA", STOCK_APPS, **tags)[1]), "Harvest Moon")

    def test_names_with_other_letters_keep_their_characters(self):
        for make, extension in self.WIDE:
            for name in ("Ágætis byrjun í Reykjavík", "Motörhead", "Motörhead’s"):
                self.assertEqual([decode(x) for x in self.names(make, extension, artist=name, album=name)[:2]], [name] * 2)
            for name in ("Ágætis Кино", "Кино и Группа крови", "宇多田ヒカル First Love Best"):
                with self.subTest(extension=extension, name=name):
                    names = self.names(make, extension, artist=name, album=name)
                    self.assertEqual(names[:2], self.names(make, extension, STOCK_APPS, artist=name, album=name)[:2])
                    self.assertEqual(decode(names[1]), name[:12])
            self.assertEqual(decode(self.names(make, extension, album="Live at the Olympia, в Paris")[1]), "Live at the Olympia, ")

    def test_long_names_change_nothing_else_in_the_library(self):
        rng = random.Random(1)
        words = ["The", "Live", "Best of", "Ágætis", "Moon", "Greatest Hits", "Кино", "Deluxe Anniversary", "a", "Zed"]
        for make, extension in self.WIDE:
            tags = [dict(TAGS, title="T%02d" % i, track=str(i % 9 + 1), **{f: " ".join(rng.choices(words, k=3)) for f in ("artist", "album", "genre")})
                    for i in range(60)]
            files = [("x", extension, make(t)) for t in tags]
            with self.subTest(extension=extension):
                long, short = (Player("playlist.ap", self.stock_parts(*parts)) for parts in ((self.SIMILAR,), (self.SIMILAR, self.LONG)))
                (a, *orders), (b, *stock_orders) = long.scan(files), short.scan(files)
                self.assertEqual(orders, stock_orders)
                self.assertEqual([r[:0x38] + r[0x8C:] for r in a], [r[:0x38] + r[0x8C:] for r in b])
                self.assertNotEqual(a, b)

    LONG = (0x4254, 0x4270), (0x41B6, 0x41BA)  # the sizes of the fields, and the call to names in playlist.s
    # The calls to similar in playlist.s, and the sort within the albums, which needs its seek
    SIMILAR = (0x5020, 0x5024), (0x5128, 0x512C), (0x526C, 0x5270), (0x5436, 0x5456), (0x9C00, 0x9C80)

    @staticmethod
    def stock_parts(*parts):
        """The patched app with some places as in stock."""
        image = bytearray(PATCHED_APPS["playlist.ap"])
        for start, end in (span for part in parts for span in part):
            image[start:end] = STOCK_APPS["playlist.ap"][start:end]
        return bytes(image)

    def lists(self, names, make=lambda t: id3(3, 0, t), extension="MP3", image=None):
        """{field: (song order, group of each song)} for songs whose album, artist and genre have the same name."""
        player = Player("playlist.ap", image or PATCHED_APPS["playlist.ap"])
        player.scan([("x", extension, make({"title": "T%03d" % i, "track": str(i % 99 + 1), "artist": n, "album": n, "genre": n}))
                     for i, n in enumerate(names)])
        return player.lists

    def test_similar_names_stay_apart(self):
        names = ["Greatest Hits 1990", "Greatest Hits 1980", "GREATEST HITS 1990", "Greatest", "Great", "Greatest Hits 1980", "Greatest Love",
                 "Greatest Hits 1990", "Great", "Zed", "Abba"]
        for make, extension in self.WIDE + self.NARROW:
            with self.subTest(extension=extension):
                lists = self.lists(names, make, extension)
                for field in ("album", "artist", "genre")[:2 if make is wma else 3]:
                    order, groups = lists[field]
                    self.assertEqual(order[:2] + order[-1:], (10, 4, 9))
                    self.assertEqual([names[i].upper() for i in order], sorted(n.upper() for n in names))
                    self.assertEqual(groups, tuple(sorted({n.upper() for n in names}).index(n.upper()) for n in names))
                    if field == "album":
                        self.assertEqual(order, (10, 4, 8, 3, 1, 5, 0, 2, 7, 6, 9))
        self.assertEqual(len(set(self.lists(names, image=STOCK_APPS["playlist.ap"])["album"][1])), 4)

    def test_similar_accented_names_stay_apart(self):
        names = ["Motörhead 1", "Motörhead 2", "Motörhead 1", "Кино и ты 1", "Кино и ты 2"]
        for encoding in (0, 1):
            files = names[:3] if encoding == 0 else names
            groups = self.lists(files, lambda t: id3(3 + (encoding == 0), encoding, t))["album"][1]
            self.assertEqual(groups[0], groups[2])
            self.assertNotEqual(groups[0], groups[1])

    def test_similar_names_in_other_menu_languages(self):
        for code_page, first, second in (("gbk", "周杰伦的精选二一", "周杰伦的精选一二"), ("shift_jis", "宇多田ヒカル一", "宇多田ヒカル二"),
                                         ("cp949", "방탄소년단나하", "방탄소년단하나"), ("cp1251", "Кинопесни б", "Кинопесни в")):
            for apps, groups in ((STOCK_APPS, (0, 0, 0)), (PATCHED_APPS, (0, 1, 0))):
                with self.subTest(code_page, patched=apps is PATCHED_APPS):
                    player = Player("playlist.ap", apps["playlist.ap"])
                    player.code_page = code_page
                    player.scan([("x", "MP3", id3(3, 1, {"title": "T%d" % i, "album": name})) for i, name in enumerate((first, second, first))])
                    self.assertEqual(player.lists["album"][1], groups)

    def test_random_libraries_with_similar_names(self):
        """Each name is one group, in track order. A library without similar names stays as it was."""
        rng = random.Random(2)
        words = ["Greatest Hits", "The Best Of", "The Beatles", "Symphony No.", "A", "Greatest"]
        kinds = [self.NARROW[0], self.NARROW[2], *self.WIDE[:3]]  # those with a track number
        for _ in range(3):
            names = [" ".join((rng.choice(words), rng.choice(["", "1", "2", "12", "B"]))).strip() for _ in range(150)]
            player = Player("playlist.ap", PATCHED_APPS["playlist.ap"])
            files = []
            for i, name in enumerate(names):
                make, extension = rng.choice(kinds)
                files.append(("%03d" % i, extension, make(dict(TAGS, title="T%03d" % i, album=name, artist=name, track=str(i % 20 + 1)))))
            player.scan(files)
            for field in ("album", "artist"):
                order, groups = player.lists[field]
                self.assertEqual(sorted(order), list(range(150)))
                self.assertEqual(groups, tuple(sorted({n.upper() for n in names}).index(n.upper()) for n in names))
            order = player.lists["album"][0]
            self.assertEqual(order, tuple(sorted(range(150), key=lambda i: (names[i].upper(), i % 20, i))))
        names = [rng.choice(["Abba", "Harvest Moon", "Zed", "Blue", "Unplugged in New York"]) for _ in range(60)]
        self.assertEqual(self.lists(names), self.lists(names, image=self.stock_parts(self.SIMILAR)))

    def test_too_many_similar_names(self):
        """The names after the first 239 share the last group."""
        names = ["Symphony %03d" % (i * 7 % 260) for i in range(260)]
        order, groups = self.lists(names)["album"]
        self.assertEqual([len(set(groups[:239])), len(set(groups[239:])), len(set(groups))], [239, 1, 240])
        self.assertEqual([names[i] for i in order[:239]], sorted(names[:239]))

    OWNED = [(lambda t: id3(2, 0, t), "MP3"), (lambda t: id3(3, 0, t), "MP3"), (lambda t: id3(3, 1, t), "MP3"), (lambda t: id3(4, 3, t), "MP3"),
             (flac, "FLA"), (ogg, "OGG"), (mp4, "M4A"), (ape, "APE"), (lambda t: ape(t, AUDIO * 20), "MP3"), (wma, "WMA"), (lambda t: riff(WAV_FORMAT, WAV_AUDIO, id3_chunk(3, 0, t)), "WAV")]

    def albums(self, songs, make=lambda t: id3(3, 0, t), extension="MP3", first=()):
        """The songs of each album in the list, for (album, album artist or "") songs. The tags in first come before the others."""
        files = []
        for i, (album, owner) in enumerate(songs):
            tags = {"title": "T%03d" % i, "artist": "Singer %d" % i, "album": album, "genre": "Rock", "track": str(i + 1), "disc": "1", "owner": owner}
            tags = {k: tags[k] for k in (*first, *(k for k in tags if k not in first)) if tags[k]}
            files.append(("x", extension, make(tags)))
        _, order, groups = self.scan(files)
        return [tuple(i for i in order if groups[i] == n) for n in sorted(set(groups))]

    def test_albums_with_one_name_by_different_artists(self):
        for make, extension in self.OWNED:
            for name in ("Greatest Hits", "Live"):
                for first in ((), ("owner",), ("disc", "owner")):
                    with self.subTest(extension=extension, name=name, first=first):
                        albums = self.albums([(name, "Queen"), (name, "Abba"), (name, "Queen"), (name, "Abba"), ("Zed", "Abba")], make, extension, first)
                        self.assertEqual(sorted(albums), [(0, 2), (1, 3), (4,)])

    def test_album_artists_that_start_alike(self):
        for make, extension in self.OWNED:
            with self.subTest(extension=extension):
                self.assertEqual(len(self.albums([("Hits", "The Rolling Stones"), ("Hits", "The Rolling Band")], make, extension)), 2)
                self.assertEqual(len(self.albums([("Hits", "A" * 24 + "B"), ("Hits", "A" * 24 + "C")], make, extension)), 2)

    def test_a_compilation_is_one_album(self):
        self.assertEqual(self.albums([("Party Mix", "Various Artists")] * 4), [(0, 1, 2, 3)])

    def test_albums_without_an_album_artist(self):
        """Songs without one join the album with their name, as in stock."""
        for owners in (("", "", ""), ("", "Abba", "Abba"), ("Abba", "", "ABBA"), ("Abba", "Abba", "")):
            with self.subTest(owners=owners):
                self.assertEqual(self.albums([("Gold", owner) for owner in owners]), [(0, 1, 2)])
        self.assertEqual(sorted(self.albums([("Gold", owner) for owner in ("", "Abba", "Queen", "")])), [(0, 1, 3), (2,)])

    def test_album_artist_in_different_encodings(self):
        """One-byte text, UTF-16 and FLAC tags of the same artist give one album."""
        makes = [(lambda t: id3(3, 0, t), "MP3"), (lambda t: id3(3, 1, t), "MP3"), (flac, "FLA"), (mp4, "M4A")]
        for owner in ("Earth, Wind & Fire and Friends", "Abba", "AC/DC"):
            tags = {"title": "T", "album": "Gold", "owner": owner}
            _, _, groups = self.scan([("x", extension, make(tags)) for make, extension in makes])
            self.assertEqual(set(groups), {0})

    def test_album_artist_names_in_ape_tags(self):
        for name in ("ALBUM ARTIST", "albumartist", "Album Artists", "Album Art", "Album"):
            songs = [("Live", "Queen"), ("Live", "Abba"), ("Live", "Queen")]
            albums = self.albums(songs, lambda t: ape(t, owner=name), "APE")
            self.assertEqual(sorted(albums), [(0, 2), (1,)] if name.lower().endswith("artist") else [(0, 1, 2)])

    def test_album_artist_alone_in_an_ape_tag(self):
        """The ID3v1 texts still count, because the tag has no text to show."""
        records = self.scan([("x", "MP3", ape({"owner": "Abba"}, AUDIO * 20) + id3v1({"title": "Old", "artist": "Mi6", "album": "Gold", "track": "3"})[-128:])])[0]
        self.assertEqual(decode(records[0][:56]), "Old")

    def test_other_wma_names_are_no_album_artist(self):
        for name in ("WM/AlbumArtistSort", "WM/AlbumArtis"):
            old, new = ((n + "\0").encode("utf-16-le") for n in ("WM/AlbumArtist", name))
            make = lambda t: wma(t).replace(struct.pack("<H", len(old)) + old, struct.pack("<H", len(new)) + new)  # noqa: E731
            self.assertEqual(self.albums([("Live", "Queen"), ("Live", "Abba")], make, "WMA"), [(0, 1)])

    def test_accented_album_artists_in_different_formats(self):
        makes = [(lambda t: id3(3, 0, t), "MP3"), (lambda t: id3(3, 1, t), "MP3"), (lambda t: id3(4, 3, t), "MP3"), (flac, "FLA"), (ogg, "OGG"), (mp4, "M4A"), (ape, "APE"), (wma, "WMA")]
        for owner in ("Björk", "Émilie Simon", "Sigur Rós ÿé"):
            tags = {"title": "Tt", "artist": "S", "album": "Gold", "track": "1", "owner": owner}
            records = self.scan([("x", extension, make(tags)) for make, extension in makes])[0]
            self.assertEqual(len({r[0xF4:0xF7] for r in records}), 1, owner)
        numbers = set()
        for owner in ("Кино 日本", "DJ 🎵 One", "DJ 🎶 One", "🎵🎵🎵🎵🎵🎵🎵", "abcdefgh🎵i", "abcdefghi🎵j", "abcdefghijk🎵"):
            tags["owner"] = owner
            records = self.scan([("x", extension, make(tags)) for make, extension in makes[1:]])[0]
            found = {r[0xF4:0xF7] for r in records}
            self.assertEqual(len(found), 1, owner)
            numbers |= found
        self.assertEqual(len(numbers), 7)

    def test_spaces_around_an_album_artist(self):
        songs = [("x", extension, make({"title": "Tt", "album": "Gold", "owner": owner})) for make, extension in self.OWNED for owner in ("Queen", " Queen", "Queen ", "  Queen  ")]
        self.assertEqual(len({r[0xF4:0xF7] for r in self.scan(songs)[0]}), 1)
        songs = [("x", extension, make({"title": "Tt", "album": "Gold", "owner": owner})) for make, extension in self.OWNED for owner in (" Queen", " Quiet")]
        self.assertEqual(len({r[0xF4:0xF7] for r in self.scan(songs)[0]}), 2)

    def test_blank_album_artists_do_not_count(self):
        for make, extension in self.OWNED:
            for owner in ("", " "):
                record = self.scan([("x", extension, make({"title": "Tt", "album": "Gold", "owner": owner}))])[0][0]
                self.assertEqual(record[0xF4:0xF7], bytes(3), (extension, owner))

    def test_album_artist_with_a_space_or_in_small_letters(self):
        for name in (b"ALBUM ARTIST", b"Album Artist", b"albumartist"):
            def make(tags):
                data = comments(tags)
                line = b"ALBUMARTIST=" + tags["owner"].encode()
                new = name + line[11:]
                data = data.replace(struct.pack("<I", len(line)) + line, struct.pack("<I", len(new)) + new)
                return b"fLaC\0\0\0\x22" + bytes(34) + b"\x84" + struct.pack(">I", len(data))[1:] + data + bytes(2000)
            with self.subTest(name=name):
                self.assertEqual(sorted(self.albums([("Live", "Queen"), ("Live", "Abba"), ("Live", "Queen")], make, "FLA")), [(0, 2), (1,)])

    def test_the_album_artist_changes_no_other_field(self):
        for make, extension in self.OWNED:
            for disc in ("1", "2"):
                tags = {"title": "Song", "artist": "Singer", "album": "Gold", "genre": "Rock", "track": "4", "disc": disc}
                plain, owned = (self.scan([("x", extension, make(t))])[0][0] for t in (tags, dict(tags, owner="Abba")))
                with self.subTest(extension=extension, disc=disc):
                    self.assertEqual(plain[:0x9C] + plain[0xF8:], owned[:0x9C] + owned[0xF8:])
                    self.assertEqual(plain[0xF4:0xF7], bytes(3))
                    self.assertNotEqual(owned[0xF4:0xF7], bytes(3))

    def test_album_artist_behind_long_lyrics(self):
        for make, extension in ((flac, "FLA"), (ogg, "OGG")):
            tags = {"title": "Song", "album": "Gold", "owner": "Abba"}
            plain, long = (self.scan([("x", extension, make(t))])[0][0] for t in (tags, {"lyrics": "x" * 1020, **tags}))
            self.assertEqual(plain, long)

    def test_a_song_does_not_keep_the_album_artist_of_the_one_before(self):
        songs = [{"title": "A", "album": "Gold", "owner": "Abba", "disc": "2", "track": "3"}, {"title": "B", "album": "Gold", "track": "1"}]
        for make, extension in self.OWNED:
            with self.subTest(extension=extension):
                records = self.scan([("x", extension, make(t)) for t in songs])[0]
                self.assertEqual(records[1][0xF4:0xFA], bytes(6))
                self.assertEqual(records[1][0x9A], 1)
        records = self.scan([("x", "MP3", id3(3, 0, songs[0])), ("Song", "XYZ", b"")])[0]
        self.assertEqual(records[1][0xF4:0xF7], bytes(3))

    def test_track_order_in_a_large_library(self):
        """The sort has another memory layout for more than 2,048 songs."""
        def misplaced(apps):
            files = [("%04d" % i, "MP3", id3(3, 0, {"title": "T%04d" % i, "artist": "Q", "album": ("A%05d" if i < 2000 else "Greatest %d") % (i // 10),
                                                    "track": str(110 - i % 10)})) for i in range(2060)]
            _, order, albums = self.scan(files, apps)
            self.assertEqual(albums, tuple(i // 10 for i in range(2060)))
            return {a // 10 for a, b in zip(order, order[1:]) if a // 10 == b // 10 and a < b}

        self.assertEqual(misplaced(PATCHED_APPS), set())


class Engine(Player):
    """The playback engine, as it starts songs and checks on them four times a second."""

    STATE, SONG, TASKS, LINK, PACKETS, REQUEST = 0x20090C, 0x200938, 0x202F8C, 0x202FBC, 0x304E00, 0x10E527

    FIELDS = 0x200A64

    def __init__(self, apps):
        super().__init__("mengine.ap", apps["mengine.ap"])
        self.patched = apps is PATCHED_APPS
        self.uc.mem_map(0x304000, 0x1000)
        self.uc.mem_write(self.PACKETS, b"\xee" * 0x100)
        self.settings(0, 2)
        self.battery(5)
        self.log, self.status, self.status_2, self.elapsed, self.opens = [], 1, 0, 0, 0
        for pointer, value in ((0x200804, 0x99), (0x200840, self.STATE), (0x200844, self.STATE + 4), (0x20083C, self.SONG)):
            self.uc.mem_write(pointer, struct.pack("<I", value))
        self.hooks = {0x1A0B1908: self.leave, 0x1A551760: self.post, 0x1D031F88: self.open, 0x1D031F48: lambda: self.ret(1)}

    def leave(self):
        self.uc.reg_write(UC_ARM_REG_PC, STOP | 1)

    def open(self):
        self.opens += 1
        self.ret(1)

    def post(self):
        task, message, *_ = self.args()
        assert task == 0x1D
        number, value = struct.unpack(">IH", self.uc.mem_read(message, 4)[::-1] + self.uc.mem_read(message + 4, 2))
        self.log.append((number, value, self.packets()) if number == 0x332B else (number, value))
        self.ret(1)

    def packets(self):
        """The text and numbers in the packets that btengine.ap sends to the module."""
        raw = bytes(self.uc.mem_read(self.PACKETS, 0x100))
        assert raw[0xFC:] == b"\xee" * 4
        artist, genre = (0xC7, raw[0x8D:0xC1]) if self.patched else (0xA7, raw[0x8D:0xA1])
        texts = [x.split(b"\0")[0].decode() for x in (raw[5:77], raw[artist:artist + 52], raw[0x53:0x87], genre[:-2])]
        return (*texts, *genre[-2:])

    def settings(self, *values):
        """Set or return shuffle (0 or 16) and repeat (0 to 5)."""
        if values:
            self.uc.mem_write(self.STATE + 0x2F, bytes(values))
        return tuple(self.uc.mem_read(self.STATE + 0x2F, 2))

    def battery(self, level, charger=0):
        self.uc.mem_write(self.LINK + 0xD, bytes([charger, level]))

    def connect(self, on=True):
        self.uc.mem_write(self.TASKS + 0x24, b"\1")
        self.uc.mem_write(self.LINK + 0x12, bytes([2 * on]))

    def start(self, data, extension="MP3", mode=0, seconds=200, stored=0):
        self.data, self.pos, self.elapsed, self.log = data, 0, 0, []
        self.uc.mem_write(self.STATE, b"\0")
        self.uc.mem_write(self.STATE + 4, struct.pack("<I", stored))
        self.uc.mem_write(self.STATE + 0x14, struct.pack("<I", seconds * 1000 + 999))
        self.uc.mem_write(self.SONG + 0x3C, extension.encode().ljust(4, b"\0"))
        self.uc.reg_write(UC_ARM_REG_R4, mode)
        self.call(0x1A0B1890)
        return self.log

    def poll(self, elapsed, state=2):
        self.uc.mem_write(self.STATE, bytes([state]))
        self.elapsed, self.log = elapsed, []
        self.call(0x110A70)
        return self.log


@unittest.skipUnless(READY, "needs firmware/m3pl-20250704.fw, arm-none-eabi binutils and unicorn")
class TestBluetooth(unittest.TestCase):
    INFO = ("Stupid Little Things", "Mi6", "Alcoholiday", "Unknown")

    def setUp(self):
        self.engine = Engine(PATCHED_APPS)

    def numbers(self, data, extension="MP3"):
        (_, _, info), *_ = self.engine.start(data, extension)
        self.assertEqual(info[0], TAGS["title"])
        return info[4:]

    def test_stock_sends_no_track_number_and_nothing_on_connecting(self):
        engine = Engine(STOCK_APPS)
        engine.connect()
        ((_, _, info),) = engine.start(id3(3, 0, TAGS))
        self.assertEqual(info[1:], ("Mi6", "Alcoholiday", "Unknown Ge", 0, 0))
        engine = Engine(STOCK_APPS)
        engine.start(id3(3, 0, TAGS))
        engine.connect()
        self.assertEqual(engine.poll(5000), [])

    def test_song_start_while_connected(self):
        self.engine.connect()
        self.assertEqual(self.engine.start(id3(3, 1, TAGS)), [(0x332B, 200, (*self.INFO, 3, 12)), (0x332C, 0xFF82), (0x332C, 0)])
        self.assertEqual([self.engine.poll(ms) for ms in range(250, 9000, 250)], [[]] * 35)

    def test_a_new_song_does_not_start_at_the_stored_time(self):
        self.engine.connect()
        for mode, want in ((0, 0), (1, 4)):  # from its beginning, at a position
            self.assertIn((0x332C, want), self.engine.start(id3(3, 1, TAGS), mode=mode, stored=4300))
            self.assertEqual([e for e in self.engine.log if e[0] == 0x332C], [(0x332C, 0xFF82), (0x332C, want)])

    def test_receiver_connects_during_a_song(self):
        self.assertEqual(self.engine.start(id3(3, 1, TAGS)), [])
        self.assertEqual(self.engine.poll(60000), [])
        self.engine.connect()
        opens = self.engine.opens
        for _ in range(2):
            self.assertEqual(self.engine.poll(61700), [(0x332B, 200, (*self.INFO, 3, 12)), (0x332C, 0xFF82), (0x332C, 61)])
            self.assertEqual(self.engine.poll(61950), [])
            self.engine.connect(False)
            self.assertEqual(self.engine.poll(62200), [])
            self.engine.connect()
        self.assertEqual(self.engine.opens, opens, "the file must not be opened during playback")

    def test_receiver_connects_while_paused_or_stopped(self):
        """The engine's states: 0 stopped, 1 paused, 2 playing, 3 seeking, 4 fast forward or rewind."""
        self.engine.start(id3(3, 1, TAGS))
        self.engine.poll(30000)
        self.engine.connect()
        self.assertEqual(self.engine.poll(30000, 0), [])
        self.assertEqual(self.engine.poll(30000, 1), [(0x332B, 200, (*self.INFO, 3, 12)), (0x332C, 0xFFA2), (0x332C, 30)])
        self.assertEqual(self.engine.poll(30000, 1), [])

    def test_wav_song(self):
        self.engine.connect()
        for chunk in (info_list(TAGS), id3_chunk(3, 1, TAGS)):
            log = self.engine.start(riff(WAV_FORMAT, WAV_AUDIO, chunk), "WAV")
            self.assertEqual(log[0], (0x332B, 200, (*self.INFO, 3, 12)))

    def test_bluetooth_engine_not_running(self):
        self.engine.connect()
        self.engine.uc.mem_write(self.engine.TASKS + 0x24, b"\0")
        self.assertEqual(self.engine.start(id3(3, 1, TAGS)), [])
        self.assertEqual(self.engine.poll(5000), [])

    def test_seeking(self):
        self.engine.connect()
        self.engine.start(id3(3, 1, TAGS))
        for ms, want in ((1000, []), (90500, [(0x332C, 90)]), (90750, []), (20000, [(0x332C, 20)]), (20250, [])):
            self.assertEqual(self.engine.poll(ms), want, ms)

    def request(self, value):
        self.engine.uc.mem_write(self.engine.REQUEST, bytes([value]))

    def test_changed_settings_and_pauses_are_reported(self):
        self.engine.connect()
        self.engine.start(id3(3, 1, TAGS))
        for shuffle, repeat, state, want in ((16, 2, 2, 0xFF92), (16, 0, 2, 0xFF90), (0, 1, 2, 0xFF81), (0, 3, 2, 0xFF80), (0, 4, 2, 0xFF82),
                                             (0, 5, 2, 0xFF80), (0, 5, 1, 0xFFA0), (0, 5, 3, 0xFF80), (0, 1, 4, 0xFF81)):
            self.engine.settings(shuffle, repeat)
            self.assertEqual(self.engine.poll(1000, state), [(0x332C, want), (0x332C, 1)])
            self.assertEqual(self.engine.poll(1250, state), [])

    def test_battery_status(self):
        """AVRCP: 0 normal, 1 warning, 2 critical, 3 external power, 4 full, in the bits 2, 3 and 6."""
        self.engine.connect()
        self.engine.start(id3(3, 1, TAGS))
        for level, charger, want in ((4, 0, None), (3, 0, None), (2, 0, None), (1, 0, 0xFF86), (0, 0, 0xFF8A), (0, 1, 0xFF8E), (3, 1, None),
                                     (5, 2, 0xFFC2), (5, 0, 0xFF82)):
            self.engine.battery(level, charger)
            self.assertEqual(self.engine.poll(1000), [(0x332C, want), (0x332C, 1)] if want else [], (level, charger))
            self.assertEqual(self.engine.poll(1000), [])

    def test_a_receiver_changes_the_settings(self):
        self.engine.connect()
        self.engine.start(id3(3, 1, TAGS))
        for key in (0x80, 0x91, 0x82, 0x90, 0x81, 0x92):
            other = 2 if key & 3 == 1 else 1
            self.engine.settings(0, other)
            self.engine.poll(1000)
            self.request(key)
            self.assertEqual(self.engine.poll(1000), [(0x332C, 0xFF00 | key), (0x332C, 1)])
            self.assertEqual(self.engine.settings(), (key & 16, key & 3))
            self.engine.settings(0, other)
            self.assertEqual(self.engine.poll(1000), [(0x332C, 0xFF80 | other), (0x332C, 1)], "each request is applied once")
        for key in set(range(256)) - {0x80, 0x81, 0x82, 0x90, 0x91, 0x92}:
            self.request(key)
            self.assertEqual((self.engine.poll(1000), self.engine.settings()), ([], (0, other)), key)

    def test_a_receiver_changes_the_settings_of_a_folder(self):
        """A folder that plays from the file browser has its own numbers: 4 for all, 5 for off."""
        self.engine.connect()
        self.engine.start(id3(3, 1, TAGS))
        for browser, before in ((1, 0), (1, 4), (0, 4), (0, 5)):
            for key, want in ((0x80, 5), (0x81, 1), (0x92, 4)):
                self.engine.uc.mem_write(self.engine.LINK + 0x17, bytes([browser]))
                self.engine.settings(0, before)
                self.request(key)
                self.engine.poll(1000)
                self.assertEqual(self.engine.settings(), (key & 16, want))
                self.assertEqual(self.engine.uc.mem_read(self.engine.FIELDS + 0x2A, 1)[0], key)

    def test_the_open_app_gets_the_choice(self):
        """music.ap and setting.ap keep their own copy. The music screen also has to draw its icon again."""
        for app, magic, pointer in (("music.ap", 0x55AA, 0x200488), ("setting.ap", 0x55AA, 0x200488), ("music.ap", 0, 0x200488),
                                    ("mainmenu.AP", 0, 0x200488), ("playlist.ap", 0x55AA, 0x200234)):
            with self.subTest(app=app, magic=magic, pointer=pointer):
                engine = self.engine = Engine(PATCHED_APPS)
                code, size, address = struct.unpack_from("<3I", STOCK_APPS[app], 8)
                engine.uc.mem_write(address, STOCK_APPS[app][code:code + min(size, 0x800)])
                before = bytearray(b"\x11" * 0x700)
                struct.pack_into("<H", before, 0x488, magic)
                engine.uc.mem_write(0x200000, bytes(before))
                engine.uc.mem_write(0x202F88, struct.pack("<I", pointer))
                engine.connect()
                engine.start(id3(3, 1, TAGS))
                self.request(0x91)
                engine.poll(1000)
                self.assertEqual(engine.settings(), (16, 1))
                if (magic, pointer) == (0x55AA, 0x200488):
                    before[0x4B5:0x4B7] = b"\x01\x10"
                    if app == "music.ap":
                        before[3], before[0xA], before[0x1D] = 1, 0, 0x13
                self.assertEqual(engine.uc.mem_read(0x200000, 0x700), before)

    def test_apps_load_a_choice_made_before_they_open(self):
        """Without one they keep the stored settings, as in the stock code."""
        for app, load, storage in (("music.ap", 0x18021520, 0x1102B0), ("setting.ap", 0x18021128, 0x110150)):
            for engine_type, chosen in itertools.product((0, 1, 2), (0, 1)):
                with self.subTest(app=app, engine_type=engine_type, chosen=chosen):
                    memory = []
                    for apps in (STOCK_APPS, PATCHED_APPS):
                        player = Player(app, apps[app])

                        def read(p=player):
                            to, key, size, function = p.args()
                            if function == 0x12:
                                p.uc.mem_write(to, struct.pack("<H", 0x55AA) + bytes(range(2, size)))
                            p.ret()

                        player.hooks = {storage: read}
                        player.uc.mem_write(Engine.LINK, bytes([engine_type]))
                        player.uc.mem_write(Engine.STATE + 0x2F, b"\x10\4")
                        player.uc.mem_write(Engine.FIELDS + 0x2B, bytes([chosen]))
                        player.call(load)
                        memory.append(bytearray(player.uc.mem_read(0x200000, 0x3000)))
                    if engine_type == chosen == 1:
                        memory[0][0x4B5:0x4B7] = b"\4\x10"
                        if app == "music.ap":
                            memory[0][0x53] = 0x10
                    self.assertEqual(*memory)

    def test_the_choice_is_used_when_the_song_ends(self):
        self.engine.connect()
        self.engine.start(id3(3, 1, TAGS))
        self.request(0x91)
        self.engine.poll(1000)
        modes = []
        self.engine.hooks[0x1D031E88] = lambda: (modes.append(self.engine.args()[0]), self.engine.ret())
        self.engine.hooks[0x1A11175C] = self.engine.hooks[0x1A5B1600] = self.engine.ret
        self.engine.call(0x1A0B1A10, 0)
        self.assertEqual(modes, [0x11])

    def test_keys_in_the_bluetooth_engine(self):
        """The five keys work as in the stock code, any other number goes to the playback engine."""
        for key in range(256):
            engine = Player("btengine.ap", PATCHED_APPS["btengine.ap"])
            engine.uc.mem_write(0x10E50C, struct.pack("<I", 0x209000))
            engine.uc.mem_write(0x209000, b"\xff")
            engine.uc.mem_write(0x20A000, bytes(8) + bytes([key]))
            engine.uc.reg_write(UC_ARM_REG_R4, 0x20A000)
            engine.hooks = {0x10F46A: lambda e=engine: e.uc.reg_write(UC_ARM_REG_PC, STOP | 1)}
            engine.call(0x10EE12)
            keys = {0x44: 1, 0x45: 0, 0x46: 2, 0x4B: 3, 0x4C: 4}
            got = engine.uc.mem_read(0x209000, 1)[0], engine.uc.mem_read(Engine.REQUEST, 1)[0]
            self.assertEqual(got, (keys[key], 0) if key in keys else (0xFF, key), key)

    def test_volume_of_the_receiver(self):
        """Event 5 takes over the receiver's level, event 8 sends the player's. Stock also sends it at the first zero after other levels."""
        def events(apps, levels):
            engine, got = Player("btengine.ap", apps["btengine.ap"]), []
            engine.uc.mem_write(0x10E50C, struct.pack("<I", 0x209000))
            engine.uc.mem_write(0x10E529, b"\1")  # set by a new connection
            for level in levels:
                engine.uc.mem_write(0x209000, b"\xff\0\0\xff\xff")
                engine.uc.mem_write(0x20A000, bytes(7) + bytes([0x26, level]))
                engine.call(0x10ED84, 0x20A000)
                got.append(engine.uc.mem_read(0x209000, 1)[0])
            return got

        self.assertEqual(events(STOCK_APPS, (64, 80, 0, 80, 0)), [5, 5, 8, 5, 5])
        self.assertEqual(events(PATCHED_APPS, (64, 80, 0, 80, 0)), [5, 5, 5, 5, 5])
        for apps in (STOCK_APPS, PATCHED_APPS):
            self.assertEqual(events(apps, (0, 80, 0, 0x80)), [8, 5, 5, 0xFF])

    def test_every_way_to_start_a_song(self):
        """The decoder gets the same commands as from the stock code, and the new song's tags are sent."""
        for mode in range(4):
            with self.subTest(mode=mode):
                stock, patched = Engine(STOCK_APPS), Engine(PATCHED_APPS)
                results = []
                for engine in (stock, patched):
                    engine.uc.mem_write(engine.STATE + 0xFC, struct.pack("<3I", 7, 8, 9))
                    engine.connect()
                    engine.start(id3(3, 0, TAGS), mode=mode)
                    results.append(([e for e in engine.log if e[0] < 0x100], bytes(engine.uc.mem_read(engine.STATE, 1)),
                                    bytes(engine.uc.mem_read(engine.STATE + 0xFC, 12))))
                self.assertEqual(*results)
                self.assertEqual(patched.log[0], (0x332B, 200, (*self.INFO, 3, 12)))

    def test_track_numbers(self):
        for text, want in (("3", (3, 0)), ("03/09", (3, 9)), ("100/120", (100, 120)), ("255/255", (255, 255)), ("256/300", (0, 0)),
                           ("7/", (7, 0)), ("/9", (0, 9)), ("A1", (0, 0))):
            for version, encoding in ((2, 0), (3, 0), (3, 1), (4, 3)):
                with self.subTest(text=text, version=version, encoding=encoding):
                    self.engine.connect()
                    self.assertEqual(self.numbers(id3(version, encoding, dict(TAGS, track=text))), want)

    def test_track_numbers_in_other_formats(self):
        self.engine.connect()
        for data, extension in ((id3v1(TAGS), "MP3"), (flac(TAGS), "FLA"), (ogg(TAGS), "OGG"), (wma(dict(TAGS, track="3"), number=True), "WMA")):
            with self.subTest(extension=extension):
                self.assertEqual(self.numbers(data, extension), (3, 0))
        self.assertEqual(self.numbers(mp4(dict(TAGS, track="300")), "M4A"), (0, 0), "no byte of a number above 255")
        tags = {k: v for k, v in TAGS.items() if k != "track"}
        self.assertEqual(self.numbers(id3(3, 1, tags)), (0, 0), "left over from the song before")

    def test_number_of_tracks_in_other_formats(self):
        self.engine.connect()
        for make, extension in ((mp4, "M4A"), (wma, "WMA"), (ape, "APE")):
            for text, want in (("3/12", (3, 12)), ("100/120", (100, 120)), ("7", (7, 0)), ("255/256", (255, 0))):
                with self.subTest(extension=extension, text=text):
                    self.assertEqual(self.numbers(make(dict(TAGS, track=text)), extension), want)

    def test_number_of_tracks_in_a_comment_of_its_own(self):
        self.engine.connect()
        for make, extension in ((flac, "FLA"), (ogg, "OGG")):
            for name in ("TRACKTOTAL", "TOTALTRACKS", "TotalTracks"):
                for text, want in (("12", 12), ("012", 12), ("255", 255), ("256", 0), ("99999999999", 0), ("", 0), ("x", 0)):
                    with self.subTest(extension=extension, name=name, text=text):
                        self.assertEqual(self.numbers(make(TAGS | {name: text}), extension), (3, want))
                        self.assertEqual(self.numbers(make({name: text} | TAGS), extension), (3, want))
            for name in ("TRACKTOTALS", "TRACKTOTA", "TOTALDISCS", "T", "TOTALTRACK"):
                self.assertEqual(self.numbers(make(TAGS | {name: "12"}), extension), (3, 0), name)
            self.assertEqual(self.numbers(make(TAGS | {"total": "12"}), extension), (3, 12))
            self.assertEqual(self.numbers(make(TAGS), extension), (3, 0), "left over from the song before")
        for segments in range(1, 4):
            self.assertEqual(self.numbers(ogg(TAGS | {"LYRICS": "x" * 300, "total": "12"}, segments), "OGG"), (3, 12), segments)

    def test_genres(self):
        def genre(data, extension="MP3"):
            return self.engine.start(data, extension)[0][2][3:]

        self.engine.connect()
        for version, encoding in ((2, 0), (2, 1), (3, 0), (3, 1), (4, 0), (4, 1), (4, 3)):
            for text in ("Punk", "Café", "Alternative Rock", "Progressive Rock / Psychedelic Rock, Live"[:40]):
                with self.subTest(version=version, encoding=encoding, text=text):
                    self.assertEqual(genre(id3(version, encoding, dict(TAGS, genre=text))), (text, 3, 12))
        self.assertEqual(genre(id3(3, 0, TAGS)), ("Unknown", 3, 12), "left over from the song before")
        self.assertEqual(genre(flac(dict(TAGS, genre="Punk Rock")), "FLA"), ("Punk Rock", 3, 0))

    LONG = {key: (key + "-0123456789" * 20)[:200] for key in ("title", "artist", "album", "genre")} | {"track": "100/120"}

    def test_long_text_fills_its_packet(self):
        self.engine.connect()
        for data, extension, numbers in (
                (id3(2, 1, self.LONG), "MP3", (100, 120)), (id3(3, 0, self.LONG), "MP3", (100, 120)), (id3(3, 1, self.LONG), "MP3", (100, 120)),
                (id3(4, 3, self.LONG), "MP3", (100, 120)), (flac(self.LONG), "FLA", (100, 0)), (ogg(self.LONG), "OGG", (100, 0)),
                (ape(self.LONG), "APE", (100, 120)), (mp4(self.LONG), "M4A", (100, 120)), (wma(self.LONG), "WMA", (100, 120))):
            with self.subTest(extension=extension, head=data[:4]):
                want = tuple(self.LONG[key][:size] for key, size in (("title", 72), ("artist", 52), ("album", 52), ("genre", 40)))
                self.assertEqual(self.engine.start(data, extension)[0][2], (*want, *numbers))

    def test_long_text_across_sectors(self):
        self.engine.connect()
        for pad in range(0, 512, 14):
            tags = {"disc": "x" * (pad + 1)} | self.LONG
            info = self.engine.start(id3(3, 1, tags))[0][2]
            self.assertEqual(info[:4], tuple(self.LONG[k][:n] for k, n in (("title", 72), ("artist", 52), ("album", 52), ("genre", 40))), pad)

    def test_full_id3v1_fields_do_not_run_on(self):
        self.engine.connect()
        info = self.engine.start(id3v1(self.LONG | {"track": "3"}))[0][2]
        self.assertEqual(info[:3], tuple(self.LONG[k][:30] for k in ("title", "artist", "album")))

    def test_only_whole_characters_are_sent(self):
        self.engine.connect()
        for char in "é中":
            tags = dict.fromkeys(("title", "artist", "album", "genre"), "x" + char * 80)
            size = len(char.encode())
            for data, extension in ((id3(3, 1, tags), "MP3"), (id3(4, 3, tags), "MP3"), (flac(tags), "FLA")):
                with self.subTest(char=char, extension=extension):
                    info = self.engine.start(data, extension)[0][2]
                    self.assertEqual(info[:4], tuple("x" + char * n for n in (71 // size, 51 // size, 51 // size, 39 // size)))

    def test_utf8_with_a_byte_order_mark(self):
        self.engine.connect()
        for title in ("Jóga", "é" * 40):
            song = riff(WAV_FORMAT, (b"LIST", b"INFO" + riff((b"INAM", b"\xef\xbb\xbf" + title.encode()))[12:]), WAV_AUDIO)
            self.assertEqual(self.engine.start(song, "WAV")[0][2][0].encode()[:60], title.encode()[:60])
            song = id3_frames(3, {"title": title}, lambda v: b"\0\xef\xbb\xbf" + v.encode())
            self.assertEqual(self.engine.start(song)[0][2][0].encode()[:60], title.encode()[:60])

    def test_a_damaged_song_starts(self):
        """The stock engine reads tags only for a receiver, so without one it plays files its tag parser cannot end."""
        song = mp4(TAGS)
        cut = song[:song.index(b"moov") - 4] + struct.pack(">I", 10**6) + b"mdat" + b"\x7f" * 5000
        reads, file_system = [], self.engine._file_system
        self.engine._file_system = lambda *args: (reads.append(args), file_system(*args))
        self.assertEqual(Engine(STOCK_APPS).start(cut, "M4A"), [])
        self.assertEqual(self.engine.start(cut, "M4A"), [])
        self.assertLess(len(reads), 20, "stops at the end of the file, not at the limit of reads")
        self.engine.connect()
        self.engine.name = "Song.m4a"
        self.assertEqual(self.engine.start(cut, "M4A")[0][2][:3], ("Song.m4a", "Unknown Artist", "Unknown Album"))

    def test_packets_from_the_bluetooth_engine(self):
        """btengine.ap adds a header and a checksum around each text."""
        for apps, genre, artist in ((STOCK_APPS, (0x88, 20), 0xA2), (PATCHED_APPS, (0x88, 52), 0xC2)):
            engine, sent = Player("btengine.ap", apps["btengine.ap"]), []
            engine.uc.mem_map(0x304000, 0x1000)
            texts = bytes(range(1, 253))
            engine.uc.mem_write(0x304E00, texts)
            engine.hooks = {0x10ECB0: lambda e=engine, s=sent: (s.append(bytes(e.uc.mem_read(e.args()[0], e.args()[1]))), e.ret()),
                            0x10EC84: engine.ret, 0x10F6F4: engine.ret}
            engine.call(0x1E90FB9C, 200)
            want = [b"\0", b"\1\0\xc8"]
            for sub, (at, size) in ((2, (0, 72)), (3, (0x4E, 52)), (4, genre), (5, (artist, 52))):
                want.append(bytes([sub]) + texts[at + 5:at + 5 + size])
            self.assertEqual([p[4:-1] for p in sent], [*want, b"\xff"])
            for packet in sent:
                self.assertEqual((packet[0], packet[1] << 8 | packet[2], packet[3]), (0xAA, len(packet) - 4, 0x31))
                self.assertEqual(sum(packet[1:]) & 255, 0)
            self.assertEqual(bytes(engine.uc.mem_read(0x304EFC, 260)), bytes(260))

    def test_poll_otherwise_behaves_like_the_stock_code(self):
        for case in itertools.product(range(5), range(4), (0, 3), range(3), (1, 2), (0, 1), (0, 1)):
            state, status, kind, flag, mode, a, b = case
            runs = []
            for apps in (STOCK_APPS, PATCHED_APPS):
                engine = Engine(apps)
                calls = []
                for target in (0x1A0B1BBC, 0x1A0B1A10, 0x1A091600, 0x1A0B1C58):
                    engine.hooks[target] = lambda t=target: (calls.append((t, *engine.args()[:1])), engine.ret(1))
                engine.uc.mem_write(engine.SONG + 9, bytes([mode]))
                engine.uc.mem_write(engine.SONG + 4, bytes([kind]))
                engine.uc.mem_write(engine.STATE + 1, bytes([kind, flag]))
                engine.uc.mem_write(engine.LINK + 2, bytes([a]))
                engine.uc.mem_write(engine.LINK + 9, bytes([b]))
                engine.uc.mem_write(0x200828, struct.pack("<I", 0x209000))
                engine.status = status
                log = engine.poll(12345, state)
                runs.append((log, [c[0] for c in calls], bytes(engine.uc.mem_read(engine.STATE, 0x182)), bytes(engine.uc.mem_read(engine.LINK, 32))))
            self.assertEqual(*runs, case)


@unittest.skipUnless(READY, "needs firmware/m3pl-20250704.fw, arm-none-eabi binutils and unicorn")
class TestParity(unittest.TestCase):
    """The same tags give the same result in every format: on the Now Playing screen, in the library and over Bluetooth."""

    def with_total(make):  # these comments have the number of tracks in one of its own
        return lambda t: make(t | {"total": t["track"].split("/")[1]} if "track" in t else t)

    WIDE = [  # formats that declare their character set
        (lambda t: id3(2, 1, t), "MP3"), (lambda t: id3(3, 1, t), "MP3"), (lambda t: id3(4, 2, t), "MP3"), (lambda t: id3(4, 3, t), "MP3"),
        (lambda t: ape(t, AUDIO * 20), "MP3"), (with_total(flac), "FLA"), (with_total(ogg), "OGG"), (with_total(lambda t: ogg(t, 1)), "OGG"), (ape, "APE"), (mp4, "M4A"), (mp4, "AAC"), (wma, "WMA"),
        (lambda t: riff(WAV_FORMAT, WAV_AUDIO, id3_chunk(3, 1, t)), "WAV"),
    ]
    PLAIN = [(lambda t: id3(2, 0, t), "MP3"), (lambda t: id3(3, 0, t), "MP3"), (lambda t: riff(WAV_FORMAT, WAV_AUDIO, info_list(t)), "WAV")]
    LETTERS = "The quick brown fox jumps over the lazy dog and runs through the whole forest until the next morning comes, " * 2

    def outputs(self, make, extension, tags):
        data, kind = make(tags), {"MP3": MP3, "FLA": FLAC, "OGG": OGG, "APE": APE, "M4A": AAC, "AAC": AAC, "WMA": WMA, "WAV": WAV}[extension]
        playing = Player("music.ap", PATCHED_APPS["music.ap"]).read_tags("x", data, kind)[:3]
        record = Player("playlist.ap", PATCHED_APPS["playlist.ap"]).scan([("x", extension, data)])[0][0]
        library = [decode(record[at:at + size]) for at, size in ((0, 56), (0x38, 28), (0x54, 28), (0x70, 28))]
        engine = Engine(PATCHED_APPS)
        engine.connect()
        return playing, library, struct.unpack_from("<H", record, 0x9A)[0], engine.start(data, extension)[0][2]

    def check(self, tags, formats, want=None):
        want = want or self.outputs(*formats[0], tags)
        for make, extension in formats:
            with self.subTest(extension=extension, head=make(tags)[:5], title=tags["title"][:12]):
                self.assertEqual(self.outputs(make, extension, tags), want)
        return want

    def test_long_names(self):
        text = self.LETTERS
        tags = dict.fromkeys(("title", "artist", "album", "genre"), text) | {"track": "7/12"}
        self.check(tags, self.WIDE + self.PLAIN, ([text[:91], text[:51].rstrip(), text[:51].rstrip()], [text[:55].rstrip()] + [text[:27]] * 3, 7,
                                                  (text[:72], text[:52], text[:52], text[:40], 7, 12)))

    def test_short_names(self):
        self.check(dict(TAGS, genre="Trip Hop"), self.WIDE + self.PLAIN)

    def test_long_names_with_other_letters(self):
        for start, letters in (("", "é"), ("", "中"), ("x", "é中"), ("A" * 20, "é"), ("A" * 23, "中b"), ("A" * 24, "é"), ("A" * 30, "éb"), ("A" * 50, "éb")):
            text = (start + letters * 99)[:120]
            tags = dict.fromkeys(("title", "artist", "album", "genre"), text) | {"track": "7/12"}
            self.check(tags, self.WIDE)

    def test_long_names_with_western_accents(self):
        """Each letter takes one byte, as in a Latin-1 tag."""
        for start, letters in (("", "\xe9"), ("", "\xe9\xfc a"), ("The quick brown fox jum", "\xe9 and more "), ("A" * 50, "\xe9b"), ("", "\xa0\xff"),
                               ("Don\u2019t ", "\u201cstop\u201d \u2013 "), ("", "\u20ac\u0152\u017e\u0178\u2122"), ("A" * 50, "\u2026b")):
            text = (start + letters * 99)[:120]
            tags = dict.fromkeys(("title", "artist", "album", "genre"), text) | {"track": "7/12"}
            got = self.check(tags, self.WIDE + self.PLAIN)
            self.assertEqual([len(x) for x in got[1][1:]], [27] * 3)

    def test_a_long_accented_name_in_every_format_is_one_entry(self):
        for name in ("The Quick Brown \xe9l\xe8ve", "Don\u2019t Stop Me Now"):
            self.one_entry(name)

    def one_entry(self, name):
        tags = {"artist": name, "album": name, "genre": "Rock", "owner": name}
        files = [("x", extension, make(tags | {"title": "T%d" % i, "track": "%d/15" % (i + 1)})) for i, (make, extension) in enumerate(self.WIDE + self.PLAIN[:2])]
        player = Player("playlist.ap", PATCHED_APPS["playlist.ap"])
        _, order, _ = player.scan(files)
        self.assertEqual(order, tuple(range(len(files))))
        for field in ("album", "artist", "genre"):
            self.assertEqual(set(player.lists[field][1]), {0}, field)

    def test_accents_in_other_menu_languages(self):
        """A letter takes one byte only if it means the same in the code page of the menu."""
        for code_page, text, wide in (("cp1252", "\xe9\xfe", False), ("cp1254", "\xe9", False), ("cp1254", "\xe9\xfe", True), ("cp1251", "\xe9", True), ("gbk", "\xe9", True),
                                      ("cp1252", "\u2019\u0160", False), ("cp1251", "\u2019", False), ("cp1251", "\u0160", True), ("gbk", "\u2019", True), ("gbk", "\u20ac5", True)):
            for make, extension in self.WIDE:
                player = Player("playlist.ap", PATCHED_APPS["playlist.ap"])
                player.code_page = code_page
                title = player.scan([("x", extension, make(TAGS | {"title": text}))])[0][0][:56]
                self.assertEqual((title[:2] == b"\xff\xfe", decode(title)), (wide, text), (code_page, extension))

    def test_control_characters_in_place_of_windows_letters(self):
        """A program that takes the Windows bytes in a Latin-1 tag for Latin-1 writes these to other formats."""
        self.check(dict.fromkeys(("title", "artist", "album", "genre"), "Don\x92t \x93stop\x94"), self.WIDE, self.outputs(*self.WIDE[1], dict.fromkeys(("title", "artist", "album", "genre"), "Don\u2019t \u201cstop\u201d")))

    def test_windows_letters_before_other_letters(self):
        """The text becomes UTF-16 at the first letter that needs it."""
        for name in ("Don\u2019t \u6771", "\u20ac\u017e\xe9\u6771", "\u201cA\u201d \u041a"):
            got = self.check(dict.fromkeys(("title", "artist", "album", "genre"), name), self.WIDE)
            self.assertEqual((got[0], got[1], got[3][:4]), ([name] * 3, [name] * 4, (name,) * 4))

    def test_genre_numbers(self):
        for genre, want in (("17", "Rock"), ("(17)", "Rock"), ("(17)Grunge", "Rock"), ("(4)(17)", "Disco"), ("0", "Blues"), ("147", "Synthpop"), ("148", "148"),
                            ("(300)", "(300)"), ("80s Pop", "80s Pop"), ("(x)", "(x)"), ("()", "()"), ("(17", "(17"), ("1980", "1980"), ("99999999999", "99999999999")):
            with self.subTest(genre=genre):
                got = self.check(dict(TAGS, genre=genre), self.WIDE + self.PLAIN)
                self.assertEqual((got[1][3], got[3][3]), (want, want))

    def test_genre_names(self):
        for number, name in ((126, "Goa"), (127, "Drum&Bass"), (128, "Club-House"), (129, "Hardcore"), (137, "HeavyMetal"), (146, "JPop"), (147, "Synthpop")):
            for data in (id3v1(TAGS)[:-1] + bytes([number]), id3(3, 0, dict(TAGS, genre="(%d)" % number))):
                self.assertEqual(Player("music.ap", PATCHED_APPS["music.ap"]).read_tags("x", data, MP3)[3], name)

    def test_album_artists(self):
        """Every format gives the album artist the same number."""
        makes = [(make, extension) for make, extension in self.WIDE + self.PLAIN[:2]]
        for owner in ("  Abba and the others ", "Sigur R\xf3s og vinir", "  Sigur R\xf3s", "A" * 40, "A" * 10 + "\xe9" * 9):
            numbers = {}
            for make, extension in makes:
                record = Player("playlist.ap", PATCHED_APPS["playlist.ap"]).scan([("x", extension, make(TAGS | {"owner": owner}))])[0][0]
                numbers.setdefault(record[0xF4:0xF8], []).append((extension, make(TAGS)[:4]))
            self.assertEqual(len(numbers), 1, (owner, numbers))
            self.assertNotIn(bytes(4), numbers)

    def test_how_many_letters_of_an_album_artist_count(self):
        """25 in one-byte text, 11 in UTF-16."""
        for start in ("ABCDEFGHIJKLMNOPQRSTUVWX", "\xe0\xe8\xec\xf2\xf9\xe2\xea\xee\xf4\xfb\xe0\xe8\xec\xf2\xf9\xe2\xea\xee\xf4\xfb\xe0\xe8\xec\xf2", "\u6771\u4eac\u4e8b\u5909\u306e\u9577\u3044\u540d\u524d\u3067"):
            for make, extension in self.WIDE:
                record = [Player("playlist.ap", PATCHED_APPS["playlist.ap"]).scan([("x", extension, make(TAGS | {"owner": start + end}))])[0][0] for end in ("KL", "KM", "XL")]
                first, same, other = (r[0xF4:0xF8] for r in record)
                self.assertEqual(first, same)
                self.assertNotEqual(first, other)

    def test_the_first_of_several_album_artists_counts(self):
        def number(data, extension):
            return Player("playlist.ap", PATCHED_APPS["playlist.ap"]).scan([("x", extension, data)])[0][0][0xF4:0xF8]

        for make, extension, name in ((flac, "FLA", "AlbumArtist"), (ogg, "OGG", "ALBUM ARTIST"), (ape, "APE", "Album Artist")):
            self.assertEqual(number(make(TAGS | {"owner": "One", name: "Two"}), extension), number(make(TAGS | {"owner": "One"}), extension))

    def test_a_repeated_album_artist_or_disc_number(self):
        """The first one that is not blank counts, and the fields behind are still read."""
        def numbers(data, extension="MP3"):
            record = Player("playlist.ap", PATCHED_APPS["playlist.ap"]).scan([("x", extension, data)])[0][0]
            return record[0x9A:0x9C], record[0xF4:0xF8]

        tags = {"title": "T", "artist": "A", "album": "B", "genre": "Rock", "owner": "One", "disc": "2", "track": "7"}
        for version, owner, disc, track in ((2, b"TP2", b"TPA", b"TRK"), (3, b"TPE2", b"TPOS", b"TRCK")):
            data = id3(version, 0, tags)
            for name, text, before in ((owner, b"Two", track), (disc, b"5", track), (owner, b"", owner), (owner, b"  ", owner), (disc, b"", disc), (owner, b"", track), (disc, b"", track)):
                size = struct.pack(">I", len(text) + 1)
                frame = name + (size[1:] if version == 2 else size + b"\0\0") + b"\0" + text  # takes some of the 64 bytes behind the frames
                with self.subTest(version=version, name=name, text=text, before=before):
                    self.assertEqual(numbers(data.replace(before, frame + before, 1)), numbers(data))
        tags = {"title": "T", "owner": "One", "album": "Two", "track": "7"}
        self.assertEqual(numbers(mp4(tags).replace(b"\xa9alb", b"aART"), "M4A"), numbers(mp4({k: v for k, v in tags.items() if k != "album"}), "M4A"))
        tags = {"title": "T", "disc": "2", "track": "7"}
        self.assertEqual(numbers(mp4(tags).replace(b"trkn", b"disk"), "M4A"), numbers(mp4({"title": "T", "disc": "2"}), "M4A"))

    def test_numbers_out_of_range(self):
        self.check(dict(TAGS, genre="Trip Hop", track="0/12"), [x for x in self.WIDE if x[1] != "M4A"] + self.PLAIN)
        for disc in ("64", "99", "100", "255", "300"):
            self.check(dict(TAGS, genre="Trip Hop", disc=disc), [x for x in self.WIDE if x[1] != "WAV"])

    def test_library_names_end_with_a_whole_letter(self):
        for make, extension in self.WIDE:
            name = "12345678901\U0001f3b5 x"
            record = Player("playlist.ap", PATCHED_APPS["playlist.ap"]).scan([("x", extension, make(dict.fromkeys(("title", "artist", "album", "genre"), name)))])[0][0]
            self.assertEqual([decode(record[at:at + 28]) for at in (0x38, 0x54, 0x70)], [name[:11]] * 3)

    def test_a_letter_cut_at_the_end_of_a_wav_text(self):
        names = {"title": b"INAM", "artist": b"IART", "album": b"IPRD"}
        for codec, letter, end in (("utf-8", "\xe9", "\xe9"), ("utf-8", "\u4e2d", ""), ("latin1", "\xe9", "\xe9")):
            text = "x" * 50 + letter + "y" * 50
            data = riff(WAV_FORMAT, (b"LIST", b"INFO" + riff(*((name, text.encode(codec) + b"\0") for name in names.values()))[12:]), WAV_AUDIO)
            fields = Player("music.ap", PATCHED_APPS["music.ap"]).read_tags("x", data, WAV)
            self.assertEqual(fields[1:3], ["x" * 50 + end] * 2, codec)

    def test_missing_names(self):
        for key in ("title", "artist", "album", "genre", "track"):
            self.check({k: v for k, v in dict(TAGS, genre="Trip Hop").items() if k != key} | ({"title": ""} if key == "title" else {}), self.WIDE + self.PLAIN)


@unittest.skipUnless(READY, "needs firmware/m3pl-20250704.fw, arm-none-eabi binutils and unicorn")
class TestVolume(unittest.TestCase):
    """The apps keep a stored level. A receiver's report changes only the live one."""

    KEYS = {"music.ap": 0x18DA1C24, "mainmenu.AP": 0x18DA1BB8, "playlist.ap": 0x18DA1A0C, "setting.ap": 0x18DA1C24}
    SLIDER_CASE, SLIDER = 0x18DE1AAC, 0x18D21A00
    POINTER, LIVE, STORED = 0x202F88, 0x202FC3, 0x209000

    def player(self, app, apps, live, stored, limit):
        player = Player(app, apps[app])
        player.uc.mem_write(self.POINTER, struct.pack("<I", self.STORED))
        player.uc.mem_write(self.STORED + 0x10, bytes([limit, stored]))
        player.uc.mem_write(self.LIVE, bytes([live]))
        return player

    def press(self, app, apps, up, live, stored, limit=31):
        """(live, stored) after one press of a volume button."""
        player = self.player(app, apps, live, stored, limit)
        player.call(self.KEYS[app], up)
        return player.uc.mem_read(self.LIVE, 1)[0], player.uc.mem_read(self.STORED + 0x11, 1)[0]

    def slider(self, app, apps, live, stored, limit=31):
        """The slider's arguments, and the level it starts from."""
        player, got = self.player(app, apps, live, stored, limit), []
        player.hooks = {self.SLIDER: lambda: (got.extend(player.args()[:3]), player.uc.reg_write(UC_ARM_REG_PC, STOP | 1))}
        player.call(self.SLIDER_CASE)
        return got, player.uc.mem_read(self.STORED + 0x11, 1)[0]

    def test_buttons_continue_from_the_receivers_level(self):
        for app in self.KEYS:
            with self.subTest(app=app):
                self.assertEqual(self.press(app, STOCK_APPS, 1, live=12, stored=18), (19, 19))
                self.assertEqual(self.press(app, PATCHED_APPS, 1, live=12, stored=18), (13, 13))
                self.assertEqual(self.press(app, PATCHED_APPS, 0, live=12, stored=18), (11, 11))

    def test_buttons_are_unchanged_when_both_levels_match(self):
        for app, up, level, limit in itertools.product(self.KEYS, (0, 1), range(32), (20, 31)):
            if level <= limit:
                self.assertEqual(*(self.press(app, apps, up, level, level, limit) for apps in (STOCK_APPS, PATCHED_APPS)), (app, up, level, limit))

    def test_buttons_respect_the_volume_limit(self):
        """A receiver can be louder than the limit that the user has set for the player."""
        for app in self.KEYS:
            self.assertEqual([self.press(app, PATCHED_APPS, up, live=30, stored=10, limit=20) for up in (0, 1)], [(19, 19), (20, 20)], app)

    def test_slider_starts_from_the_receivers_level(self):
        arguments = [self.STORED + 0x11, self.STORED + 0x10, 0]
        for app in self.KEYS:
            with self.subTest(app=app):
                self.assertEqual(self.slider(app, STOCK_APPS, live=12, stored=18), (arguments, 18))
                self.assertEqual(self.slider(app, PATCHED_APPS, live=12, stored=18), (arguments, 12))
                self.assertEqual(self.slider(app, PATCHED_APPS, live=30, stored=18, limit=20), (arguments, 20))


@unittest.skipUnless(READY, "needs firmware/m3pl-20250704.fw, arm-none-eabi binutils and unicorn")
class TestVolumeSteps(unittest.TestCase):
    """btengine.ap turns the player's level into a volume (0x1e8afbb4) and a receiver's volume into a level (0x1e8afbca)."""

    def table(self, apps, function, values):
        player, got = Player("btengine.ap", apps["btengine.ap"]), []
        for value in values:
            player.call(function, value)
            got.append(player.args()[0])
        return got

    def test_the_nearest_level(self):
        """The module rounds in the same way, see TestVolumeSteps in test_module_avrcp.py."""
        want = [0] + [max(1, ((v + 1) * 31 + 64) >> 7) for v in range(1, 127)] + [31]
        self.assertEqual(self.table(PATCHED_APPS, 0x1E8AFBCA, range(128)), want)
        self.assertEqual([self.table(apps, 0x1E8AFBCA, [73, 64]) for apps in (STOCK_APPS, PATCHED_APPS)], [[17, 15], [18, 16]])

    def test_every_level_survives_a_round_trip(self):
        volumes = self.table(PATCHED_APPS, 0x1E8AFBB4, range(32))
        self.assertEqual(volumes, self.table(STOCK_APPS, 0x1E8AFBB4, range(32)))
        self.assertEqual(self.table(PATCHED_APPS, 0x1E8AFBCA, volumes), list(range(32)))


@unittest.skipUnless(READY, "needs firmware/m3pl-20250704.fw, arm-none-eabi binutils and unicorn")
class TestCodeTransport(unittest.TestCase):
    """btengine.ap stores a pairing code from the module, and sends the user's answer."""

    CODE, PACKET, MESSAGE = 0x10E54C, 0x10E5A2, 0x208000

    def receive(self, apps, command, payload):
        player = Player("btengine.ap", apps["btengine.ap"])
        player.uc.mem_write(self.PACKET + 4, struct.pack(">BHB", 0xAA, len(payload) + 1, command) + payload)
        player.call(0x10ED84, self.PACKET)
        return player.uc.mem_read(self.CODE, 4)

    def test_a_code_from_the_module(self):
        code = struct.pack("<I", 1 << 31 | 123456)
        self.assertEqual(self.receive(STOCK_APPS, 0x27, b"\0\0" + code), bytes(4))
        self.assertEqual(self.receive(PATCHED_APPS, 0x27, b"\0\0" + code), code)
        self.assertEqual(self.receive(PATCHED_APPS, 0x28, b"\0\0" + code), bytes(4))

    def message(self, apps, number, value, handler=0):
        """(packets to the module, result, replies to the sender) of one message to the engine; a handler is replaced."""
        player, sent, replies = Player("btengine.ap", apps["btengine.ap"]), [], []
        player.hooks = {0x10ECB0: lambda: (sent.append(bytes(player.uc.mem_read(player.args()[0], player.args()[1]))), player.ret()),
                        0x10EC84: player.ret, handler: lambda: (sent.append(handler), player.ret()),
                        0x1E8EFCC4: lambda: (replies.append(player.args()[:2]), player.ret())}
        player.uc.mem_write(self.MESSAGE, struct.pack("<II", number, value))
        player.call(0x1E8EFA2A, self.MESSAGE)
        return sent, player.args()[0], replies

    def test_the_answer(self):
        for value in range(3):
            body = bytes([0, 3, 0x31, 0x10, value])
            self.assertEqual(self.message(PATCHED_APPS, 0x331A, value), ([b"\xaa" + body + bytes([-sum(body) & 255])], 0, [[self.MESSAGE, 1]]))
        self.assertEqual(self.message(STOCK_APPS, 0x331A, 1), ([], 1, []))

    def test_the_handlers_around_it_still_work(self):
        for number, handler in ((0x3328, 0x1E84FDE0), (0x3329, 0x1E84FDF0), (0x3331, 0x1E84FB90), (0x3332, 0x1E84FBA0)):
            for apps in (STOCK_APPS, PATCHED_APPS):
                self.assertEqual(self.message(apps, number, 7, handler), ([handler], 0, [[self.MESSAGE, 1]]), hex(number))

    def test_command_6_is_unchanged(self):
        sent = []
        for apps in (STOCK_APPS, PATCHED_APPS):
            player = Player("btengine.ap", apps["btengine.ap"])
            player.hooks = {0x10ECB0: lambda: (sent.append(bytes(player.uc.mem_read(*player.args()[:2]))), player.ret()), 0x10EC84: lambda: player.ret(-1)}
            for value in (0, 5, 0xFF):
                player.call(0x1E88FA00, value)
                sent.append((player.args()[0], player.uc.mem_read(0x10E5DA + 0x10, 1)[0]))
        self.assertEqual(sent[:6], sent[6:])


@unittest.skipUnless(READY, "needs firmware/m3pl-20250704.fw, arm-none-eabi binutils and unicorn")
class TestPairingCode(unittest.TestCase):
    """bt.ap shows the code while it connects, and asks whether the receiver shows the same."""

    CODE, STATUS, CLOSED = 0x10E54C, 0x20001B, 0x20004B
    YES, NO, BACK = 0x8306, 0x8307, 0x8014
    CONNECT, PAIR = 0x180A1120, 0x180A14CC

    def run_app(self, answers=(), codes=(), result=None, start=CONNECT, apps=None):
        """The events of one connection. codes: {turn: code}; answers: one per question, None for 4 s without a press.
        result: (turn, status), 3 for connected and 2 for failed."""
        player = Player("bt.ap", (apps or PATCHED_APPS)["bt.ap"])
        uc, log, answers, codes = player.uc, [], list(answers), dict(codes)
        self.turns = 0

        def message():
            number, value = struct.unpack("<IB", uc.mem_read(player.args()[1], 5))
            log.append((hex(number), value))
            player.ret(1)

        def question():
            kind, box = player.args()[:2]
            style, text = struct.unpack("<II", uc.mem_read(box, 8))
            pointer, language, room = struct.unpack("<IBxH", uc.mem_read(text, 8))
            self.assertEqual((kind, style, language), (0x8002, 0xFFFF0300, 5))
            shown = bytes(uc.mem_read(pointer, room))
            log.append(shown[:shown.index(0)].decode())
            answer = answers.pop(0)
            uc.mem_write(self.CLOSED, bytes([answer is None]))
            player.ret(self.BACK if answer is None else answer)

        def turn():
            self.turns += 1
            if self.turns in codes:
                uc.mem_write(self.CODE, struct.pack("<I", 1 << 31 | codes[self.turns]))
            if result and self.turns == result[0]:
                uc.mem_write(self.STATUS, bytes([result[1]]))
            player.ret()

        def popup():
            log.append(("popup", player.args()[0]))
            player.ret()

        player.hooks = {0x18A41AC4: message, 0x18D61A3C: question, 0x180A15D0: turn, 0x1806102C: popup, 0x180A10AE: player.ret,
                        0x18A21B24: player.ret, 0x18A21AF8: player.ret, 0x18021020: player.ret, 0x180A15DA: player.ret}
        uc.mem_write(0x202F8C + 0x24, b"\1")
        uc.mem_write(0x2000F4 + 0xC, b"\5")
        uc.mem_write(0x200194 + 4, b"\7")
        uc.mem_write(self.CODE, struct.pack("<I", 1 << 31 | 999999))  # from an earlier connection
        uc.mem_write(self.STATUS, b"\1")
        once = player.hooks[0x18A21B24]

        def started():  # the app clears the status, and the engine sets it to 1 while it connects
            uc.mem_write(self.STATUS, b"\1")
            once()

        player.hooks[0x18A21B24] = started
        player.call(start)
        self.assertEqual(player.args()[0], 0x8012)
        return log

    START, ASKED = [("0x331a", 2), ("0x331b", 7)], "Bluetooth: 012345"
    WAITING, FAILED = ("popup", 27), ("popup", 3)

    def test_no_code(self):
        self.assertEqual(self.run_app(result=(50, 3)), self.START)

    def test_the_time_without_a_code_is_as_in_stock(self):
        stock, turns = self.run_app(apps=STOCK_APPS), self.turns
        self.assertEqual((self.run_app(), self.turns), ([self.START[0], *stock], turns))

    def test_yes(self):
        self.assertEqual(self.run_app([self.YES], {30: 12345}, (2000, 3)), [*self.START, self.ASKED, ("0x331a", 1), self.WAITING])

    def test_no(self):
        for answer in (self.NO, self.BACK, 0):
            log = self.run_app([answer], {30: 12345}, (60, 2))
            self.assertEqual(log, [*self.START, self.ASKED, ("0x331a", 0), self.FAILED], hex(answer))

    def test_the_question_stays_for_20_seconds(self):
        """The player closes each question after 4 seconds."""
        self.assertEqual(self.run_app([None, None, self.YES], {30: 12345}, (60, 3)), [*self.START, *[self.ASKED] * 3, ("0x331a", 1), self.WAITING])
        self.assertEqual(self.run_app([None] * 5, {30: 12345}, (60, 2)), [*self.START, *[self.ASKED] * 5, ("0x331a", 0), self.FAILED])

    def test_the_wait_after_yes_ends(self):
        log = self.run_app([self.YES], {30: 12345})
        self.assertEqual(log[-1], self.FAILED)
        self.assertIn(self.turns, range(2800, 2900))

    def test_a_new_code_is_asked_again(self):
        self.assertEqual(self.run_app([self.YES, self.YES], {30: 1, 40: 12345}, (60, 3)),
                         [*self.START, "Bluetooth: 000001", ("0x331a", 1), self.WAITING, self.ASKED, ("0x331a", 1), self.WAITING])

    def test_pairing_announces_before_it_connects(self):
        self.assertEqual(self.run_app(result=(50, 3), start=self.PAIR), [self.WAITING, ("0x331a", 2), ("0x3319", 7), *self.START])


@unittest.skipUnless(READY, "needs firmware/m3pl-20250704.fw, arm-none-eabi binutils and unicorn")
class TestPatch(unittest.TestCase):
    def test_backup_must_hold_the_stock_apps(self):
        files = [(name, data.ljust(len(data) + 100, b"\0")) for name, data in STOCK_APPS.items()]
        with mock.patch.object(pp.repack, "lfi_device_files", lambda lfi: files):
            pp.check_device(b"", STOCK_APPS)
            files[2] = (files[2][0], PATCHED_APPS[files[2][0]])
            with self.assertRaises(SystemExit):
                pp.check_device(b"", STOCK_APPS)

    def test_only_the_listed_places_change(self):
        for name, stock in STOCK_APPS.items():
            spans = list(zip(pp.READERS.get(name, ()), (pp.TITLE_LEN, 3)))
            spans += pp.CODE.get(name, ("", {}))[1].values()
            spans += [(offset, len(old)) for offset, (old, _) in {**pp.format_edits(name), **pp.ogg_edits(name, stock), **pp.id3_edits(name, stock), **pp.ape_edits(name, stock), **pp.wma_edits(name, stock), **pp.text_edits(name, stock)}.items()] if name in pp.READERS else []
            spans += [(offset, len(old)) for offset, (old, _) in pp.volume_edits(name).items()] if name in pp.VOLUME else []
            spans += [(offset, len(old)) for offset, (old, _) in pp.DATA.get(name, {}).items()]
            changed = [i for i, (a, b) in enumerate(zip(stock, PATCHED_APPS[name])) if a != b]
            self.assertEqual(len(stock), len(PATCHED_APPS[name]))
            self.assertTrue(all(any(o <= i < o + n for o, n in spans) for i in changed))


class TestTool(unittest.TestCase):
    def test_an_existing_directory_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as out:
            run = subprocess.run([sys.executable, pp.__file__, "no.fw", out, "--from-device", "no.bin"], capture_output=True, text=True)
            self.assertIn("%s exists" % out, run.stderr)


class TestVersion(unittest.TestCase):
    def test_version_is_replaced_in_place(self):
        config = bytearray(1536)
        struct.pack_into("<II", config, 16 + 0x94 * 8, 1300, 12)
        config[1300:1312] = b"AGP-M3-V1.0\0"
        new = pp.patch_version(bytes(config), "0.5.0")
        self.assertEqual(new[1300:1312], b"MDL-0.5.0\0\0\0")
        self.assertEqual((new[:1300], new[1312:]), (config[:1300], config[1312:]))
        self.assertEqual(pp.patch_version(bytes(config), "0.10.12")[1300:1312], b"MDL-0.10.12\0")
        for version in ("0.100.12", "", "a b"):
            with self.assertRaises(SystemExit):
                pp.patch_version(bytes(config), version)
        with self.assertRaises(SystemExit):
            pp.patch_version(new, "0.5.1")


if __name__ == "__main__":
    unittest.main()
