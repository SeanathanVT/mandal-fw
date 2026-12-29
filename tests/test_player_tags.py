"""Run the player's own tag reader and library scan, stock and patched, in an ARM emulator.

Needs the user-supplied firmware/m3pl-20250704.fw, the arm-none-eabi binutils
and `pip install unicorn`; skipped without them.
"""

import shutil
import struct
import sys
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
AAC, M4A, APE, FLAC, MP3, OGG, WMA, WAV = 1, 2, 3, 4, 5, 6, 7, 8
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
    ids = {"title": "TT2 TIT2", "artist": "TP1 TPE1", "album": "TAL TALB", "track": "TRK TRCK", "disc": "TPA TPOS"}
    codec = ("latin1", "utf-16", "utf-16-be", "utf-8")[encoding]
    body = b""
    for key, text in tags.items():
        data = bytes([encoding]) + text.encode(codec)
        name = ids[key].split()[version > 2].encode()
        size = synchsafe(len(data)) if version == 4 else struct.pack(">I", len(data))
        body += name + (size[1:] if version == 2 else size + b"\0\0") + data
    body += bytes(64)
    return b"ID3" + bytes([version, 0, 0]) + synchsafe(len(body)) + body + AUDIO * 20


def id3v1(tags):
    text = b"".join(tags[k].encode("latin1")[:30].ljust(30, b"\0") for k in ("title", "artist", "album"))
    return AUDIO * 20 + b"TAG" + text + b"2010" + bytes(29) + bytes([int(tags["track"].split("/")[0]), 43])


def comments(tags):
    names = {"track": "TRACKNUMBER", "disc": "DISCNUMBER"}
    lines = [("%s=%s" % (names.get(k, k), v.split("/")[0])).encode() for k, v in tags.items()]
    return struct.pack("<I4sI", 4, b"test", len(lines)) + b"".join(struct.pack("<I", len(x)) + x for x in lines)


def flac(tags):
    c = comments(tags)
    return b"fLaC\0\0\0\x22" + bytes(34) + b"\x84" + struct.pack(">I", len(c))[1:] + c + bytes(2000)


