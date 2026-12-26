"""Run the patched Bluetooth module code in a MIPS emulator.

Needs the user-supplied firmware/ inputs named in tools/module_patch.py, the
mips64-linux-gnu toolchain and `pip install unicorn`; skipped without them.
"""

import itertools
import json
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import module_check
import module_dump
import module_patch as mp

try:
    from unicorn import (
        UC_ARCH_MIPS,
        UC_HOOK_CODE,
        UC_MODE_LITTLE_ENDIAN,
        UC_MODE_MIPS32,
        Uc,
    )
    from unicorn.mips_const import (
        UC_MIPS_REG_A0,
        UC_MIPS_REG_A1,
        UC_MIPS_REG_A2,
        UC_MIPS_REG_A3,
        UC_MIPS_REG_PC,
        UC_MIPS_REG_RA,
        UC_MIPS_REG_SP,
        UC_MIPS_REG_V0,
    )
except ImportError:
    Uc = None

READY = Uc and shutil.which("mips64-linux-gnu-gcc") and mp.STOCK.exists() and mp.MATRIX.exists()
SESSION, RING, STOP = 0xBFC40000, 0xBFC50000, 0xBFC7F800
WORK_QUEUE = 0xBFC293F8
RING_SIZE = 600


def p32(value):
    return struct.pack("<I", value & 0xFFFFFFFF)


def stock_and_matrix():
    return mp.STOCK.read_bytes(), json.loads(mp.MATRIX.read_text())["columns"]


class Module:
    """The patched image with only hardware, scheduler and allocator calls replaced."""

    def __init__(self, zephyr, reply_buffer=680, flash=b""):
        self.uc = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 + UC_MODE_LITTLE_ENDIAN)
        self.uc.mem_map(0x1F000000, 0x100000)
        self.uc.mem_write(0x1F000000, zephyr)
        self.uc.mem_map(0x1FC20000, 0x60000)
        self.vendor = struct.unpack_from("<I", zephyr, mp.VENDOR_PTR - mp.BASE)[0]
        self.reply_buffer, self.flash = reply_buffer, flash
        self.heap, self.live, self.acks, self.sent = 0xBFC60000, 0, 0, []
        self.app, self.messages = 0xBF099ED8, []  # "main"
        self.uc.hook_add(UC_HOOK_CODE, self._code)

    # Unicorn's CPU starts with the kernel segments mapped to the low 512 MB.
    def write(self, address, data):
        self.uc.mem_write(address & 0x1FFFFFFF, bytes(data))

    def read(self, address, size):
        return bytes(self.uc.mem_read(address & 0x1FFFFFFF, size))

    def word(self, address):
        return struct.unpack("<I", self.read(address, 4))[0]

    def _args(self):
        return [self.uc.reg_read(r) for r in (UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_A3)]

    def _return(self, value=0):
        self.uc.reg_write(UC_MIPS_REG_V0, value)
        self.uc.reg_write(UC_MIPS_REG_PC, self.uc.reg_read(UC_MIPS_REG_RA))

    def _code(self, uc, address, size, _):
        address = (address | 0xA0000000) & 0xFFFFFFFF
        a0, a1, a2, a3 = self._args()
        if address == 0xBF015384:  # z_malloc
            self.live += 1
            self._return(self.heap)
            self.heap += (a0 + 7) & ~7
        elif address == 0xBF015394:  # z_free
            self.live -= 1
            self._return()
        elif address == 0xBF068394:  # network buffer allocation
            buf, data = 0xBFC70000, 0xBFC70040
            self.write(buf, b"\xee" * 0x800)
            self.write(buf + 8, p32(data + 16) + struct.pack("<HH", 0, self.reply_buffer) + p32(data))
            self._return(buf)
        elif address == 0xBF04BEFC:  # send PDU
            data, length = struct.unpack("<IH", self.read(a1 + 8, 6))
            self.sent.append(self.read(data, length))
            self._return()
        elif address == 0xBF075E58:  # k_queue_append, without a thread to wake
            assert a0 == WORK_QUEUE and self.word(a0) == 0
            self.write(a0, p32(a1) * 2)
            self.write(a1, p32(0))
            self._return()
        elif address == 0xBF073CDC:  # device_get_binding
            assert self.read(a0, 9) == b"xspi_nor\0"
            self.write(0xBFC7E000, p32(0) + p32(0xBFC7E100))
            self.write(0xBFC7E100, p32(0) + p32(0xBFC7E201))
            self._return(0xBFC7E000)
        elif address == 0xBFC7E200:  # flash read
            assert a3 <= 256
            self.write(a2, self.flash[a1:a1 + a3])
            self._return()
        elif address in (0xBF077344, 0xBF076824):  # clock, semaphore taken
            self._return()
        elif address in (0xBFC23774, 0xBFC23788):  # interrupt lock and unlock
            self._return(0x700)
        elif address == 0xBF00C598:  # UART acknowledge
            self.acks += 1
            self._return()
        elif address == 0xBF011640:  # the dispatcher finished one command
            uc.reg_write(UC_MIPS_REG_PC, STOP | 1)
        elif address == 0xBF056CD4:  # start an app
            self.app = a0
            self._return(1)
        elif address == 0xBF056AC4:  # current app name
            self._return(self.app)
        elif address in (0xBF07565C, 0xBF075720, 0xBF024058, 0xBF024068, 0xBF054694):
            self._return()  # mutex, power locks, no card or USB
        elif address == 0xBF0578D4:  # send a message to an app
            self.messages.append(tuple(self.read(a1 + 1, 2)))
            self._return(1)
        elif address == 0xBFC7E300:  # the test view's state
            self._return(1)
        elif address == 0xBF024B2C:  # printk
            self._return()
        elif address == 0xBF0156C4:
            raise AssertionError("firmware assert")

    def call(self, function, *args):
        for register, value in zip((UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2), args):
            self.uc.reg_write(register, value)
        self.uc.reg_write(UC_MIPS_REG_SP, 0xBFC7D000)
        self.uc.reg_write(UC_MIPS_REG_RA, STOP | 1)
        self.uc.emu_start(function | 1, STOP, count=200000)
        assert self.uc.reg_read(UC_MIPS_REG_PC) & 0x1FFFFFFE == STOP & 0x1FFFFFFF, "did not return"

    def host(self, payload, at=0):
        """One player-to-module 0x31 packet through the real command dispatcher."""
        body = struct.pack(">HB", len(payload) + 1, 0x31) + payload
        for i, value in enumerate(b"\xaa" + body + bytes([-sum(body) & 0xFF])):
            self.write(RING + (at + i) % RING_SIZE, [value])
        state = 0xBFC25630
        self.write(state, p32(RING))
        self.write(state + 12, p32(RING + at))
        self.write(state + 36, p32(1))
        self.write(state + 48, p32(RING_SIZE))
        self.write(0xBFC256C9, [1])
        acks = self.acks
        self.call(0xBF011468)
        assert self.acks == acks + 1, "command not acknowledged"

    def track(self, title=b"", album=b"", genre=b"", artist=b"", seconds=0, at=0):
        self.host(b"\0", at)
        self.host(b"\1" + struct.pack(">H", seconds), at)
        for sub, value, size in ((2, title, 72), (3, album, 52), (4, genre, 20), (5, artist, 52)):
            self.host(bytes([sub]) + value.ljust(size, b"\0")[:size], at)
        self.host(b"\xff", at)

    def run_work(self):
        """One pass of the firmware's work queue thread (0xbf077790)."""
        self.sent, work = [], self.word(WORK_QUEUE)
        if work:
            self.write(WORK_QUEUE, bytes(8))
            flags = self.word(work + 8)
            assert flags & 1
            self.write(work + 8, p32(flags & ~1))
            self.call(self.word(work + 4), work)
        return [parse(r) for r in self.sent]

    def start_apps(self):
        """Build the app list and launch the default transmitter app; returns its name."""
        self.call(0xBF073DFC)  # clear .bss
        self.call(0xBF073E18)  # copy .data
        self.write(0xBFC28718, [1])  # transmitter mode
        self.call(0xBF0097B0)
        self.call(0xBF0096A4)
        return self.app_name()

    def next_app(self):
        self.call(0xBF0570B4, 0, 1, 0)
        return self.app_name()

    def key(self, event):
        """Pass a key event (press type | key) through the main key map; returns (type, command) messages."""
        view, head = 0xBFC7E400, 0xBFC7E500
        self.write(view, p32(0) + p32(self.app) + bytes(8) + p32(0xBFC7E301) + p32(mp.KEY_7_NEXT_APP))
        self.write(head, p32(view))
        self.write(0xBFC27CCC, p32(head))
        self.messages = []
        self.call(0xBF053F88, event)
        return self.messages

    def app_name(self):
        return self.read(self.app, 16).split(b"\0")[0].decode()

    def frame(self, avrcp, label=5):
        """Deliver one AV/C frame to the vendor handler; returns raw replies."""
        self.write(SESSION, bytes(256))
        self.write(SESSION, p32(0xBFC42000))
        self.write(SESSION + 146, [label])
        self.write(SESSION + 128, struct.pack("<H", 1 << 1 | 1 << 13))
        self.write(0xBFC41100, avrcp)
        self.write(0xBFC41000, bytes(8) + p32(0xBFC41100) + struct.pack("<HH", len(avrcp), 1024))
        self.sent = []
        self.call(self.vendor, SESSION, 0xBFC41000, 0)
        return self.sent

    def avrcp(self, pdu, params, ctype=1, label=5):
        head = bytes([ctype, 0x48, 0, 0, 0x19, 0x58, pdu, 0]) + struct.pack(">H", len(params))
        return [parse(r) for r in self.frame(head + params, label)]

    def attributes(self, *ids):
        replies = self.avrcp(0x20, bytes(8) + bytes([len(ids)]) + b"".join(struct.pack(">I", i) for i in ids))
        assert len(replies) == 1 and replies[0][:3] == (5, 12, 0x20), replies
        params, at, out = replies[0][3], 1, {}
        for _ in range(params[0]):
            attribute, charset, size = struct.unpack_from(">IHH", params, at)
            assert charset == 0x6A
            out[attribute] = params[at + 8:at + 8 + size]
            at += 8 + size
        assert at == len(params)
        return out

    def title(self, raw):
        self.track(title=raw)
        return self.attributes().get(1, b"").decode()