def ogg(tags):
    def page(data, number):
        lacing = bytes([255] * (len(data) // 255) + [len(data) % 255])
        return b"OggS\0" + bytes([2 * (not number)]) + bytes(8) + struct.pack("<III", 1, number, 0) + bytes([len(lacing)]) + lacing + data

    return page(b"\x01vorbis" + bytes(22), 0) + page(b"\x03vorbis" + comments(tags) + b"\x01", 1) + page(bytes(200), 2)


def ape(tags):
    items = b"".join(struct.pack("<II", len(v), 0) + k.capitalize().encode() + b"\0" + v.encode() for k, v in tags.items())

    def block(flags):
        return b"APETAGEX" + struct.pack("<IIII", 2000, len(items) + 32, len(tags), flags) + bytes(8)

    return b"MAC " + bytes(3000) + block(0xA0000000) + items + block(0x80000000)


def mp4(tags):
    def atom(name, data):
        return struct.pack(">I", len(data) + 8) + name + data

    names = {"title": b"\xa9nam", "artist": b"\xa9ART", "album": b"\xa9alb"}
    items = b"".join(atom(names[k], atom(b"data", struct.pack(">II", 1, 0) + v.encode())) for k, v in tags.items() if k in names)
    if "track" in tags:
        number = int(tags["track"].split("/")[0])
        items += atom(b"trkn", atom(b"data", struct.pack(">II4H", 0, 0, 0, number, 12, 0)))
    meta = atom(b"meta", bytes(4) + atom(b"hdlr", bytes(8) + b"mdirappl" + bytes(9)) + atom(b"ilst", items))
    return atom(b"ftyp", b"M4A " + bytes(12)) + atom(b"moov", atom(b"mvhd", bytes(100)) + atom(b"udta", meta)) + atom(b"mdat", bytes(2000))


def wma(tags):
    def text(s):
        return (s + "\0").encode("utf-16-le")

    def obj(guid, data):
        return bytes.fromhex(guid) + struct.pack("<Q", len(data) + 24) + data

    title, artist = text(tags["title"]), text(tags["artist"])
    extra = [("WM/AlbumTitle", tags["album"]), ("WM/TrackNumber", tags["track"].split("/")[0])]
    extra = b"".join(struct.pack("<H", len(text(n))) + text(n) + struct.pack("<HH", 0, len(text(v))) + text(v) for n, v in extra)
    body = obj("a1dcab8c47a9cf118ee400c00c205365", bytes(80))
    body += obj("3326b2758e66cf11a6d900aa0062ce6c", struct.pack("<5H", len(title), len(artist), 0, 0, 0) + title + artist)
    body += obj("40a4d0d207e3d21197f000a0c95ea850", b"\x02\0" + extra)
    return bytes.fromhex("3026b2758e66cf11a6d900aa0062ce6c") + struct.pack("<QIH", len(body) + 30, 3, 0x201) + body + bytes(2000)


def decode(raw):
    if raw[:2] == b"\xff\xfe":
        return raw[2:len(raw) // 2 * 2].decode("utf-16-le").split("\0")[0]
    return raw.split(b"\0")[0].decode("latin1")


# ---------------------------------------------------------------- emulator


class Player:
    """One app, with only the system calls and the storage helpers replaced."""

    def __init__(self, app, image):
        self.app, self.image, self.name, self.data, self.pos = app, image, "", b"", 0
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
        elif number == 0x10 and d == 2:
            x, y = uc.mem_read(a, c), uc.mem_read(b, c)
            self.ret(next((i - j for i, j in zip(x, y) if i != j), 0))
        elif number == 0x11:
            self._file_system(struct.unpack("<I", uc.mem_read(uc.reg_read(UC_ARM_REG_SP), 4))[0], b, c)
        elif number == 6 and d == 0x1A:  # UTF-16 to the code page of the menu language
            text = bytes(uc.mem_read(a, b // 2 * 2)).decode("utf-16-le", "replace").split("\0")[0]
            uc.mem_write(a, text.encode("cp1252", "replace") + b"\0")
            self.ret(1)
        else:
            raise AssertionError("system call %#x, function %#x" % (number, d))

    def _file_system(self, function, b, c):
        if function == 2:  # file name, as UTF-16 with a byte-order mark
            self.uc.mem_write(b, b"\xff\xfe" + self.name[:c - 2].encode("utf-16-le") + b"\0\0")
        elif function == 9:
            self.uc.mem_write(b, struct.pack("<I", len(self.data)))
        elif function == 0xB:
            offset = b - (b >> 31 << 32)
            self.pos = max(0, (0, self.pos, len(self.data))[c] + (-abs(offset) if c == 2 else offset))
        elif function == 0xD:
            chunk = self.data[self.pos:self.pos + c]
            self.uc.mem_write(b, chunk)
            self.pos += c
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
        library, queue = bytearray(), iter(files)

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
            library.extend(self.uc.mem_read(address, count * 512))
            self.uc.mem_write(0x200092, struct.pack("<H", self.u16(0x200092) + count))
            self.ret(1)

        def copy_sectors():
            to, source, length, _ = self.args()
            self.uc.mem_write(to, bytes(self.uc.mem_read(source, (length + 511) // 512 * 512)))
            self.ret(1)

        self.hooks = {0x110220: self.ret, 0x110628: next_file, 0x1102AC: write_sectors,
                      0x110720: copy_sectors, 0x110740: copy_sectors}
        for step in (0x18021398, 0x18021400, 0x18041234, 0x180813D4):  # clear, set up, read files, sort
            self.call(step)

        def index(table):
            return struct.unpack_from("<%dH" % len(files), library, 512 * self.u16(table + 2))

        records = [bytes(library[256 * i:256 * i + 256]) for i in range(len(files))]
        return records, index(0x200260), index(0x200278)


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
        (lambda t: id3(4, 3, t), "MP3"), (flac, "FLA"), (ape, "APE"),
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

    def test_disc_numbers(self):
        for make, extension in self.FORMATS:
            with self.subTest(extension=extension):
                files = self.album(make, extension, ("2", "1", "2", "1"), ("2/2", "2/2", "1/2", "1/2"))
                self.assertEqual(self.scan(files)[1], (3, 2, 1, 0))

    def test_the_file_name_orders_songs_without_a_track_tag(self):
        self.assertEqual(self.scan(self.album(ogg, "OGG", prefix="%02d - "))[1], (0, 1, 2, 3))
        self.assertEqual(self.scan(self.album(flac, "FLA", None, prefix="10%d - "))[1], (0, 1, 2, 3))

    def test_no_number_at_all_sorts_last_by_title(self):
        files = self.album(flac, "FLA", None) + [("x", "FLA", flac(dict(TAGS, title="Z", track="200")))]
        self.assertEqual(self.scan(files)[1], (4, 2, 3, 1, 0))

    def test_large_and_odd_track_numbers(self):
        files = self.album(lambda t: id3(3, 0, t), "MP3", ("130", "9999", "A1", "127"))
        records, order, _ = self.scan(files)
        self.assertEqual([r[0x9A] for r in records], [130, 254, 255, 127])
        self.assertEqual(order, (3, 0, 1, 2))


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
            spans = [(pp.APPS[name][1], pp.TITLE_LEN), (pp.APPS[name][2], 2)]
            if name == "playlist.ap":
                spans += [*pp.SCAN.values(), *((o, len(old)) for o, (old, _) in pp.SCAN_DATA.items())]
            changed = [i for i, (a, b) in enumerate(zip(stock, PATCHED_APPS[name])) if a != b]
            self.assertEqual(len(stock), len(PATCHED_APPS[name]))
            self.assertTrue(all(any(o <= i < o + n for o, n in spans) for i in changed))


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