def parse(reply):
    """(transaction label, response type, PDU, parameters)"""
    assert reply[1:3] == b"\x11\x0e" and reply[4] == 0x48 and reply[6:9] == b"\0\x19\x58", reply[:13].hex()
    size = struct.unpack(">H", reply[11:13])[0]
    assert len(reply) == 13 + size
    return reply[0] >> 4, reply[3] & 15, reply[9], reply[13:]


def player_utf8(text):
    """The player's converter (mengine.ap 0x115ba8): each UTF-16 unit on its own, surrogates included."""
    units = text.encode("utf-16-le")
    return b"".join(chr(units[i] | units[i + 1] << 8).encode("utf-8", "surrogatepass") for i in range(0, len(units), 2))


@unittest.skipUnless(READY, "needs firmware/ inputs, the MIPS toolchain and unicorn")
class TestUpdateFiles(unittest.TestCase):
    def test_unchanged_partitions_reproduce_the_stock_file(self):
        raw, matrix = stock_and_matrix()
        files = mp.parse_aota(raw)
        cipher = mp.cipher_for(files, matrix)
        parts = {n: cipher.encrypt(cipher.decrypt(files[n][2])) for n in ("zephyr.bin", "param.bin", "sdfs.bin", "mbrec.bin")}
        self.assertEqual(mp.build_aota(raw, parts, 0x70700), raw)

    def test_stock_image_changes_only_the_version(self):
        raw, matrix = stock_and_matrix()
        out, _, _ = mp.build(raw, matrix, "stock", 0x70701)
        before, after = mp.parse_aota(raw), mp.parse_aota(out)
        self.assertEqual([n for n in before if before[n][2] != after[n][2]], ["ota.xml", "param.bin"])
        self.assertIn(b"<version_code>0x70701<", after["ota.xml"][2])

    def run_tool(self, out, code):
        tool = Path(mp.__file__)
        return subprocess.run([sys.executable, tool, "stock", out, "--version-code", code], capture_output=True, text=True, check=False)

    def test_existing_output_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "dump.hex"
            self.assertEqual(self.run_tool(out, "0x70701").returncode, 0)
            built = out.read_bytes()
            result = self.run_tool(out, "0x70702")
            self.assertIn("exists", result.stderr)
            self.assertEqual((result.returncode, out.read_bytes()), (1, built))

    def test_version_code_must_be_above_stock(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.hex"
            for code in ("0x70700", "70701", "0x100000"):
                with self.subTest(code):
                    self.assertIn("--version-code must be above", self.run_tool(out, code).stderr)
                    self.assertFalse(out.exists())

    def test_corrupt_file_is_refused(self):
        raw = bytearray(stock_and_matrix()[0])
        raw[0x5000] ^= 1
        with self.assertRaises(SystemExit):
            mp.parse_aota(bytes(raw))


@unittest.skipUnless(READY, "needs firmware/ inputs, the MIPS toolchain and unicorn")
class TestAppSwitch(unittest.TestCase):
    def cycle(self, image):
        m = Module(mp.build(*stock_and_matrix(), image, 0x70701)[1])
        return [m.start_apps()] + [m.next_app() for _ in range(6)]

    def test_stock_reaches_the_uart_master_app(self):
        self.assertIn("tr_uartm", self.cycle("stock"))

    def test_patched_images_do_not(self):
        for image in ("dump", "meta"):
            with self.subTest(image):
                apps = self.cycle(image)
                self.assertGreater(len(set(apps)), 1)
                self.assertNotIn("tr_uartm", apps)

    def test_only_the_key_7_short_press_is_disabled(self):
        events = 0x04000007, 0x10000007, 0x10000001, 0x04000009
        stock = [[(6, 2)], [(6, 0x71)], [(6, 0xCF)], [(6, 0xC8)]]
        for image, want in (("stock", stock), ("dump", [[]] + stock[1:]), ("meta", [[]] + stock[1:])):
            with self.subTest(image):
                m = Module(mp.build(*stock_and_matrix(), image, 0x70701)[1])
                self.assertEqual([m.key(e) for e in events], want)


@unittest.skipUnless(READY, "needs firmware/ inputs, the MIPS toolchain and unicorn")
class TestMetadata(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.zephyr = mp.build(*stock_and_matrix(), "meta", 0x70701)[1]

    def setUp(self):
        self.m = Module(self.zephyr)

    def register(self, label=5):
        return self.m.avrcp(0x31, b"\x02" + bytes(4), ctype=3, label=label)

    def test_query_before_any_track(self):
        self.assertEqual(self.m.attributes(1, 2), {1: b"", 2: b""})

    def test_all_fields(self):
        self.m.track(b"So What", b"Kind of Blue", b"Jazz", b"Miles Davis", 545)
        self.assertEqual(self.m.attributes(),
                         {1: b"So What", 2: b"Miles Davis", 3: b"Kind of Blue", 6: b"Jazz", 7: b"545000"})
        self.assertEqual(self.m.attributes(1, 4), {1: b"So What", 4: b""})

    def test_new_track_clears_old_fields(self):
        self.m.track(b"One", b"Album", b"Genre", b"Artist", 10)
        self.m.track(b"Two")
        self.assertEqual(self.m.attributes(), {1: b"Two"})

    def test_longest_fields_across_the_ring_wrap(self):
        self.m.track(b"T" * 72, b"A" * 52, b"G" * 20, b"R" * 52, 65535, at=560)
        self.assertEqual([len(v) for v in self.m.attributes().values()], [72, 52, 52, 20, 8])

    def test_text_is_valid_utf8(self):
        for want, raw in (("Café Ñandú", player_utf8("Café Ñandú")), ("月亮代表我的心", player_utf8("月亮代表我的心")),
                          ("Björk", b"\xef\xbb\xbf" + "Björk".encode()), ("A?B", player_utf8("A😀B")),
                          ("A😀B", "A😀B".encode()), ("a?b", b"a\xffb"),
                          ("月" * 23, ("月" * 24).encode()[:71]), ("月" * 4, ("月" * 5).encode()[:13] + bytes(20))):
            with self.subTest(want):
                self.assertEqual(self.m.title(raw), want)

    def test_random_track_packets(self):
        rng = random.Random(1)
        for _ in range(300):
            self.m.host(bytes([rng.randrange(7)]) + rng.randbytes(rng.randrange(74)), rng.randrange(RING_SIZE))
            for value in self.m.attributes().values():
                value.decode()

    def test_track_change_is_announced_once_per_registration(self):
        self.assertEqual(self.register(label=7), [(7, 15, 0x31, b"\x02" + bytes(8))])
        self.m.track(b"One")
        self.m.write(SESSION + 146, [3])
        self.assertEqual(self.m.run_work(), [(7, 13, 0x31, b"\x02" + bytes(8))])
        self.assertEqual(self.m.read(SESSION + 146, 1), b"\3")
        self.m.track(b"Two")
        self.assertEqual(self.m.run_work(), [])

    def test_quick_skips_give_one_notice_with_the_latest_title(self):
        for i in range(5):
            self.register()
            self.m.track(b"skipped")
            self.m.track(b"song %d" % i)
            self.assertEqual(len(self.m.run_work()), 1)
            self.assertEqual(self.m.attributes(1), {1: b"song %d" % i})

    def test_disconnected_receiver_is_not_notified(self):
        self.register()
        self.m.track(b"One")
        self.m.write(SESSION, p32(0))
        self.assertEqual(self.m.run_work(), [])

    def test_capabilities_add_track_changed(self):
        self.assertEqual(self.m.avrcp(0x10, b"\x03"), [(5, 12, 0x10, bytes([3, 3, 1, 2, 13]))])

    def test_reply_stays_consistent_if_the_title_changes_while_it_is_built(self):
        self.m.track(b"Short", b"Album", b"Genre", b"Artist", 9)
        self.assertEqual(self.m.read(self.m.word(mp.BSS_END) + 90, 6), b"Short\0")
        titles = itertools.cycle((b"A much longer title\0", b"Short\0"))

        def change(uc, address, size, data):
            if (address | 0xA0000000) & 0xFFFFFFFF in (0xBF0702D8, 0xBF070310):  # append 16 or 32 bits to the reply
                self.m.write(self.m.word(mp.BSS_END) + 90, next(titles))

        self.m.uc.hook_add(UC_HOOK_CODE, change)
        self.assertEqual(self.m.attributes()[2], b"Artist")

    def test_truncated_requests(self):
        for size in range(45):
            self.m.avrcp(0x20, (bytes(8) + b"\x09" + bytes(36))[:size])

    def test_small_reply_buffer(self):
        m = Module(self.zephyr, reply_buffer=150)
        m.track(b"T" * 72, b"A" * 52, b"G" * 20, b"R" * 52, 9)
        self.assertIn(1, m.attributes())

    def test_startup_clears_the_patch_pointer_and_nothing_beyond(self):
        self.m.write(0xBFC253C0, b"\xa5" * (mp.BSS_END + 20 - 0xBFC253C0))
        self.m.call(0xBF073DFC)
        self.assertEqual(self.m.read(mp.BSS_END - 4, 24), bytes(8) + b"\xa5" * 16)


@unittest.skipUnless(READY, "needs firmware/ inputs, the MIPS toolchain and unicorn")
class TestDump(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.zephyr = mp.build(*stock_and_matrix(), "dump", 0x70701)[1]
        cls.flash = random.Random(2).randbytes(module_dump.FLASH_SIZE)

    def setUp(self):
        self.m = Module(self.zephyr, flash=self.flash)

    def exchange(self, packet):
        self.assertEqual(packet[1:3], b"\x11\x0e")
        return self.m.frame(packet[3:], label=packet[0] >> 4)

    def test_client_reads_flash_through_the_patched_handler(self):
        replies = []
        got = module_dump.read_flash(lambda p: replies.extend(self.exchange(p)), lambda: replies.pop(0), size=0x3000)
        self.assertEqual(got, self.flash[:0x3000])
        self.assertEqual(self.m.live, 0)

    def test_client_stops_when_the_link_closes(self):
        replies = iter([b""])
        with self.assertRaisesRegex(SystemExit, "link closed"):
            module_dump.read_flash(lambda p: None, lambda: next(replies), size=0x100)

    def test_flash_bounds(self):
        last = module_dump.FLASH_SIZE - 256
        self.assertEqual(module_dump.chunk_from(self.exchange(module_dump.request(1, last))[0], 1, last), self.flash[last:])
        for address in (last + 1, module_dump.FLASH_SIZE, 0xFFFFFFFF):
            self.assertEqual(self.exchange(module_dump.request(1, address)), [])

    def test_other_requests_reach_the_original_handler(self):
        self.assertEqual(self.m.avrcp(0x10, b"\x03"), [(5, 12, 0x10, bytes([3, 2, 1, 13]))])


@unittest.skipUnless(READY, "needs firmware/ inputs and the MIPS toolchain")
class TestCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock, cls.matrix = stock_and_matrix()
        cls.dump_image = mp.build(cls.stock, cls.matrix, "dump", 0x70701)[0]

    def flash(self, *images):
        out = bytearray(b"\xff" * module_dump.FLASH_SIZE)
        for slot, image in zip(module_check.SLOTS, images):
            for name, at in slot.items():
                data = mp.parse_aota(image)[name][2] if image else b""
                out[at:at + len(data)] = data
        return out

    def test_original_is_found_in_either_slot(self):
        for images, original in (((self.stock, self.dump_image), 0), ((self.dump_image, self.stock), 1)):
            (ours, _), (other, slot) = module_check.check(self.flash(*images), self.dump_image, self.matrix)
            self.assertEqual((ours, other), (1 - original, original))
            self.assertEqual((slot.code, slot.name, slot.board), (0x70700, "7.7.0_2211110908", "ats2851_dvb"))

    def test_missing_or_damaged_images_fail(self):
        damaged = [self.flash(None, self.dump_image), self.flash(self.stock, None), self.flash(self.dump_image, self.dump_image)]
        # Five places in the original, one in the installed image.
        for at in (0x0000, 0x1020, 0x1184, 0x4000, 0xEC000 + 0x5000, 0xFE000 + 0x5000):
            damaged.append(self.flash(self.stock, self.dump_image))
            damaged[-1][at] ^= 1
        for dump in damaged:
            with self.assertRaises(SystemExit):
                module_check.check(dump, self.dump_image, self.matrix)

    def test_restore_rebuilds_the_original(self):
        original = module_check.check(self.flash(self.stock, self.dump_image), self.dump_image, self.matrix)[1][1]
        self.assertEqual(module_check.restore(self.dump_image, original, 0x70703), mp.build(self.stock, self.matrix, "stock", 0x70703)[0])

    def test_restore_of_a_different_firmware(self):
        """Another key, version name and image size, as the player's own firmware may have."""
        files = mp.parse_aota(self.stock)
        stock = mp.cipher_for(files, self.matrix)
        other = mp.Cipher(self.matrix, random.Random(3).randbytes(32))
        plain = {n: stock.decrypt(files[n][2]) for n in module_check.SLOTS[0]}
        plain["zephyr.bin"] = plain["zephyr.bin"][:0xC0020]
        param = bytearray(plain["param.bin"])
        param[0x18C:0x1CC] = b"7.6.12_2301020304".ljust(64, b"\0")
        struct.pack_into("<I", param, 0x1FC, zlib.crc32(param[0x180:0x1FC]))
        plain["param.bin"] = mp.set_version(bytes(param), 0x7060C)
        parts = {n: other.encrypt(d) for n, d in plain.items()}
        image = mp.build_aota(self.stock, parts, 0x7060C, b"7.6.12_2301020304")

        slot = module_check.check(self.flash(image, self.dump_image), self.dump_image, self.matrix)[1][1]
        out = module_check.restore(self.dump_image, slot, 0x70703)
        got = mp.parse_aota(out)
        self.assertEqual(out[0x40:0x60].rstrip(b"\0"), b"7.6.12_2301020304")
        for tag in (b"<version_name>7.6.12_2301020304<", b"<version_code>0x70703<", b"<file_size>0xc0020<"):
            self.assertIn(tag, got["ota.xml"][2])
        for name in ("mbrec.bin", "zephyr.bin", "sdfs.bin"):
            self.assertEqual(got[name][2], parts[name])
        self.assertEqual(other.decrypt(got["param.bin"][2]), mp.set_version(plain["param.bin"], 0x70703))


if __name__ == "__main__":
    unittest.main()
