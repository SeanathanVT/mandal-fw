"""Run the patched Bluetooth module code in a MIPS emulator.

Needs the user-supplied firmware/ inputs named in tools/module_patch.py, the
mips64-linux-gnu toolchain and `pip install unicorn`; skipped without them.
"""

import contextlib
import hashlib
import io
import itertools
import json
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import module_check
import module_dump
import module_patch as mp
import module_trace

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
        UC_MIPS_REG_S0,
        UC_MIPS_REG_S1,
        UC_MIPS_REG_SP,
        UC_MIPS_REG_V0,
        UC_MIPS_REG_V1,
    )
except ImportError:
    Uc = None

READY = Uc and shutil.which(mp.TOOLCHAIN + "gcc") and mp.STOCK.exists() and mp.MATRIX.exists()
SESSION, RING, STOP = 0xBFC40000, 0xBFC50000, 0xBFC7F800
WORK_QUEUE = 0xBFC293F8
TIMEOUTS = 0xBFC292C4  # the system timer's list
FREE_PAGES = 0xBFC2923C  # the heap's count of free 2 KiB pages
RING_SIZE = 600


def p32(value):
    return struct.pack("<I", value & 0xFFFFFFFF)


def stock_and_matrix():
    return mp.STOCK.read_bytes(), json.loads(mp.MATRIX.read_text())["columns"]


def stock_and_matrix_image():
    return mp.build(*stock_and_matrix(), "stock", 0x70701)[1]


ADDRESS, CODE = bytes.fromhex("a1b2c3d4e5f6"), struct.pack("<I", 123456)


class Module:
    """The patched image with only hardware, scheduler and allocator calls replaced."""

    def __init__(self, zephyr, reply_buffer=680, flash=b"", send=0xBF04BEFC):
        self.uc = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 + UC_MODE_LITTLE_ENDIAN)
        self.uc.mem_map(0x1F000000, 0x100000)
        self.uc.mem_write(0x1F000000, zephyr)
        self.uc.mem_map(0x1FC20000, 0x60000)
        self.vendor = struct.unpack_from("<I", zephyr, mp.VENDOR_PTR - mp.BASE)[0]
        self.reply_buffer, self.flash, self.send = reply_buffer, flash, send
        self.heap, self.live, self.acks, self.sent, self.uart = 0xBFC60000, 0, 0, [], []
        self.buffers, self.stored_name = True, b""
        self.free_pages(7)
        self.guards, self.stubs, self.stub_calls = [], {}, []
        self.app, self.messages = 0xBF099ED8, []  # "main"
        self.now = 0
        self.write(TIMEOUTS, p32(TIMEOUTS) * 2)
        self.uc.hook_add(UC_HOOK_CODE, self._code)

    # Unicorn's CPU starts with the kernel segments mapped to the low 512 MB.
    def write(self, address, data):
        self.uc.mem_write(address & 0x1FFFFFFF, bytes(data))

    def read(self, address, size):
        return bytes(self.uc.mem_read(address & 0x1FFFFFFF, size))

    def word(self, address):
        return struct.unpack("<I", self.read(address, 4))[0]

    def free_pages(self, count):
        self.write(FREE_PAGES, [count])

    def _args(self):
        return [self.uc.reg_read(r) for r in (UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_A3)]

    def _return(self, value=0):
        self.uc.reg_write(UC_MIPS_REG_V0, value)
        self.uc.reg_write(UC_MIPS_REG_PC, self.uc.reg_read(UC_MIPS_REG_RA))

    def _code(self, uc, address, size, _):
        address = (address | 0xA0000000) & 0xFFFFFFFF
        a0, a1, a2, a3 = self._args()
        if address == 0xBF015384:  # z_malloc
            assert self.read(FREE_PAGES, 1)[0] >= 2, "allocation could panic the module"
            self.live += 1
            self._return(self.heap)
            self.write(self.heap, b"\xee" * (a0 + 16))
            self.guards.append(self.heap + a0)
            self.heap += (a0 + 16 + 7) & ~7
        elif address == 0xBF015394:  # z_free
            self.live -= 1
            self._return()
        elif address == 0xBF068394:  # network buffer allocation
            assert a0 in (0, 0xBFC25384), "not the default pool or the SDP server's"
            buf, data = 0xBFC70000, 0xBFC70040
            self.write(buf, b"\xee" * 0x800)
            self.write(buf + 8, p32(data + 16) + struct.pack("<HH", 0, self.reply_buffer) + p32(data))
            self._return(buf if self.buffers else 0)
        elif address == self.send:  # send PDU
            data, length = struct.unpack("<IH", self.read(a1 + 8, 6))
            self.sent.append(self.read(data, length))
            self._return()
        elif address == 0xBF075E58:  # k_queue_append, without a thread to wake
            assert a0 == WORK_QUEUE
            self.write(a1, p32(0))
            self.write(self.word(a0 + 4) or a0, p32(a1))
            self.write(a0 + 4, p32(a1))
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
        elif address == 0xBF00C598:  # UART send, used for acknowledgements and keys
            self.acks += 1
            self.uart.append(self.read(a1, a0))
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
        elif address == 0xBF036544:  # receiver's Bluetooth address
            self._return(0xBFC7E600)
        elif address in self.stubs:
            self.stub_calls.append((address, a0))
            self._return(self.stubs[address])
        elif address == 0xBF056150:  # settings store
            value = self.stored_name[:a2]
            self.write(a1, value)
            self._return(len(value))
        elif address == 0xBF024B2C:  # printk
            self._return()
        elif address == 0xBF0156C4:
            raise AssertionError("firmware assert")

    def call(self, function, *args):
        for register, value in zip((UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2), args):
            self.uc.reg_write(register, value)
        self.write(0xBFC7C000, b"\xee" * 0x1000)
        self.uc.reg_write(UC_MIPS_REG_SP, 0xBFC7D000)
        self.uc.reg_write(UC_MIPS_REG_RA, STOP | 1)
        self.uc.emu_start(function | 1, STOP, count=200000)
        assert self.uc.reg_read(UC_MIPS_REG_PC) & 0x1FFFFFFE == STOP & 0x1FFFFFFF, "did not return"

    def pairing_log(self, code, data):
        """Only the logger in front of the module's handler."""
        event = 0xBFC70000
        self.write(event, bytes([code, len(data)]) + data)
        self.write(0xBFC70108, p32(event) + struct.pack("<HH", len(data) + 2, 64) + p32(event))
        self.call(self.symbols["trace_hci"], 0xBFC70108, 2)
        assert self.word(0xBFC70108) == event + 2, "the header stays in the buffer"

    def pairing_event(self, code, data, receiver_can=1, initiator=True):
        """One controller event through the module's own handler. Returns the opcode and the data of its answer, or None."""
        event, buf, conn, answer = 0xBFC70000, 0xBFC70100, 0xBFC70200, 0xBFC70300
        self.write(event, bytes([code, len(data)]) + data)
        self.write(buf, bytes(8) + p32(event) + struct.pack("<HH", len(data) + 2, 64) + p32(event))
        self.write(conn, bytes(128))
        self.write(conn + 4, p32(initiator << 5))
        self.write(conn + 9, [2])
        self.write(conn + 80, data[:6])
        self.write(conn + 86, [receiver_can, 4])
        self.write(answer, bytes(8) + p32(answer + 32) + struct.pack("<HH", 0, 64) + p32(answer + 32) + bytes(64))
        self.write(0xBFC7C000 + 24, p32(buf))
        self.stub_calls, self.uart = [], []
        self.uc.reg_write(UC_MIPS_REG_SP, 0xBFC7C000)
        self.uc.reg_write(UC_MIPS_REG_S0, event)
        # connection lookup, transmitter mode, command buffer, send, connection release
        with mock.patch.object(self, "stubs", {0xBF066628: conn, 0xBF056EA0: 1, 0xBF061D78: answer, 0xBF061F44: 0, 0xBF067214: 0,
                                                 0xBF06783C: 0, 0xBF061D4C: 0}):
            self.uc.emu_start(0xBF06280A | 1, 0xBF062718, count=20000)
        sent = [a0 for address, a0 in self.stub_calls if address == 0xBF061F44]
        return (sent[0], self.read(answer + 32, self.word(answer + 12) & 0xFFFF)) if sent else None

    def host(self, payload, at=0, command=0x31):
        """One player-to-module packet through the real command dispatcher."""
        body = struct.pack(">HB", len(payload) + 1, command) + payload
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
        for sub, value, size in ((2, title, 72), (3, album, 52), (4, genre, len(genre) if len(genre) == 52 else 20), (5, artist, 52)):
            self.host(bytes([sub]) + value.ljust(size, b"\0")[:size], at)
        self.host(b"\xff", at)

    def seconds(self, position, at=0):
        self.host(struct.pack(">H", position), at, command=0x32)

    def settings(self, shuffle=0, repeat=2, paused=False, at=0, battery=0):
        """The player's report of its settings, a position that no song reaches."""
        self.seconds(0xFF80 | (battery & 4) << 4 | paused << 5 | shuffle << 4 | (battery & 3) << 2 | repeat, at)

    def run_work(self):
        """One pass of the firmware's work queue thread (0xbf077790) over the first item."""
        self.sent, work = [], self.word(WORK_QUEUE)
        if work:
            self.write(WORK_QUEUE, bytes(8))
            flags = self.word(work + 8)
            assert flags & 1
            self.write(work + 8, p32(flags & ~1))
            self.call(self.word(work + 4), work)
        return [parse(r) for r in self.sent]

    def work(self):
        """Every reply of the work queue until it is empty."""
        replies = []
        while self.word(WORK_QUEUE):
            following = self.word(self.word(WORK_QUEUE))
            replies += self.run_work()
            self.write(WORK_QUEUE, p32(following) * 2)
        return replies

    def wait(self, milliseconds):
        """Let time pass, as the system timer does: a delayed work item joins the queue when its ticks are over."""
        self.now += milliseconds
        self.clock(self.now)
        node = self.word(TIMEOUTS)
        if node != TIMEOUTS:
            assert self.word(node) == TIMEOUTS, "only the patch's timer is expected"
            left = self.word(node + 16) - milliseconds // 2
            if left > 0:
                self.write(node + 16, p32(left))
            else:
                self.write(TIMEOUTS, p32(TIMEOUTS) * 2)
                self.write(node + 16, p32(0xFFFFFFFF))
                self.call(self.word(node + 20), node)
        return self.work()

    def clock(self, milliseconds):
        self.write(0xBFC293F0, struct.pack("<Q", milliseconds // 2))

    def play_state(self, state, session=SESSION):
        """The firmware's stream state change: 7 playing, 9 paused, others stopped."""
        self.sent = []
        self.call(self.symbols["play_state"], session, state)
        return [parse(r) for r in self.sent]

    def play_status(self):
        (reply,) = self.avrcp(0x30, b"")
        assert reply[:3] == (5, 12, 0x30)
        return struct.unpack(">IIB", reply[3])

    def start_apps(self):
        """Build the app list and launch the default transmitter app; returns its name."""
        self.call(0xBF073DFC)  # clear .bss
        self.call(0xBF073E18)  # copy .data
        self.free_pages(7)
        self.write(0xBFC28718, [1])  # transmitter mode
        self.call(0xBF0097B0)
        self.call(0xBF0096A4)
        return self.app_name()

    def service_record(self, uuid, mtu, register=0xBF045B1C):
        """Register the AVRCP Target record, then read it as a receiver does: a search by UUID, for all attributes."""
        self.call(0xBF073DFC)  # clear .bss
        self.call(0xBF073E18)  # copy .data
        self.call(register)
        channel, request, reply, out, state = 0xBFC7E700, 0xBFC41000, 0xBFC70000, b"", b"\0"
        self.stubs[0xBF06E0E0] = 0  # send the reply
        self.write(channel, bytes(256))
        self.write(channel + 70, struct.pack("<H", mtu))
        while True:
            data = bytes.fromhex("3503 19 %04x" % uuid) + b"\xff\xff" + bytes.fromhex("3505 0a 0000ffff") + state
            self.write(request + 0x100, data)
            self.write(request, bytes(8) + p32(request + 0x100) + struct.pack("<HH", len(data), 1024) + p32(request + 0x100))
            self.call(0xBF06ED18, channel, request, 1)
            answer = self.read(self.word(reply + 8), struct.unpack("<H", self.read(reply + 12, 2))[0])
            assert len(answer) + 5 <= mtu, "reply is larger than the receiver's limit"
            size = struct.unpack(">H", answer[:2])[0]
            out, state = out + answer[2:2 + size], answer[2 + size:]
            assert len(state) == 1 + state[0]
            if not state[0]:
                return out

    def connect(self, ticks=6):
        """Pass the module a connect request, then run its connect timer; returns the profiles it connects."""
        profiles = {0xBF03D6BC: 0xBF034F1C, 0xBF03B174: 0xBF034EF4, 0xBF03BB0C: 0xBF034F08}  # {connect: is connected}
        state, message, request, kernel = 0xBFC41000, 0xBFC42000, 0xBFC42100, 0xBFC44000
        connected = []

        def hook(uc, address, size, _):
            address = (address | 0xA0000000) & 0xFFFFFFFF
            if address in profiles:
                connected.append(address)
                self._return()
            elif address in profiles.values():
                self._return(int(any(profiles[c] == address for c in connected)))
            elif address == 0xBF034BD8:  # the connected devices: none
                self.write(self._args()[0] + 6, bytes(8))
                self._return()

        handle = self.uc.hook_add(UC_HOOK_CODE, hook)
        # One link, a link to the receiver, transmitter mode; the rest is timers, locks and messages.
        self.stubs.update({0xBF059F00: 1, 0xBF034B48: 0xBFC43000, 0xBF056EA0: 1, 0xBF076A8C: 100000, 0xBF036050: 1})
        self.stubs.update(dict.fromkeys((0xBF034F44, 0xBF034F30, 0xBF036968, 0xBF0368E0, 0xBF036E50, 0xBF039340, 0xBF03A814,
                                         0xBF03A8E0, 0xBF0771CC, 0xBF0772FC), 0))
        self.write(0xBFC292C0, p32(kernel))
        self.write(kernel + 84, p32(kernel + 84) * 2)
        self.write(0xBFC26FE4, p32(state))
        self.write(state, bytes(256))
        self.write(state + 140, p32(1))
        self.write(request, bytes.fromhex("010203040506 0303 28") + bytes(5) + b"\x07" + bytes(20))  # tries; hands-free, audio, AVRCP
        self.write(message, bytes([0, 0, 4, 0]) + p32(request))
        self.call(0xBF037630, message)
        self.write(state + 36, [4])  # the link is up, connect the profiles
        while self.read(state + 30, 1)[0] & 1 and ticks:
            self.call(0xBF0379E8)
            ticks -= 1
        self.uc.hook_del(handle)
        assert ticks, "the module keeps trying to connect"
        return connected

    def stored_profiles(self, stored):
        """The wanted profiles that the module takes from its stored reconnect data."""
        source, entry = 0xBFC41000, 0xBFC41100
        self.write(source, bytes(6) + bytes([stored, 0]))
        self.write(entry, bytes(64))
        for register, value in ((UC_MIPS_REG_S0, entry), (UC_MIPS_REG_S1, source), (UC_MIPS_REG_V1, 1), (UC_MIPS_REG_A2, 0)):
            self.uc.reg_write(register, value)
        self.uc.emu_start(0xBF038ACE | 1, 0xBF038AF4, count=100)
        return self.read(entry + 30, 1)[0]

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

    def frame(self, avrcp, label=5, session=SESSION, is_response=0):
        """Deliver one AV/C frame to the vendor handler; returns raw replies."""
        self.write(session, bytes(256))
        self.write(session, p32(session + 0x2000))
        self.write(session + 146, [label])
        self.write(session + 128, struct.pack("<H", 1 << 1 | 1 << 13))
        self.write(0xBFC41100, avrcp)
        self.write(0xBFC41000, bytes(8) + p32(0xBFC41100) + struct.pack("<HH", len(avrcp), 1024))
        self.sent = []
        self.call(self.vendor, session, 0xBFC41000, is_response)
        return self.sent

    def receive(self, avc, session=SESSION, is_response=0):
        """Deliver one AV/C frame as it comes from L2CAP; returns (raw replies, calls to the Bluetooth manager)."""
        table, functions, calls = 0xBFC7D800, 0xBFC7DC00, []
        self.write(0xBFC27624, p32(table))
        self.write(table, b"".join(p32(functions + 16 * i | 1) for i in range(12)))

        def record(uc, address, size, _):
            offset = ((address | 0xA0000000) & 0xFFFFFFFF) - functions
            if 0 <= offset < 16 * 12:
                calls.append((offset // 16, *self._args()[1:3]))
                self._return()

        hook = self.uc.hook_add(UC_HOOK_CODE, record)
        packet = bytes([0x90 | is_response << 1, 0x11, 0x0E]) + avc
        self.write(session, bytes(256))
        self.write(session, p32(session + 0x2000))
        self.write(0xBFC41100, packet)
        self.write(0xBFC41000, bytes(8) + p32(0xBFC41100) + struct.pack("<HH", len(packet), 1024))
        self.sent = []
        self.call(0xBF04C098, session, 0xBFC41000)
        self.uc.hook_del(hook)
        return self.sent, calls

    def avrcp(self, pdu, params, ctype=1, label=5, session=SESSION):
        head = bytes([ctype, 0x48, 0, 0, 0x19, 0x58, pdu, 0]) + struct.pack(">H", len(params))
        return [parse(r) for r in self.frame(head + params, label, session)]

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
    assert reply[0] & 15 == 2 and reply[1:3] == b"\x11\x0e" and reply[4] == 0x48 and reply[6:9] == b"\0\x19\x58", reply[:13].hex()
    size = struct.unpack(">H", reply[11:13])[0]
    assert len(reply) == 13 + size
    return reply[0] >> 4, reply[3] & 15, reply[9], reply[13:]


def element(data):
    """One SDP data element: (its value, the bytes after it). Numbers and UUIDs become int."""
    kind, size = data[0] >> 3, data[0] & 7
    skip = 1 + max(size - 4, 0)
    size = 1 << size if size < 5 else int.from_bytes(data[1:skip], "big")
    value, rest = data[skip:skip + size], data[skip + size:]
    assert len(value) == size
    if kind != 6:
        return value if kind == 4 else int.from_bytes(value, "big"), rest
    items = []
    while value:
        item, value = element(value)
        items.append(item)
    return items, rest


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

    def run_tool(self, out, code, *args):
        tool = Path(mp.__file__)
        return subprocess.run([sys.executable, tool, "stock", out, "--version-code", code, *args], capture_output=True, text=True, check=False)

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

    def test_highest_version_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.hex"
            self.assertEqual(self.run_tool(out, "0xfffff").returncode, 0)
            self.assertEqual(struct.unpack_from("<I", out.read_bytes(), 0x7C), (0xFFFFF,))

    def test_unknown_image_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            other, out = Path(tmp) / "other.hex", Path(tmp) / "out.hex"
            other.write_bytes(mp.build(*stock_and_matrix(), "stock", 0x70701)[0])
            self.assertIn("unknown module image", self.run_tool(out, "0x70702", "--stock-file", other).stderr)
            self.assertFalse(out.exists())

    def test_only_debug_has_the_log(self):
        def built(*args):
            with mock.patch.object(sys, "argv", ["module_patch.py", *args, "/nonexistent/out.hex"]), \
                    mock.patch.object(mp, "build", side_effect=InterruptedError) as build, contextlib.redirect_stderr(io.StringIO()):
                try:
                    mp.main()
                except InterruptedError:
                    return build.call_args[0][2]
                except SystemExit:
                    return None

        self.assertEqual([built("avrcp"), built("avrcp", "--debug")], ["avrcp", "avrcp-debug"])
        self.assertEqual([built("stock", "--debug"), built("dump", "--debug"), built("avrcp-debug")], [None] * 3)

    def test_debian_13_and_rocky_linux_10_give_the_listed_builds(self):
        """After a change to the patch or its compiler, list the new checksums as not run on a player."""
        built = {hashlib.sha256(mp.build(*stock_and_matrix(), image, 0x70701)[1]).hexdigest(): image for image in ("dump", "avrcp", "avrcp-debug")}
        system = Path("/etc/os-release").read_text()
        if "platform:el10" in system or "(trixie)" in system:
            self.assertEqual(built, {digest: image for digest, (image, _) in mp.KNOWN_BUILDS.items()})

    def test_the_tool_says_whether_a_build_is_known(self):
        digest = next(iter(mp.KNOWN_BUILDS))
        with mock.patch.dict(mp.KNOWN_BUILDS, {digest: ("avrcp", True)}):
            self.assertIn("has run on a player", mp.verdict("avrcp", digest))
            self.assertIn("unknown build", mp.verdict("dump", digest))
            self.assertIn("unknown build", mp.verdict("avrcp", "0" * 64))
        with mock.patch.dict(mp.KNOWN_BUILDS, {digest: ("avrcp", False)}):
            self.assertIn("not on a player", mp.verdict("avrcp", digest))
        self.assertIn("vendor", mp.verdict("stock", "0" * 64))

    def test_ota_xml_describes_every_partition(self):
        for image in ("stock", "dump", "avrcp", "avrcp-debug"):
            files = mp.parse_aota(mp.build(*stock_and_matrix(), image, 0x70701)[0])
            entries = re.findall(rb"<file_name>(.+?)</file_name>\s*<file_size>(.+?)</file_size>\s*<checksum>(.+?)</checksum>", files["ota.xml"][2])
            self.assertEqual({n.decode(): (int(size, 16), int(crc, 16)) for n, size, crc in entries},
                             {n: (len(f[2]), zlib.crc32(f[2])) for n, f in files.items() if n != "ota.xml"})

    def test_damaged_files_are_refused(self):
        raw = stock_and_matrix()[0]
        entry = bytearray(raw)
        entry[mp.parse_aota(raw)["param.bin"][0] + 28] ^= 1
        struct.pack_into("<I", entry, 4, zlib.crc32(entry[8:mp.DATA_START]))
        damaged = [("not an AOTA file", b"x" + raw[1:]), ("wrong file length", raw + b"\0"), ("param.bin CRC mismatch", bytes(entry))]
        for reason, at in (("header CRC mismatch", 0x3FF), ("data CRC mismatch", 0x5000)):
            damaged.append((reason, raw[:at] + bytes([raw[at] ^ 1]) + raw[at + 1:]))
        for reason, data in damaged:
            with self.subTest(reason), self.assertRaisesRegex(SystemExit, reason):
                mp.parse_aota(data)

    def test_unusable_contents_are_refused(self):
        raw, matrix = stock_and_matrix()
        files = mp.parse_aota(raw)
        cipher = mp.cipher_for(files, matrix)
        param = cipher.decrypt(files["param.bin"][2])
        with self.assertRaisesRegex(SystemExit, "whole number of cipher blocks"):
            cipher.encrypt(bytes(33))
        for at in (0x180, 0x1F0):
            with self.assertRaisesRegex(SystemExit, "unexpected version block"):
                mp.set_version(param[:at] + bytes([param[at] ^ 1]) + param[at + 1:], 0x70701)
        for name in (b"", b"a" * 32, b"a<b"):
            with self.assertRaisesRegex(SystemExit, "unusable version name"):
                mp.build_aota(raw, {}, 0x70701, name)
        self.assertEqual(mp.build_aota(raw, {}, 0x70701, b"a" * 31)[0x40:0x60], b"a" * 31 + b"\0")
        with self.assertRaisesRegex(SystemExit, "cannot edit ota.xml"):
            mp.build_aota(raw, {"absent.bin": b""}, 0x70701)
        with mock.patch.object(mp, "XML_LIMIT", len(files["ota.xml"][2])), self.assertRaisesRegex(SystemExit, "too long"):
            mp.build_aota(raw, {}, 0x70701)

    def test_unsafe_builds_are_refused(self):
        raw, matrix = stock_and_matrix()
        files = mp.parse_aota(raw)
        stock = mp.cipher_for(files, matrix).decrypt(files["zephyr.bin"][2])
        for address in (mp.ADD_UART_MASTER_APP, mp.KEY_7_NEXT_APP, mp.KEY_42_RECEIVER_MODE, *mp.OTHER_ROLE_RECORDS, *mp.WANT_HANDS_FREE, mp.VENDOR_PTR, mp.OTHER_OPCODES, mp.PLAY_STATE_CALL, mp.SETTING_CALL, mp.SDP_FEATURES,
                        mp.CONTROLLER_FEATURES, mp.DEVICE_CLASS, mp.PASS_THROUGH_PTR, mp.DISCONNECTED_PTR, mp.SDP_RECORD_PTR, mp.SDP_RECORD_COUNT,
                        mp.BSS_END_LITERAL, *mp.TRACE_CALLS, mp.ADD_SELF_TEST_APP, mp.START_SELF_TEST, *mp.BROWSING_CALLS, mp.L2CAP_FEATURES, mp.CONFIGURATION_REQUEST, mp.CODE_WAIT, mp.VOLUME_STEP):
            other = bytearray(stock)
            other[address - mp.BASE] ^= 1
            with self.assertRaisesRegex(SystemExit, "unexpected bytes at %#x" % address):
                mp.patch_zephyr(bytes(other), "avrcp-debug")
        size = len(mp.compile_patch("avrcp.c")[0])
        with mock.patch.object(mp, "CODE_END", mp.CODE + size):
            mp.patch_zephyr(stock, "avrcp")
        with mock.patch.object(mp, "CODE_END", mp.CODE + size - 1), self.assertRaisesRegex(SystemExit, "too large"):
            mp.patch_zephyr(stock, "avrcp")
        with mock.patch.object(mp, "SELF_TEST_END", mp.SELF_TEST + 1000), self.assertRaisesRegex(SystemExit, "player list is too large"):
            mp.patch_zephyr(stock, "avrcp")
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "static.c"
            source.write_text("static int calls; int vendor(void) { return ++calls; }\n")
            with self.assertRaisesRegex(SystemExit, "static variables"):
                mp.compile_patch(source)
        changed = stock[:-1] + bytes([stock[-1] ^ 1])
        with mock.patch.object(mp, "patch_zephyr", return_value=(changed, [(0, len(stock) - 1)], {})), \
                self.assertRaisesRegex(SystemExit, "outside the patch sites"):
            mp.build(raw, matrix, "avrcp", 0x70701)
        with mock.patch.object(mp, "build_aota", return_value=raw), self.assertRaisesRegex(SystemExit, "re-read image differs"):
            mp.build(raw, matrix, "stock", 0x70701)

    def test_changed_bytes(self):
        """Every site outside the new code, with its bytes before and after."""
        stock = mp.build(*stock_and_matrix(), "stock", 0x70701)[1]
        app = {0xBF0096E8: ("3e18cb5c", "00650065"), 0xBF09AC70: ("00000004", "00000000")}
        avrcp = {0xBF0B00A4: ("0200", "5100"), 0xBF0B05A0: ("0100", "0200"), 0xBF059F98: ("2c042f00", "1c042800"),
                0xBF045B2E: ("056a", "096a"), 0xBF0096F8: ("3e18cb5c", "00650065"), 0xBF00B6B4: ("f464", "20e8"), 0xBF044EE4: ("006d", "086d"), 0xBF073E14: ("3cb5c2bf", "40b5c2bf"),
                0xBF06F5DC: ("3e18a616", "00650065"), 0xBF06F5F4: ("3e18d116", "00650065"), 0xBF06F5FA: ("3e18db16", "00650065"),
                0xBF0377D6: ("8a34", "006c"), 0xBF038AD0: ("ba35", "006d"), 0xBF09ACFC: ("00000004", "00000000"),
                0xBF04C15C: ("a961", "0065"), 0xBF079A1A: ("87f6004b0210", "ff6c80348de3"),
                0xBF05A814: ("6267006a09207f5843670660014878e812ea5e32012a016a", "7f5809600720014858e812ea404a5e32022a016850670065")}
        for image, sites in (("dump", app), ("avrcp", app | avrcp), ("avrcp-debug", app | avrcp)):
            zephyr = mp.build(*stock_and_matrix(), image, 0x70701)[1]
            self.assertEqual(len(zephyr), len(stock))
            self.assertEqual(zephyr[0xDFE4:0xDFE8].hex(), "20e80065")
            if image != "dump":  # after the 6-byte call, up to the next case
                for case in (0x12B34, 0x12B58):
                    self.assertEqual(zephyr[case + 6:case + 0x16], b"\0\x65" * 8)
            rest = bytearray(zephyr)
            code = [(0xDFE4, 0xF96C), (0xB2450, 0xB2454)] + [(0x12B34, 0x12B4A), (0x12B58, 0x12B6E), (0x4CFA2, 0x4CFA6), (0x55F7E, 0x55F82), (0x45B40, 0x45B44), (0xB2468, 0xB246C), (0xB2824, 0xB2828), (0xB6B6, 0xB6B8), (0xB794, 0xC188), (0x451B4, 0x451C6),
                                                   (0x4C864, 0x4C868), (0x44B9A, 0x44B9E)] * (image != "dump")
            code += [(0x4BF1C, 0x4BF20), (0x12408, 0x1240C), (0x124C0, 0x124C4), (0x10572, 0x10576), (0x62812, 0x62816)] * (image == "avrcp-debug")
            for start, end in code:
                rest[start:end] = stock[start:end]
            for address, (before, after) in sites.items():
                at, size = address - mp.BASE, len(after) // 2
                self.assertEqual((stock[at:at + size].hex(), zephyr[at:at + size].hex()), (before, after), hex(address))
                rest[at:at + size] = stock[at:at + size]
            self.assertEqual(bytes(rest), stock)


@unittest.skipUnless(READY, "needs firmware/ inputs, the MIPS toolchain and unicorn")
class TestAppSwitch(unittest.TestCase):
    def cycle(self, image):
        m = Module(mp.build(*stock_and_matrix(), image, 0x70701)[1])
        return [m.start_apps()] + [m.next_app() for _ in range(6)]

    def test_stock_reaches_the_uart_master_app(self):
        self.assertIn("tr_uartm", self.cycle("stock"))

    def test_patched_images_do_not(self):
        for image in ("dump", "avrcp", "avrcp-debug"):
            with self.subTest(image):
                apps = self.cycle(image)
                self.assertGreater(len(set(apps)), 1)
                self.assertNotIn("tr_uartm", apps)
                self.assertEqual("att" in apps, image == "dump")

    def test_disabled_key_presses(self):
        """Key 7 changes the app, key 42 changes between transmitter and receiver."""
        events = 0x04000007, 0x0400002A, 0x10000007, 0x10000001, 0x04000009
        stock = [[(6, 2)], [(6, 0x64)], [(6, 0x71)], [(6, 0xCF)], [(6, 0xC8)]]
        for image, want in (("stock", stock), ("dump", [[]] + stock[1:]), ("avrcp", [[], []] + stock[2:]), ("avrcp-debug", [[], []] + stock[2:])):
            with self.subTest(image):
                m = Module(mp.build(*stock_and_matrix(), image, 0x70701)[1])
                self.assertEqual([m.key(e) for e in events], want)


@unittest.skipUnless(READY, "needs firmware/ inputs, the MIPS toolchain and unicorn")
class TestMetadata(unittest.TestCase):
    image = "avrcp"

    @classmethod
    def setUpClass(cls):
        _, cls.zephyr, cls.symbols = mp.build(*stock_and_matrix(), cls.image, 0x70701)

    def setUp(self):
        self.m = Module(self.zephyr)
        self.m.symbols = self.symbols

    def tearDown(self):
        for guard in self.m.guards:
            self.assertEqual(self.m.read(guard, 16), b"\xee" * 16, "wrote past an allocation")

    def register(self, label=5, session=SESSION):
        return self.m.avrcp(0x31, b"\x02" + bytes(4), ctype=3, label=label, session=session)

    def test_device_name(self):
        """The firmware's settings reader (0xbf055f7c) with a stubbed store."""
        def read(key, stored, size):
            self.m.write(0xBFC7E700, b"\xee" * 40)
            self.m.stored_name = stored
            self.m.call(0xBF055F7C, key, 0xBFC7E700, size)
            return self.m.uc.reg_read(UC_MIPS_REG_V0), self.m.read(0xBFC7E700, 16)
        name, old = 0xBF0AB9F8, b"ZS285AH_TARNS\0"
        self.assertEqual(self.m.read(name, 8), b"BT_NAME\0")
        self.assertEqual(read(name, old, 32), (12, b"AGPTEK M3PL\0S\0\xee\xee"))
        self.assertEqual(read(name, old, 12), (12, b"AGPTEK M3PL\0" + b"\xee" * 4))
        self.assertEqual(read(name, old, 11), (11, old[:11] + b"\xee" * 5))
        self.assertEqual(read(name, b"", 32), (0, b"\xee" * 16))
        self.assertEqual(read(name + 1, old, 32), (14, old + b"\xee" * 2))

    def test_service_record(self):
        want = {0: 0x10000, 1: [0x110C], 4: [[0x100, 0x17], [0x17, 0x104]], 5: [0x1002], 9: [[0x110E, 0x106]],
                13: [[[0x100, 0x1B], [0x17, 0x104]]],
                0x100: b"AV Remote Control Target", 0x102: b"AGPTEK", 0x311: 0x51}
        for uuid, mtu in itertools.product((0x110C, 0x1002, 0x0100), (48, 100, 672)):
            with self.subTest(uuid=hex(uuid), mtu=mtu):
                (record,), rest = element(self.m.service_record(uuid, mtu))
                self.assertEqual((rest, record[::2]), (b"", sorted(want)))
                self.assertEqual(dict(zip(record[::2], record[1::2])), want)

    def test_controller_record_declares_volume_control(self):
        (record,), _ = element(self.m.service_record(0x110E, 672, register=0xBF045AF4))
        attributes = dict(zip(record[::2], record[1::2]))
        self.assertEqual((attributes[1], attributes[0x311]), ([0x110E, 0x110F], 2))

    def test_only_the_player_services_are_announced(self):
        self.m.stubs.update({0xBF075DD4: 0, 0xBF0455D8: 0})
        for name, uuid, want in (("A2DP Source", 0x110A, 1), ("AVRCP Target", 0x110C, 1), ("AVRCP Controller", 0x110F, 1),
                                 ("A2DP Sink", 0x110B, 0), ("Hands-Free", 0x111E, 0), ("Hands-Free Gateway", 0x111F, 0)):
            with self.subTest(name):
                records, _ = element(self.m.service_record(uuid, 672, register=0xBF06F590))
                self.assertEqual(len(records), want)

    def test_connects_audio_and_avrcp_but_not_as_a_phone(self):
        phone, audio, avrcp = 0xBF03D6BC, 0xBF03B174, 0xBF03BB0C
        stock = Module(mp.build(*stock_and_matrix(), "stock", 0x70701)[1])
        self.assertEqual(stock.connect(), [audio, avrcp, phone])
        self.assertEqual(self.m.connect(), [audio, avrcp])
        self.assertEqual((stock.stored_profiles(0x71), self.m.stored_profiles(0x71)), (0x60, 0x20))

    def test_device_class(self):
        """Portable audio player with the audio and capturing services; a receiver's class is unchanged."""
        for role, want in ((1, 0x28041C), (0, 0x240404)):
            self.m.stubs[0xBF056EA0] = role
            self.m.call(0xBF059F7C)
            self.assertEqual(self.m.uc.reg_read(UC_MIPS_REG_V0), want)

    def test_only_working_buttons_are_accepted(self):
        for released, key in itertools.product((0, 0x80), range(0x80)):
            button = bytes([0x48, 0x7C, key | released, 0])
            (reply,), calls = self.m.receive(b"\0" + button)
            works = key in (0x44, 0x45, 0x46, 0x4B, 0x4C)
            self.assertEqual(reply, b"\x92\x11\x0e" + bytes([9 if works else 8]) + button, hex(key))
            self.assertEqual(bool(calls), works, hex(key))

    def test_malformed_buttons_are_not_passed_on(self):
        for avc in ("01487c4400", "00487c7e0500195800 00", "00487c44", "00487c"):
            avc = bytes.fromhex(avc)
            self.assertEqual(self.m.receive(avc), ([b"\x92\x11\x0e\x08" + avc[1:]], []), avc.hex())

    def test_unknown_opcodes(self):
        for opcode in set(range(0x100)) - {0, 0x30, 0x31, 0x7C}:
            avc = bytes([1, 0x48, opcode, 0x44, 0])
            self.assertEqual(self.m.receive(avc), ([b"\x92\x11\x0e\x08" + avc[1:]], []), hex(opcode))
            self.assertEqual(self.m.receive(b"\x0a" + avc[1:], is_response=1), ([], []), hex(opcode))

    def test_parameters_longer_than_the_frame(self):
        for pdu, params in ((0x20, bytes(8) + b"\1\0\0\0\1"), (0x30, b""), (0x31, b"\2" + bytes(4)), (0x10, b"\3"), (0x99, b"")):
            for extra in (1, 0xFF00):
                frame = bytes([1, 0x48, 0, 0, 0x19, 0x58, pdu, 0]) + struct.pack(">H", len(params) + extra) + params
                self.assertEqual([parse(r) for r in self.m.frame(frame, 5, SESSION)], [(5, 10, pdu, b"\1")], (hex(pdu), extra))

    def test_short_frames(self):
        for opcode, size in itertools.product((0x7C, 0), range(3)):
            self.m.receive(bytes([0, 0x48, opcode])[:size])

    def test_commands_of_other_companies(self):
        for company, pdu in itertools.product(("0017f2", "ffffff", "001959", "011958"), (0x10, 0x20, 0x31, 0x50)):
            avc = b"\1\x48\0" + bytes.fromhex(company) + bytes([pdu, 0, 0, 5, 1]) + bytes(4)
            self.assertEqual(self.m.receive(avc), ([b"\x92\x11\x0e\x08" + avc[1:]], []), avc.hex())
        self.m.receive(b"\1\x48\0" + bytes.fromhex("0017f2") + b"\x20" + bytes(700))
        self.assertEqual(self.m.receive(bytes.fromhex("0148000017f2")), ([bytes.fromhex("92110e0848000017f2")], []), "nothing after the company")

    def test_query_before_any_track(self):
        self.assertEqual(self.m.attributes(1, 2), {1: b"", 2: b""})

    def test_all_fields(self):
        self.m.track(b"So What", b"Kind of Blue", b"Jazz", b"Miles Davis", 545)
        self.assertEqual(self.m.attributes(),
                         {1: b"So What", 2: b"Miles Davis", 3: b"Kind of Blue", 6: b"Jazz", 7: b"545000"})
        self.assertEqual(self.m.attributes(1, 4), {1: b"So What", 4: b""})

    def test_a_long_text_does_not_reach_the_next_field(self):
        """Each field in turn is sent last, longer than its place."""
        want = {1: b"Title", 2: b"Artist", 3: b"Album", 6: b"Genre"}
        for sub, attribute, size in ((2, 1, 72), (3, 3, 52), (4, 6, 52), (5, 2, 52)):
            self.m.host(b"\0")
            for other, text in ((2, b"Title"), (3, b"Album"), (4, b"Genre"), (5, b"Artist")):
                self.m.host(bytes([other]) + text + b"\0")
            self.m.host(bytes([sub]) + b"x" * (size + 8))
            self.m.host(b"\xff")
            self.assertEqual(self.m.attributes(1, 2, 3, 6), {**want, attribute: b"x" * size})

    def test_reply_length_around_256_bytes(self):
        sizes = set()
        for size in range(1, 72):
            self.m.track(b"t" * size, b"a" * 51, b"g" * 40 + bytes(12), b"r" * 51, 100)
            self.assertEqual(self.m.attributes()[1], b"t" * size)
            sizes.add(len(self.m.sent[0]))
        self.assertTrue(sizes >= set(range(250, 270)), sizes)

    def test_new_track_clears_old_fields(self):
        self.m.track(b"One", b"Album", b"Genre", b"Artist", 10)
        self.m.track(b"Two")
        self.assertEqual(self.m.attributes(), {1: b"Two"})
        self.m.track(b"One", b"Album", b"Genre", b"Artist", 10)

    def test_old_track_is_served_until_the_new_one_is_complete(self):
        self.m.track(b"One", b"Album", b"Genre", b"Artist", 10)
        before = self.m.attributes()
        for packet in (b"\0", b"\1\0\5", b"\2Two", b"\3B", b"\4C", b"\5D"):
            self.m.host(packet)
            self.assertEqual(self.m.attributes(), before)
        self.m.host(b"\xff")
        after = {1: b"Two", 2: b"D", 3: b"B", 6: b"C", 7: b"5000"}
        self.assertEqual(self.m.attributes(), after)
        self.m.host(b"\xff")  # the player repeats a command when it misses the answer
        self.assertEqual(self.m.attributes(), after)
        self.m.host(b"\2Three")  # the start packet was lost
        self.m.host(b"\xff")
        self.assertEqual(self.m.attributes(), {1: b"Three"})

    def test_oversized_fields_are_cut(self):
        limits = {2: (1, 72), 3: (3, 52), 4: (6, 52), 5: (2, 52)}
        for order in (sorted(limits), sorted(limits, reverse=True)):
            for sub in order:
                self.m.host(bytes([sub]) + bytes([64 + sub]) * 200)
            self.m.host(b"\xff")
            self.assertEqual(self.m.attributes(), {i: bytes([64 + sub]) * size for sub, (i, size) in limits.items()})

    def test_unpadded_fields_end_with_the_packet(self):
        self.m.host(b"\2" + b"T" * 72)
        self.m.host(b"\2AB")
        self.m.host(b"\xff")
        self.assertEqual(self.m.attributes(1), {1: b"AB"})
        self.m.host(b"\2" + "月".encode() * 24)
        self.m.host(b"\2" + "月".encode()[:2])  # the old text would complete the character
        self.m.host(b"\xff")
        self.assertEqual(self.m.attributes(1), {1: b""})
        self.m.host(b"\1\0\5")
        self.m.host(b"\1\7")  # too short for a duration
        self.m.host(b"\xff")
        self.assertEqual(self.m.attributes(7), {7: b"5000"})

    def test_longest_fields_across_the_ring_wrap(self):
        self.m.track(b"T" * 72, b"A" * 52, b"G" * 49 + b"\0\xff\xff", b"R" * 52, 65535, at=560)
        self.assertEqual([len(v) for v in self.m.attributes().values()], [72, 52, 52, 3, 3, 49, 8])

    def test_track_numbers(self):
        """The patched player ends the genre early and adds the track number and the number of tracks."""
        for number, total, want in ((3, 12, {4: b"3", 5: b"12"}), (255, 255, {4: b"255", 5: b"255"}), (7, 0, {4: b"7"}), (0, 0, {})):
            self.m.track(b"One", genre=b"Jazz".ljust(50, b"\0") + bytes([number, total]))
            self.assertEqual(self.m.attributes(), {1: b"One", 6: b"Jazz"} | want)
        self.m.track(b"One", genre=b"G" * 40 + bytes(10) + b"\x0a\x0b")
        self.assertEqual(self.m.attributes(4, 5, 6), {4: b"10", 5: b"11", 6: b"G" * 40})
        self.m.track(b"One", genre=b"G" * 17 + b"\0\x0a\x0b")
        self.assertEqual(self.m.attributes(4, 5, 6), {4: b"", 5: b"", 6: b"G" * 17}, "the stock player's packet has no numbers")
        for genre in (b"G" * 18, b"G" * 19, b"G" * 20):  # from an unpatched player
            self.m.track(b"One", genre=genre)
            self.assertEqual(self.m.attributes(), {1: b"One", 6: genre})

    def test_text_is_valid_utf8(self):
        for want, raw in (("Café Ñandú", player_utf8("Café Ñandú")), ("月亮代表我的心", player_utf8("月亮代表我的心")),
                          ("Björk", b"\xef\xbb\xbf" + "Björk".encode()), ("A?B", player_utf8("A😀B")),
                          ("A😀B", "A😀B".encode()), ("a?b", b"a\xffb"),
                          ("月" * 23, ("月" * 24).encode()[:71]), ("月" * 4, ("月" * 5).encode()[:13] + bytes(20))):
            with self.subTest(want):
                self.assertEqual(self.m.title(raw), want)

    def test_utf8_boundaries(self):
        for text in ("\x7f", "\x80", "\u07ff", "\u0800", "\ud7ff", "\ue000", "\ufefe", "\uffff", "\U00010000", "\U0010ffff"):
            with self.subTest(text.encode().hex()):
                self.assertEqual(self.m.title(b"a" + text.encode() + b"b"), "a" + text + "b")
        for raw in ("80", "bf", "c0af", "c1bf", "e09fbf", "f08fbfbf", "f4908080", "f5808080", "ff"):
            with self.subTest(raw):
                self.assertRegex(self.m.title(b"a" + bytes.fromhex(raw) + b"b"), r"^a\?+b$")
        for surrogate, want in (("eda080", "?"), ("edafbf", "?"), ("edb080", ""), ("edbfbf", "")):
            self.assertEqual(self.m.title(b"a" + bytes.fromhex(surrogate) + b"b"), "a" + want + "b")

    def test_random_track_packets(self):
        rng = random.Random(1)
        for _ in range(300):
            self.m.host(bytes([rng.randrange(7)]) + rng.randbytes(rng.randrange(74)), rng.randrange(RING_SIZE))
            self.m.host(b"\xff")
            for value in self.m.attributes().values():
                value.decode()

    def test_track_change_is_announced_once_per_registration(self):
        self.assertEqual(self.register(label=7), [(7, 15, 0x31, b"\x02" + b"\xff" * 8)])  # no track yet
        self.m.track(b"One")
        self.m.write(SESSION + 146, [3])
        self.assertEqual(self.m.run_work(), [(7, 13, 0x31, b"\x02" + bytes(8))])
        self.assertEqual(self.m.read(SESSION + 146, 1), b"\3")
        self.m.track(b"Two")
        self.assertEqual(self.m.run_work(), [])
        self.assertEqual(self.register(), [(5, 15, 0x31, b"\x02" + bytes(8))])

    def test_quick_skips_give_one_notice_with_the_latest_title(self):
        for i in range(5):
            self.register()
            self.m.track(b"skipped")
            self.m.track(b"song %d" % i)
            self.assertEqual(len(self.m.run_work()), 1)
            self.assertEqual(self.m.attributes(1), {1: b"song %d" % i})

    def test_two_receivers_are_each_notified(self):
        self.register(1)
        self.register(2, SESSION + 0x200)
        self.register(3)  # the first one again: replaces its own entry
        self.m.track(b"One")
        self.assertEqual([r[:2] for r in self.m.run_work()], [(3, 13), (2, 13)])
        self.m.track(b"Two")
        self.assertEqual(self.m.run_work(), [])
        self.register(1)
        self.register(2, SESSION + 0x200)
        self.register(4, SESSION + 0x200)
        self.m.track(b"Three")
        self.assertEqual([r[:2] for r in self.m.run_work()], [(1, 13), (4, 13)])

    def test_low_memory_is_retried(self):
        for pages in (0, 1):
            self.m.free_pages(pages)
            self.m.track(b"One")
            self.assertEqual(self.register(), [(5, 15, 0x31, b"\x02" + b"\xff" * 8)])
            self.assertEqual(self.m.play_status(), (0xFFFFFFFF, 0xFFFFFFFF, 0))
            self.assertEqual((self.m.run_work(), self.m.attributes(1), self.m.live), ([], {1: b""}, 0))
        self.m.free_pages(2)
        self.m.track(b"Two")
        self.assertEqual((self.m.attributes(1), self.m.live), ({1: b"Two"}, 1 + (self.image == "avrcp-debug")))  # and the log

    def test_no_reply_buffer(self):
        self.m.track(b"One")
        self.m.run_work()
        self.m.buffers = False
        self.assertEqual((self.register(), self.m.avrcp(0x20, bytes(9))), ([], []))
        self.m.buffers = True
        self.register()
        self.m.track(b"Two")
        self.m.buffers = False
        self.assertEqual(self.m.run_work(), [])

    def test_disconnected_receiver_is_not_notified(self):
        self.register()
        self.m.track(b"One")
        self.m.write(SESSION, p32(0))
        self.assertEqual(self.m.run_work(), [])

    def test_capabilities_list_every_event(self):
        self.assertEqual(self.m.avrcp(0x10, b"\x03"), [(5, 12, 0x10, bytes([3, 11, *range(1, 12)]))])

    def test_the_only_player(self):
        """Formats: AVRCP 1.6.3, sections 24.11 to 24.13."""
        for event, want in ((7, b"\7\0"), (10, b"\x0a"), (11, b"\x0b\0\1\0\0")):
            for _ in range(2):
                self.assertEqual(self.m.avrcp(0x31, bytes([event]) + bytes(4), ctype=3), [(5, 15, 0x31, want)])
        self.assertEqual(self.m.avrcp(0x60, b"\0\1", ctype=0), [(5, 9, 0x60, b"\4")])
        for player in (b"\0\0", b"\0\2", b"\1\1"):
            self.assertEqual(self.m.avrcp(0x60, player, ctype=0), [(5, 10, 0x60, b"\x11")])

    def register_all(self, *events, label=5, session=SESSION):
        for event in events:
            replies = self.m.avrcp(0x31, bytes([event]) + bytes(4), ctype=3, label=label, session=session)
            self.assertEqual([r[:3] + (r[3][0],) for r in replies], [(label, 15, 0x31, event)])

    def events(self, replies):
        self.assertTrue(all(r[1:3] == (13, 0x31) for r in replies))
        return [r[3][0] for r in replies]

    def test_notices_at_a_new_song(self):
        """The end is only announced if the song before was played to its end."""
        self.register_all(3, 4, 9)
        self.assertEqual(self.m.avrcp(0x31, b"\3" + bytes(4), ctype=3), [(5, 15, 0x31, b"\3")])
        self.m.play_state(7)
        self.m.track(b"One", seconds=100)
        self.assertEqual(self.m.work(), [(5, 13, 0x31, b"\4"), (5, 13, 0x31, b"\x09")])
        for clock, want in ((97000, [5, 2, 4, 9]), (99000, [3, 5, 2, 4, 9]), (101500, [3, 5, 2, 4, 9])):
            self.register_all(2, 3, 4, 5, 9)
            self.m.work()
            self.m.now += clock
            self.m.clock(self.m.now)
            self.m.track(b"Next", seconds=100)
            self.m.track(b"Skipped", seconds=100)
            self.assertEqual(self.events(self.m.work()), want, clock)
            self.m.track(b"Not registered", seconds=100)
            self.assertEqual(self.m.work(), [])

    def test_no_end_without_a_length(self):
        self.m.play_state(7)
        self.m.track(b"One")
        self.register_all(3)
        self.m.clock(900000)
        self.m.track(b"Two", seconds=100)
        self.assertEqual(self.m.work(), [])

    def test_end_of_the_last_song(self):
        """No song follows, but the sound stops. The end is announced once, unless the song goes back."""
        other = SESSION + 0x400
        self.m.track(b"One", seconds=100)
        self.m.work()
        self.m.play_state(7)
        self.register_all(3, label=4)
        self.register_all(3, label=6, session=other)
        self.m.clock(50000)
        self.assertEqual(self.m.play_state(9), [])
        self.m.play_state(7)
        self.m.clock(100500)
        self.assertEqual(self.m.play_state(9), [(4, 13, 0x31, b"\3"), (6, 13, 0x31, b"\3")])
        self.register_all(3)
        self.m.track(b"Two", seconds=100)
        self.assertEqual(self.m.work(), [])
        self.m.play_state(7)
        for _ in range(2):
            self.m.seconds(50)
            self.m.seconds(99)
            self.m.work()
            self.assertEqual(self.events(self.m.play_state(9)), [3])
            self.register_all(3)
            self.m.play_state(7)
            self.assertEqual(self.m.play_state(9), [], "announced already")
            self.m.play_state(7)

    def test_going_back_to_the_start(self):
        self.m.track(b"One", seconds=100)
        self.m.work()
        self.register_all(4)
        self.m.seconds(0)
        self.m.seconds(30)
        self.assertEqual(self.m.work(), [])
        self.m.seconds(0)
        self.assertEqual(self.events(self.m.work()), [4])

    def test_new_notices_with_low_memory(self):
        self.m.free_pages(1)
        self.register_all(3, 4, 7, 9)

    def ask_position(self, seconds, label=5, session=SESSION):
        ((*head, params),) = self.m.avrcp(0x31, b"\5" + struct.pack(">I", seconds), ctype=3, label=label, session=session)
        self.assertEqual(head, [label, 15, 0x31])
        return self.position(params)

    def position(self, params):
        self.assertEqual((len(params), params[0]), (5, 5))
        return struct.unpack(">I", params[1:])[0]

    def notices(self, replies):
        self.assertTrue(all(r[1:3] == (13, 0x31) for r in replies))
        return [(r[0], self.position(r[3])) for r in replies]

    def test_position_notices(self):
        self.assertEqual(self.ask_position(1), 0xFFFFFFFF)
        self.m.track(b"One", seconds=100)
        self.assertEqual(self.notices(self.m.work()), [(5, 0)])
        self.m.play_state(7)
        self.assertEqual(self.ask_position(10, label=7), 0)
        self.assertEqual(self.m.work(), [])
        self.assertEqual(self.m.wait(9000), [])
        self.assertEqual(self.notices(self.m.wait(1010)), [(7, 10010)])
        self.assertEqual(self.m.wait(60000), [], "one notice per registration")
        for seconds in (0, 1):
            self.ask_position(seconds)
            self.m.work()
            self.assertEqual(len(self.m.wait(1010)), 1)
        self.ask_position(0xFFFFFFFF)  # BlueZ
        self.assertEqual((self.m.work(), self.m.wait(20000)), ([], []))
        self.m.track(b"Two", seconds=100)
        self.assertEqual(self.notices(self.m.work()), [(5, 0)])

    def test_position_notices_on_pause_and_seek(self):
        self.m.track(b"One", seconds=100)
        self.m.work()
        self.m.play_state(7)
        self.ask_position(5)
        self.m.work()
        self.m.wait(2000)
        self.assertEqual(self.notices(self.m.play_state(9)), [(5, 2000)])
        self.assertEqual(self.ask_position(5), 2000)
        self.assertEqual((self.m.work(), self.m.wait(20000)), ([], []))
        self.m.seconds(50)
        self.assertEqual(self.notices(self.m.work()), [(5, 50000)])
        self.ask_position(5)
        self.m.work()
        self.assertEqual(self.notices(self.m.play_state(7)), [(5, 50000)])
        self.ask_position(5)
        self.m.work()
        self.m.seconds(51)  # no seek
        self.assertEqual(self.m.work(), [])

    def test_position_notices_for_two_receivers(self):
        other = SESSION + 0x200
        self.m.track(b"One", seconds=100)
        self.m.work()
        for session in (SESSION, other):
            self.m.play_state(7, session)
        self.ask_position(10, 1)
        self.m.work()
        self.ask_position(4, 2, other)
        self.m.work()
        self.assertEqual(self.notices(self.m.wait(4010)), [(2, 4010)])
        self.assertEqual(self.notices(self.m.wait(6010)), [(1, 10020)])
        self.ask_position(4)
        self.m.work()
        self.m.write(SESSION, p32(0))
        self.assertEqual(self.m.wait(4010), [], "disconnected")

    def test_a_pause_sends_the_position_to_each_receiver(self):
        other = SESSION + 0x200
        self.m.track(b"One", seconds=100)
        self.m.work()
        for label, session in ((1, SESSION), (2, other)):
            self.m.play_state(7, session)
            self.ask_position(10, label, session)
        self.m.work()
        self.m.clock(3000)
        for label, session in ((1, SESSION), (2, other)):
            self.assertEqual(self.notices(self.m.play_state(9, session)), [(label, 3000)])

    def volume_callbacks(self):
        self.m.write(0xBFC28718, [1])  # transmitter mode
        self.m.write(0xBFC7E700, p32(0xBFC7E301) * 7)
        self.m.write(0xBFC27624, p32(0xBFC7E700))

    def test_play_state_changes_keep_their_own_label(self):
        """The firmware's own sender would use the label of the latest registration."""
        self.volume_callbacks()
        self.assertEqual(self.m.avrcp(0x31, b"\1" + bytes(4), ctype=3, label=4), [(4, 15, 0x31, b"\1\0")])
        self.assertEqual([r[:3] for r in self.m.avrcp(0x31, b"\2" + bytes(4), ctype=3, label=6)], [(6, 15, 0x31)])
        self.assertEqual(self.m.play_state(7), [(4, 13, 0x31, b"\1\1")])
        self.assertEqual(self.m.play_state(9), [])  # one notice per registration
        self.assertEqual([r[3] for r in self.m.avrcp(0x31, b"\1" + bytes(4), ctype=3)], [b"\1\0"])
        self.assertEqual(self.m.play_state(9), [(5, 13, 0x31, b"\1\2")])

    def test_play_state_with_low_memory_uses_the_original_sender(self):
        self.m.free_pages(1)
        self.m.write(SESSION + 140, p32(1 << 1) + bytes([0, 0, 0, 3, 0]))
        self.assertEqual(self.m.play_state(7), [(3, 13, 0x31, b"\1\1")])

    def test_play_status_of_a_new_connection(self):
        """The firmware starts every connection as stopped, also with a paused song."""
        def register():
            return [r[3] for r in self.m.avrcp(0x31, b"\1" + bytes(4), ctype=3)]
        self.volume_callbacks()
        self.assertEqual((register(), self.m.play_status()[2]), ([b"\1\0"], 0))
        self.m.track(b"One", seconds=100)
        self.m.work()
        self.assertEqual((self.m.play_status()[2], register()), (2, [b"\1\2"]))
        for state in (6, 9):  # the audio channel opens, or stays paused: still the same status
            self.assertEqual(self.m.play_state(state), [])
        self.assertEqual(self.m.play_state(7), [(5, 13, 0x31, b"\1\1")])

    def keep_session(self, session):
        """frame() clears the session; the firmware does not."""
        write = self.m.write
        return lambda address, data: None if address == session and len(data) == 256 else write(address, data)

    def test_a_receiver_that_connects_during_a_song_is_told_it_plays(self):
        """Its AVRCP channel can open after the sound has started. The firmware tells only open channels about that."""
        def register(label, session):
            return [r[3] for r in self.m.avrcp(0x31, b"\1" + bytes(4), ctype=3, label=label, session=session)]
        self.volume_callbacks()
        late = SESSION + 0x400
        self.m.play_state(7)
        self.assertEqual(register(4, late), [b"\1\0"], "sound without a song")
        self.m.track(b"One", seconds=100)
        self.m.settings()
        with mock.patch.object(self.m, "write", self.keep_session(late)):
            self.m.avrcp(0x30, b"", session=late)  # a poll before the notice
        self.assertEqual(self.m.work(), [(4, 13, 0x31, b"\1\1")], "a receiver that only waits for notices")
        register(4, late)
        self.m.track(b"Two", seconds=100)
        self.assertEqual(self.m.work(), [], "already known")
        self.assertEqual((self.m.play_status()[2], register(4, late)), (1, [b"\1\1"]))
        self.m.settings(paused=True)
        self.assertEqual(self.m.work() + self.m.play_state(9, late), [(4, 13, 0x31, b"\1\2")], "one notice")

    def test_a_song_that_goes_on_after_a_reconnect_is_announced(self):
        """The first answer is "paused", and the player's report comes later. The firmware may stay silent."""
        self.volume_callbacks()
        self.m.track(b"One", seconds=100)
        self.m.settings(paused=True)
        self.m.work()
        with mock.patch.object(self.m, "write", self.keep_session(SESSION)):
            self.assertEqual([r[3] for r in self.m.avrcp(0x31, b"\1" + bytes(4), ctype=3, label=4)], [b"\1\2"])
            self.ask_position(2, label=6)
            self.m.work()
            self.m.settings()
            self.m.seconds(30)
            self.assertEqual(self.m.work(), [(4, 13, 0x31, b"\1\1"), (6, 13, 0x31, b"\5" + struct.pack(">I", 30000))])
            self.assertEqual(self.m.play_state(7), [], "already known")

    def test_a_pause_reported_after_the_registration_is_announced(self):
        """The player sends a paused song only after the connection, so the first answer can be too early."""
        def register(label, session=SESSION):
            return self.m.avrcp(0x31, b"\1" + bytes(4), ctype=3, label=label, session=session)
        self.volume_callbacks()
        other = SESSION + 0x400
        self.assertEqual(register(4) + register(6, other), [(4, 15, 0x31, b"\1\0"), (6, 15, 0x31, b"\1\0")])
        self.m.settings(paused=True)
        self.assertEqual(self.m.work(), [], "no song yet")
        self.m.track(b"One", seconds=100)
        self.assertEqual(self.m.work(), [], "a song without sound")
        self.m.settings(paused=True)
        self.assertEqual(self.m.work(), [(4, 13, 0x31, b"\1\2"), (6, 13, 0x31, b"\1\2")])
        self.assertEqual([r[3] for r in register(4)], [b"\1\2"])
        self.m.settings(paused=True)
        self.assertEqual((self.m.work(), self.m.play_state(9)), ([], []), "already known")
        self.m.settings()
        self.assertEqual(self.m.work(), [(4, 13, 0x31, b"\1\1")])

    def test_a_silent_stream_is_not_playing(self):
        """The module opens its audio stream 2 seconds after connecting, also while the player is paused."""
        def register(label, event=1):
            return [r[3] for r in self.m.avrcp(0x31, bytes([event]) + p32(1 << 24), ctype=3, label=label)]
        self.volume_callbacks()
        for stream_first in (False, True):
            with self.subTest(stream_first=stream_first), mock.patch.object(self.m, "write", self.keep_session(SESSION)):
                self.m.track(b"One", seconds=100)
                self.m.settings()
                self.m.work()
                register(4)
                if stream_first:
                    self.m.play_state(7)
                    register(4)
                self.m.settings(paused=True)
                self.m.seconds(16)
                self.assertEqual(self.m.work(), [(4, 13, 0x31, b"\1\2")])
                self.assertEqual(register(4), [b"\1\2"])
                self.assertEqual(self.m.play_state(7), [])
                self.m.clock(self.m.now + 5000)
                self.assertEqual(self.m.play_status()[1:], (16000, 2))
                self.m.settings()
                self.assertEqual(self.m.work(), [(4, 13, 0x31, b"\1\1")])
                self.m.play_state(9)

    def test_a_receiver_that_only_wants_the_position_hears_of_a_resume(self):
        self.volume_callbacks()
        self.m.track(b"One", seconds=100)
        self.m.settings(paused=True)
        self.m.seconds(16)
        self.m.work()
        self.m.play_state(7)
        self.ask_position(2, label=6)
        self.assertEqual(self.m.work(), [])
        self.m.settings()
        self.assertEqual(self.m.work(), [(6, 13, 0x31, b"\5" + struct.pack(">I", 16000))])

    def test_a_new_connection_starts_without_registrations(self):
        """It can get the connection address of the one before."""
        self.volume_callbacks()
        self.m.stubs[0xBF04BCA0] = 0
        other = SESSION + 0x400
        for session in (SESSION, other):
            for event in (1, 2, 3, 4, 5, 6, 8, 9):
                self.assertEqual(len(self.m.avrcp(0x31, bytes([event]) + p32(1 << 24), ctype=3, session=session, label=session >> 10 & 15)), 1)
        self.m.work()
        self.m.call(self.symbols["disconnected"], SESSION)
        self.m.track(b"One", seconds=100)
        self.m.settings(1, 1, paused=True, battery=3)
        self.m.seconds(0)
        replies = self.m.work() + self.m.play_state(7) + self.m.play_state(7, other)
        self.assertEqual({r[0] for r in replies}, {other >> 10 & 15})
        self.assertEqual(sorted(r[3][0] for r in replies), [1, 2, 4, 5, 6, 8, 9])

    def test_a_receiver_that_registers_again_is_stored_once(self):
        """Also when the place before its own has become free."""
        def register(label, session=SESSION):
            return self.m.avrcp(0x31, b"\1" + bytes(4), ctype=3, label=label, session=session)
        self.volume_callbacks()
        other = SESSION + 0x400
        register(6, other)
        register(4)
        self.assertEqual(self.m.play_state(7, other), [(6, 13, 0x31, b"\1\1")])
        register(5)
        self.assertEqual(self.m.play_state(7), [(5, 13, 0x31, b"\1\1")])
        self.assertEqual(self.m.play_state(9), [], "one notice per registration")

    def test_a_poll_does_not_replace_the_pause_notice(self):
        self.volume_callbacks()
        self.assertEqual(self.m.avrcp(0x31, b"\1" + bytes(4), ctype=3), [(5, 15, 0x31, b"\1\0")])
        self.m.track(b"One", seconds=100)
        self.m.work()
        self.assertEqual(self.m.play_status()[2], 2)
        self.m.settings(paused=True)
        self.assertEqual(self.m.work(), [(5, 13, 0x31, b"\1\2")])
        self.assertEqual(self.m.play_state(9), [])

    def test_the_clock_follows_the_player(self):
        """A lost connection hides the pause from the module, but the player reports it on the next one."""
        self.m.track(b"One", seconds=100)
        self.m.play_state(7)
        self.m.settings(paused=True)
        self.m.seconds(30)
        self.m.clock(20000)
        self.assertEqual(self.m.play_status()[1:], (30000, 2))
        self.m.settings()
        self.m.clock(25000)
        self.assertEqual(self.m.play_status()[1], 35000)

    def current(self):
        ((*head, params),) = self.m.avrcp(0x13, b"\2\2\3")
        self.assertEqual((head, params[0]), ([5, 12, 0x13], 2))
        return dict(zip(params[1::2], params[2::2]))

    def change(self, *pairs):
        """SetPlayerApplicationSettingValue; returns the keys that the player receives."""
        self.m.uart = []
        self.assertEqual(self.m.avrcp(0x14, bytes([len(pairs) // 2, *pairs]), ctype=0), [(5, 9, 0x14, b"")])
        for packet in self.m.uart:
            self.assertEqual((packet[:4], len(packet), sum(packet[1:]) & 255), (b"\xaa\0\3\1", 7, 0))
        return [packet[4] for packet in self.m.uart]

    def test_shuffle_and_repeat_are_listed(self):
        """Attributes and values: AVRCP 1.6.3, appendix F."""
        self.assertEqual(self.m.avrcp(0x11, b""), [(5, 12, 0x11, b"\2\2\3")])
        self.assertEqual(self.m.avrcp(0x12, b"\2"), [(5, 12, 0x12, b"\3\1\2\3")])
        self.assertEqual(self.m.avrcp(0x12, b"\3"), [(5, 12, 0x12, b"\2\1\2")])
        for params in (b"", b"\1", b"\4", b"\x80"):
            self.assertEqual(self.m.avrcp(0x12, params), [(5, 10, 0x12, b"\1")], params)

    def test_current_shuffle_and_repeat(self):
        self.assertEqual(self.current(), {2: 3, 3: 1})  # the player's defaults
        for repeat, value in enumerate((1, 2, 3, 1)):  # repeat 3 plays the start of each song
            for shuffle in (0, 1):
                self.m.settings(shuffle, repeat, at=RING_SIZE - 5)
                self.assertEqual(self.current(), {2: value, 3: shuffle + 1})
        self.assertEqual(self.m.avrcp(0x13, b"\1\3"), [(5, 12, 0x13, b"\1\3\2")])
        self.assertEqual(self.m.avrcp(0x13, b"\2\3\2"), [(5, 12, 0x13, b"\2\3\2\2\1")])
        for params in (b"", b"\0", b"\1", b"\2\2", b"\1\1", b"\2\2\4", b"\3\2\3\2", b"\xff" + b"\2" * 40):
            self.assertEqual(self.m.avrcp(0x13, params), [(5, 10, 0x13, b"\1")], params)

    def test_a_receiver_changes_shuffle_and_repeat(self):
        self.assertEqual(self.change(2, 1), [0x80])
        self.assertEqual(self.change(3, 2), [0x90], "keeps a change that the player has not reported yet")
        self.assertEqual(self.current(), {2: 3, 3: 1}, "the player decides what is current")
        self.m.settings(1, 1)
        self.assertEqual(self.change(2, 3, 3, 1), [0x82])
        self.m.settings(0, 3)
        self.assertEqual(self.change(3, 2), [0x90])
        self.m.uart = []
        for params in (b"", b"\0", b"\1\2", b"\1\2\0", b"\1\2\4", b"\1\3\3", b"\1\1\1", b"\2\2\1\3\0", b"\2\2\1", b"\xff" + b"\2\1" * 20):
            self.assertEqual(self.m.avrcp(0x14, params, ctype=0), [(5, 10, 0x14, b"\1")], params)
        self.assertEqual(self.m.uart, [])

    def test_changed_settings_are_announced_once_per_registration(self):
        def register(label, session=SESSION):
            return self.m.avrcp(0x31, b"\x08" + bytes(4), ctype=3, label=label, session=session)
        other = SESSION + 0x400
        for session, label in ((SESSION, 4), (other, 6)):
            self.assertEqual(register(label, session), [(label, 15, 0x31, b"\x08\2\2\3\3\1")])
        self.m.settings()
        self.m.settings(paused=True)
        self.assertEqual(self.m.work(), [], "nothing changed")
        self.m.settings(1, 1)
        want = b"\x08\2\2\2\3\2"
        self.assertEqual(self.m.work(), [(4, 13, 0x31, want), (6, 13, 0x31, want)])
        self.m.settings(0, 1)
        self.assertEqual(self.m.work(), [])
        register(4)
        self.m.settings(0, 1, battery=3)
        self.assertEqual(self.m.work(), [], "an old change is not announced again")

    def test_the_lowest_settings_value(self):
        """0xff00 has no bit set, 0xfeff is the last position."""
        self.m.track(b"One", seconds=0xFFFF)
        self.m.seconds(0xFF00)
        self.assertEqual((self.current(), self.m.play_status()[1]), ({2: 1, 3: 1}, 0))
        self.m.settings()
        self.m.seconds(0xFEFF)
        self.assertEqual((self.current(), self.m.play_status()[1]), ({2: 3, 3: 1}, 0xFEFF * 1000))

    def test_song_info_without_a_song(self):
        self.m.settings()
        self.assertEqual(self.m.attributes(), {1: b""})
        self.assertEqual(self.m.attributes(1, 2, 7), {1: b"", 2: b"", 7: b""})

    def test_battery_status(self):
        """0 normal, 1 warning, 2 critical, 3 external power, 4 full. Each change is announced once per registration."""
        def register(label, session=SESSION):
            return self.m.avrcp(0x31, b"\x06" + bytes(4), ctype=3, label=label, session=session)
        other = SESSION + 0x400
        self.assertEqual(register(4), [(4, 15, 0x31, b"\6\0")])
        self.assertEqual(register(6, other), [(6, 15, 0x31, b"\6\0")])
        self.m.settings()
        self.m.settings(paused=True)
        self.assertEqual(self.m.work(), [], "nothing changed")
        for battery in (3, 4, 0, 1, 2):
            self.m.settings(battery=battery, at=RING_SIZE - 5)
            want = bytes([6, battery])
            self.assertEqual(self.m.work(), [(4, 13, 0x31, want), (6, 13, 0x31, want)])
            self.m.settings(battery=(battery + 1) % 5)
            self.assertEqual(self.m.work(), [], "not registered again")
            self.m.settings(battery=battery)
            self.assertEqual(self.m.work(), [], "not registered again")
            self.assertEqual(register(4) + register(6, other), [(4, 15, 0x31, want), (6, 15, 0x31, want)])

    def test_battery_and_settings_are_announced_apart(self):
        for event in (6, 8):
            self.m.avrcp(0x31, bytes([event]) + bytes(4), ctype=3)
        self.m.settings(battery=1)
        self.assertEqual([r[3][0] for r in self.m.work()], [6])
        self.assertEqual(self.current(), {2: 3, 3: 1})
        self.m.settings(1, 1, battery=1)
        self.assertEqual([r[3][0] for r in self.m.work()], [8])
        self.assertEqual(self.current(), {2: 2, 3: 2})
        for event in (6, 8):
            self.m.avrcp(0x31, bytes([event]) + bytes(4), ctype=3)
        self.m.settings(battery=4)
        self.assertEqual(sorted(r[3][0] for r in self.m.work()), [6, 8])

    def test_settings_do_not_move_the_position(self):
        self.m.play_state(7)
        self.m.track(b"One", seconds=100)
        self.m.seconds(40)
        self.m.settings(1, 1)
        self.assertEqual(self.m.play_status()[:2], (100000, 40000))

    def test_settings_with_low_memory(self):
        self.m.free_pages(1)
        for event in (6, 8):
            self.assertEqual([r[:3] for r in self.m.avrcp(0x31, bytes([event]) + bytes(4), ctype=3)], [(5, 15, 0x31)])
        self.assertEqual(self.current(), {2: 3, 3: 1})
        self.assertEqual(self.change(3, 2), [0x92])

    def test_position(self):
        self.m.clock(1000)
        self.assertEqual(self.m.play_status(), (0xFFFFFFFF, 0xFFFFFFFF, 0))
        self.m.play_state(7)
        self.m.clock(5000)
        self.m.track(b"One", seconds=100)
        for now, state, position in ((5000, None, 0), (15000, None, 10000), (15000, 9, 10000), (60000, None, 10000),
                                     (60000, 7, 10000), (70000, None, 20000), (900000, None, 100000)):
            self.m.clock(now)
            if state:
                self.m.play_state(state)
            self.assertEqual(self.m.play_status()[:2], (100000, position), now)
        self.m.track(b"Two", seconds=50)
        self.assertEqual(self.m.play_status()[:2], (50000, 0))
        self.m.track(b"Unknown length")
        self.assertEqual(self.m.play_status()[:2], (0xFFFFFFFF, 0xFFFFFFFF))

    def test_position_from_the_player(self):
        self.m.seconds(9)  # before any song
        self.m.play_state(7)
        self.m.clock(1000)
        self.m.track(b"One", seconds=60000)
        self.m.seconds(50000)
        self.assertEqual(self.m.play_status()[:2], (60000000, 50000000))
        self.m.clock(3000)
        self.assertEqual(self.m.play_status()[1], 50002000)
        self.m.play_state(9)
        self.m.seconds(20, at=RING_SIZE - 5)
        self.m.clock(9000)
        self.assertEqual(self.m.play_status()[1], 20000)
        self.m.play_state(7)
        self.m.clock(10000)
        self.assertEqual(self.m.play_status()[1], 21000)
        self.m.track(b"Two", seconds=100)
        self.assertEqual(self.m.play_status()[1], 0)

    def test_a_lost_connection_stops_the_clock(self):
        self.volume_callbacks()
        self.m.stubs.update({0xBFC7E300: 0, 0xBF077870: 0})
        self.m.call(self.m.word(mp.DISCONNECTED_PTR) & ~1, SESSION)  # before any song
        self.m.track(b"One", seconds=94)
        self.m.settings()
        self.m.seconds(5)
        self.m.play_state(7)
        self.m.clock(3000)
        self.m.call(self.m.word(mp.DISCONNECTED_PTR) & ~1, SESSION)
        self.m.clock(600000)
        self.assertEqual(self.m.play_status()[1], 8000)

    def test_every_request_is_answered(self):
        self.m.track(b"One")
        for pdu, want in ((0x17, (10, b"\0")), (0x18, (9, b"")), (0x40, (10, b"\1")), (0x41, (10, b"\1")),
                          (0x15, (10, b"\0")), (0xFF, (10, b"\0"))):
            for params in (b"", bytes(3)):
                self.assertEqual(self.m.avrcp(pdu, params), [(5, want[0], pdu, want[1])], hex(pdu))
        self.assertEqual(self.m.avrcp(0x31, b"", ctype=3), [(5, 10, 0x31, b"\1")])
        self.assertEqual(self.m.avrcp(0x31, b"\5" + bytes(3), ctype=3), [(5, 10, 0x31, b"\1")])
        for size in range(2):
            self.assertEqual(self.m.avrcp(0x60, bytes(size), ctype=0), [(5, 10, 0x60, b"\1")])
        for event in (0, 12, 13, 14):
            self.assertEqual(self.m.avrcp(0x31, bytes([event]) + bytes(4), ctype=3), [(5, 10, 0x31, b"\1")], event)

    def test_volume_belongs_to_the_receiver(self):
        """The player asks for the receiver's volume and follows it, but has none that a receiver could set."""
        sig = bytes.fromhex("48 00 00 19 58")
        self.assertEqual(self.m.receive(b"\0" + sig + bytes.fromhex("50 00 00 01 40")),
                         ([b"\x92\x11\x0e\x0a" + sig + bytes.fromhex("50 00 00 01 00")], []))
        for ctype, calls in ((15, []), (13, [(3, 13, 0x40)])):
            self.assertEqual(self.m.receive(bytes([ctype]) + sig + bytes.fromhex("31 00 00 02 0d 40"), is_response=1), ([], calls))

    def test_title_is_always_sent(self):
        self.assertEqual(self.m.attributes(), {1: b""})
        self.m.track(artist=b"Artist")
        self.assertEqual(self.m.attributes(), {1: b"", 2: b"Artist"})

    def test_other_requests_reach_the_original_handler(self):
        handed_over = []

        def original(uc, address, size, _):
            if (address | 0xA0000000) & 0xFFFFFFFF == 0xBF04C2B4:
                handed_over.append(tuple(self.m._args()[:3]))
                self.m._return()

        self.m.uc.hook_add(UC_HOOK_CODE, original)
        attributes = bytes([1, 0x48, 0, 0, 0x19, 0x58, 0x20, 0, 0, 9]) + bytes(9)
        track = bytes([3, 0x48, 0, 0, 0x19, 0x58, 0x31, 0, 0, 5, 2]) + bytes(4)
        capabilities = bytes([1, 0x48, 0, 0, 0x19, 0x58, 0x10, 0, 0, 1, 3])
        for name, frame, is_response, count in (
            ("capabilities", capabilities, 0, 1), ("attributes response", attributes, 1, 1), ("track response", track, 1, 1),
            ("attributes request", attributes, 0, 0), ("track request", track, 0, 0),
        ):
            with self.subTest(name):
                handed_over.clear()
                replies = self.m.frame(frame, is_response=is_response)
                self.assertEqual((handed_over, len(replies)), ([(SESSION, 0xBFC41000, is_response)] * count, 1 - count))

    def test_reply_stays_consistent_if_the_title_changes_while_it_is_built(self):
        self.m.track(b"Short", b"Album", b"Genre", b"Artist", 9)
        title = self.m.word(mp.BSS_END) + 354 + 236 + 2  # the second tags entry
        self.assertEqual(self.m.read(title, 6), b"Short\0")
        titles = itertools.cycle((b"A much longer title\0", b"Short\0"))

        def change(uc, address, size, data):
            if (address | 0xA0000000) & 0xFFFFFFFF in (0xBF0702D8, 0xBF070310):  # append 16 or 32 bits to the reply
                self.m.write(title, next(titles))

        self.m.uc.hook_add(UC_HOOK_CODE, change)
        self.assertEqual(self.m.attributes()[2], b"Artist")

    def test_truncated_requests(self):
        params = bytes(8) + b"\x09" + bytes(36)
        for size in range(45):
            self.assertEqual(self.m.avrcp(0x20, params[:size]), [(5, 10, 0x20, b"\1")], size)
        self.assertEqual(self.m.avrcp(0x20, params)[0][:3], (5, 12, 0x20))

    def test_small_reply_buffer(self):
        # 16 bytes of headroom, a 13-byte header, the count, then 8 bytes and the text per attribute.
        for size, want in ((16 + 13 + 1 + 80 - 1, {}), (16 + 13 + 1 + 80, {1: b"T" * 72}), (16 + 13 + 1 + 80 + 59, {1: b"T" * 72}),
                           (16 + 13 + 1 + 80 + 60, {1: b"T" * 72, 2: b"R" * 52})):
            with self.subTest(size):
                m = Module(self.zephyr, reply_buffer=size)
                m.track(b"T" * 72, b"A" * 52, b"G" * 20, b"R" * 52, 9)
                self.assertEqual(m.attributes(), want)

    def test_replies_around_256_bytes(self):
        for size in (42, 43, 72):  # 251, 256 and 401 bytes
            self.m.track(b"T" * size)
            self.m.attributes(1, 1, 1, 1, 1)
            self.assertEqual(self.m.sent[0][11:14], struct.pack(">HB", 5 * (8 + size) + 1, 5))

    def test_startup_clears_the_patch_pointer_and_nothing_beyond(self):
        self.m.write(0xBFC253C0, b"\xa5" * (mp.BSS_END + 20 - 0xBFC253C0))
        self.m.call(0xBF073DFC)
        self.assertEqual(self.m.read(mp.BSS_END - 4, 24), bytes(8) + b"\xa5" * 16)


class TestMetadataDebug(TestMetadata):
    """The compiler arranges the shared code differently in this image."""
    image = "avrcp-debug"


class FakeLink:
    """A Bluetooth socket to a module: can lose the first replies, or change a byte in the second pass."""

    def __init__(self, flash, flips, lost):
        self.flash, self.flips, self.lost, self.asked = flash, flips, lost, 0

    def __call__(self, *_):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def connect(self, peer):
        self.peer = peer

    def settimeout(self, seconds):
        self.timeout = seconds

    def send(self, packet):
        self.asked += 1
        address = struct.unpack(">I", packet[17:21])[0]
        data = bytearray(self.flash[address:address + 256])
        data[0] ^= self.flips and self.asked > len(self.flash) // 256
        self.reply = bytes([packet[0] | 2]) + packet[1:3] + b"\x0c" + packet[4:11] + struct.pack(">HI", 260, address) + data

    def recv(self, size):
        if self.lost:
            self.lost -= 1
            raise TimeoutError
        assert len(self.reply) <= size
        return self.reply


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

    def test_replies_of_another_length_are_ignored(self):
        reply = self.exchange(module_dump.request(1, 0))[0]
        self.assertEqual(module_dump.chunk_from(reply, 1, 0), self.flash[:256])
        for other in (reply[:-1], reply + b"\0"):
            self.assertIsNone(module_dump.chunk_from(other, 1, 0))

    def test_client_stops_when_the_link_closes(self):
        replies = iter([b""])
        with self.assertRaisesRegex(SystemExit, "link closed"):
            module_dump.read_flash(lambda p: None, lambda: next(replies), size=0x100)

    def test_command_line(self):
        flash = self.flash[:0x1000]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "flash.bin"
            for name, flips, lost in (("differ", 1, 0), ("lost", 0, 2), ("silent", 0, module_dump.ATTEMPTS)):
                link = FakeLink(flash, flips, lost)
                with self.subTest(name), mock.patch.multiple(module_dump.socket, create=True, AF_BLUETOOTH=31, BTPROTO_L2CAP=0, socket=link), \
                        mock.patch.object(sys, "argv", ["module_dump.py", "00:00:00:00:00:01", str(out)]), \
                        mock.patch.object(module_dump.read_flash, "__defaults__", (len(flash), lambda done: None)), \
                        contextlib.redirect_stdout(io.StringIO()):
                    if name == "lost":
                        module_dump.main()
                        self.assertEqual((link.peer, link.timeout, out.read_bytes()), (("00:00:00:00:00:01", 0x17), 2, flash))
                        with self.assertRaisesRegex(SystemExit, "exists"):
                            module_dump.main()
                        out.unlink()
                    else:
                        with self.assertRaisesRegex(SystemExit, "passes differ" if name == "differ" else "no reply for address 0x0"):
                            module_dump.main()
                        self.assertFalse(out.exists())

    def test_low_memory_gives_no_reply(self):
        self.m.free_pages(1)
        self.assertEqual(self.exchange(module_dump.request(1, 0)), [])
        self.m.free_pages(2)
        self.assertEqual(len(self.exchange(module_dump.request(1, 0))), 1)

    def test_flash_bounds(self):
        last = module_dump.FLASH_SIZE - 256
        self.assertEqual(module_dump.chunk_from(self.exchange(module_dump.request(1, last))[0], 1, last), self.flash[last:])
        for address in (last + 1, module_dump.FLASH_SIZE, 0xFFFFFFFF):
            self.assertEqual(self.exchange(module_dump.request(1, address)), [])

    def test_other_requests_reach_the_original_handler(self):
        self.assertEqual(self.m.avrcp(0x10, b"\x03"), [(5, 12, 0x10, bytes([3, 2, 1, 13]))])


BROWSER, BROWSER_CONN = 0xBFC25570, 152  # browse.c: the pointer to its state, and the link in it
BUFFER_POOLS = {0xBFC25234: 10, 0xBFC25264: 4}  # {pool: buffers}: 680 bytes each, and 56 bytes for signalling


def frame_check(data):
    """The checksum of an Enhanced Retransmission Mode frame, header included."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ 0xA001 if crc & 1 else crc >> 1
    return struct.pack("<H", crc)


def avctp(pdu, params, label=3):
    return bytes([label << 4, 0x11, 0x0E, pdu]) + struct.pack(">H", len(params)) + params


def mode(kind, window=8, transmit=3, retransmit=0, monitor=0, size=300):
    """The channel mode option of a configuration request or response."""
    return bytes([4, 9, kind, window, transmit]) + struct.pack("<HHH", retransmit, monitor, size)


class Link(Module):
    """One Bluetooth link to a receiver, at the level of whole L2CAP packets, with the module's own network buffers."""

    SDP, BROWSING = 1, 0x1B
    CONN, SIGNALS, THEIRS = 0xBFC7A000, 0xBFC7A200, 0x50
    RECEIVED = 0xBFC41000
    lost_while_waiting = False

    def __init__(self, zephyr, encrypted=True, authenticated=True):
        super().__init__(zephyr, send=0xBF066CDC)
        self.call(0xBF073DFC)  # clear .bss
        self.call(0xBF073E18)  # copy .data
        self.free_pages(7)
        self.write(TIMEOUTS, p32(TIMEOUTS) * 2)
        for start in (0xBF06F838, 0xBF04C85C, 0xBF04CD3C, 0xBF06F590):  # buffers, AVRCP, its sessions, the SDP server
            self.call(start)
        self.write(self.CONN, bytes(256))
        self.write(self.CONN + 2, [1])  # not Low Energy
        self.write(self.CONN + 12, [3])  # connected
        self.write(self.CONN + 8, [1 + authenticated])
        self.write(self.CONN + 10, [encrypted])
        self.write(self.CONN + 97, [1])  # the receiver supports Secure Simple Pairing
        self.write(self.SIGNALS, p32(self.CONN) + p32(self.SIGNALS + 0x80) + bytes(56) + struct.pack("<4H", 1, 672, 1, 672) + bytes(88))
        self.write(self.SIGNALS + 0x90, p32(0xBF044CB1))
        self.write(self.CONN + 68, p32(self.SIGNALS + 8) * 2)
        self.sent, self.ours, self.asked, self.answered = [], 0, 0, 0

    def _code(self, uc, address, size, user):
        address = (address | 0xA0000000) & 0xFFFFFFFF
        if address == 0xBF068394:
            if self.lost_while_waiting:  # waiting for a buffer lets other threads run
                self.write(self.word(BROWSER) + BROWSER_CONN, p32(0))
        elif address == 0xBF06FFDC and self._args()[0] == self.RECEIVED:
            self._return()
        elif address == self.send:  # the controller sends the packet, then releases its buffer
            buf = self._args()[1]
            data, length, room = struct.unpack("<IHH", self.read(buf + 8, 8))
            assert data + length <= self.word(buf + 16) + room, "wrote past a network buffer"
            self.sent.append(self.read(data, length))
            uc.reg_write(UC_MIPS_REG_A0, buf)
            uc.reg_write(UC_MIPS_REG_PC, 0xBF06FFDC | 1)
        else:
            super()._code(uc, address, size, user)

    def free_buffers(self):
        return {pool: struct.unpack("<H", self.read(pool + 32, 2))[0] for pool in BUFFER_POOLS}

    def take(self):
        """Every packet sent since the last call, as (channel, data)."""
        packets, self.sent = [(struct.unpack_from("<HH", s), s[4:]) for s in self.sent], []
        assert all(size == len(data) for (size, _), data in packets)
        return [(channel, data) for (_, channel), data in packets]

    def packet(self, channel, data):
        data = struct.pack("<HH", len(data), channel) + data
        self.write(0xBFC41100, data)
        self.write(self.RECEIVED, bytes(8) + p32(0xBFC41100) + struct.pack("<HH", len(data), 1024) + p32(0xBFC41100))
        self.call(0xBF045984, self.CONN, self.RECEIVED)
        return self.take()

    def signal(self, code, ident, data):
        """One signalling command; returns the module's as (code, identifier, data)."""
        return self.signals(self.packet(1, struct.pack("<BBH", code, ident, len(data)) + data))

    def signals(self, packets):
        assert all(channel == 1 and struct.unpack_from("<H", d, 2)[0] == len(d) - 4 for channel, d in packets), packets
        return [(d[0], d[1], d[4:]) for _, d in packets]

    def connect_to(self, psm):
        """Returns (result, what the module sends next)."""
        (code, ident, data), *more = self.signal(2, 9, struct.pack("<HH", psm, self.THEIRS))
        assert (code, ident) == (3, 9)
        self.ours, _, result, _ = struct.unpack("<4H", data)
        return result, more

    def ask_mode(self, option, ident=20):
        return self.signal(4, ident, struct.pack("<HH", self.ours, 0) + option)

    def agree(self, request):
        code, ident, data = request
        assert code == 4
        return self.signal(5, ident, struct.pack("<3H", self.ours, 0, 0) + data[4:])

    def open(self, **limits):
        result, (request,) = self.connect_to(self.BROWSING)
        assert result == 0
        (reply,), nothing = self.ask_mode(mode(3, **limits)), self.agree(request)
        assert reply[0] == 5 and nothing == []
        self.asked = self.answered = 0
        return self

    def state(self):
        """3 is connected."""
        node = self.word(self.CONN + 68)
        while node:
            if struct.unpack("<H", self.read(node + 56, 2))[0] == self.ours:
                return self.read(node + 48, 1)[0]
            node = self.word(node)
        return None

    def frame_in(self, control, body=b""):
        data = struct.pack("<H", control) + body
        return self.frames(self.packet(self.ours, data + frame_check(struct.pack("<HH", len(data) + 2, self.ours) + data)))

    def frames(self, packets):
        """("data", number, acknowledged, body), ("ready", poll, final, acknowledged), ("reject", ...) or ("signal", code)."""
        out = []
        for channel, data in packets:
            if channel == 1:
                out.append(("signal", data[0]))
                continue
            assert channel == self.THEIRS and frame_check(struct.pack("<HH", len(data), channel) + data[:-2]) == data[-2:]
            control = struct.unpack_from("<H", data)[0]
            if control & 1:
                out.append((("ready", "reject")[control >> 2 & 3], control >> 4 & 1, control >> 7 & 1, control >> 8 & 63))
            else:
                out.append(("data", control >> 1 & 63, control >> 8 & 63, data[2:-2]))
        return out

    def ask(self, body):
        """The next command, which also acknowledges every answer so far."""
        control = self.asked << 1 | self.answered << 8
        self.asked = self.asked + 1 & 63
        return self.frame_in(control, body)

    def answer(self, pdu, params, label=3):
        """The parameters of the answer to a command."""
        ((kind, number, acknowledged, body),) = self.ask(avctp(pdu, params, label))
        assert (kind, number, acknowledged) == ("data", self.answered, self.asked)
        assert body[:3] == bytes([label << 4 | 2, 0x11, 0x0E]) and struct.unpack_from(">H", body, 4)[0] == len(body) - 6
        self.answered = self.answered + 1 & 63
        return body[3], body[6:]

    def acknowledge(self, flags=0):
        return self.frame_in(1 | flags | self.answered << 8)

    def later(self, milliseconds):
        """Let time pass, with several timers running."""
        ticks, packets = milliseconds // 2, []
        while (node := self.word(TIMEOUTS)) != TIMEOUTS:
            left = self.word(node + 16)
            if left > ticks:
                self.write(node + 16, p32(left - ticks))
                break
            ticks -= left
            following = self.word(node)
            self.write(TIMEOUTS, p32(following))
            self.write(following + 4, p32(TIMEOUTS))
            self.write(node + 16, p32(0xFFFFFFFF))
            self.call(self.word(node + 20), node)
            while work := self.word(WORK_QUEUE):
                self.write(WORK_QUEUE, p32(self.word(work)) + (b"" if self.word(work) else p32(0)))
                self.write(work + 8, p32(self.word(work + 8) & ~1))
                self.call(self.word(work + 4), work)
        packets += self.take()
        return self.frames(packets)

    def drop(self):
        """The radio link is lost: the module's own clean-up of every channel."""
        self.call(0xBF068360, self.CONN)
        self.take()

    def stack(self):
        """Bytes of stack that the last call used."""
        used = self.read(0xBFC7C000, 0x1000)
        return len(used) - next(i for i, byte in enumerate(used) if byte != 0xEE)


@unittest.skipUnless(READY, "needs firmware/ inputs, the MIPS toolchain and unicorn")
class TestPlayerList(unittest.TestCase):
    image = "avrcp"
    LIST = b"\0" + struct.pack(">II", 0, 9) + b"\0"  # the scope, first and last item, no attributes

    @classmethod
    def setUpClass(cls):
        cls.stock = mp.build(*stock_and_matrix(), "stock", 0x70701)[1]
        cls.images = {image: mp.build(*stock_and_matrix(), image, 0x70701)[1:] for image in ("avrcp", "avrcp-debug")}

    def link(self, image=None, **args):
        zephyr, symbols = self.images[image or self.image]
        link = Link(zephyr, **args)
        link.symbols = symbols
        self.addCleanup(lambda: [self.assertEqual(link.read(g, 16), b"\xee" * 16, "wrote past an allocation") for g in link.guards])
        self.addCleanup(lambda: self.assertEqual(link.free_buffers(), BUFFER_POOLS, "network buffers were not returned"))
        return link

    def test_the_mode_is_announced(self):
        self.assertEqual(Link(self.stock).signal(10, 5, b"\2\0"), [(11, 5, b"\2\0\0\0" + p32(0))])
        self.assertEqual(self.link().signal(10, 5, b"\2\0"), [(11, 5, b"\2\0\0\0" + p32(8))])

    def test_open_in_either_order(self):
        for ours_first in (True, False):
            with self.subTest(ours_first=ours_first):
                link = self.link()
                result, (request,) = link.connect_to(link.BROWSING)
                self.assertEqual((result, request[2]), (0, struct.pack("<HH", link.THEIRS, 0) + b"\1\2\x4f\1" + mode(3, 1, 5, size=335)))
                steps = [lambda: link.agree(request), lambda: link.ask_mode(b"\1\2\x90\1" + mode(3))]
                first, second = steps if ours_first else reversed(steps)
                replies = first()
                self.assertEqual(link.state(), 2)
                replies += second()
                self.assertEqual(link.state(), 3)
                self.assertEqual(replies, [(5, 20, struct.pack("<3H", link.THEIRS, 0, 0) + mode(3, retransmit=2000, monitor=12000))])
                self.assertEqual(link.later(60000), [])

    def test_a_link_without_encryption_is_refused(self):
        self.assertEqual(self.link(encrypted=False).connect_to(Link.BROWSING), (3, []))

    def test_open_waits_for_a_stronger_key(self):
        link = self.link(authenticated=False)
        link.stubs[0xBF066A7C] = 0  # the request for it is under way
        self.assertEqual(link.connect_to(link.BROWSING), (1, []))
        link.write(link.CONN + 8, [2])
        link.call(0xBF06845C, link.CONN, 0)
        accepted, request = link.signals(link.take())
        self.assertEqual((accepted[0], accepted[2][4:6], request[0]), (3, b"\0\0", 4))
        link.ask_mode(mode(3))
        link.agree(request)
        self.assertEqual(link.state(), 3)
        link.call(0xBF06845C, link.CONN, 0)  # a new key later on
        self.assertEqual((link.take(), link.answer(0x75, b"\0")[0]), ([], 0x75))

    def test_other_modes_are_refused(self):
        for option in (b"", b"\1\2\xf0\3", mode(0), mode(4), mode(3, size=63), mode(3)[:-1], b"\4", b"\4\xff\3"):
            with self.subTest(option.hex()):
                link = self.link()
                link.connect_to(link.BROWSING)
                self.assertEqual(link.ask_mode(option), [(5, 20, struct.pack("<3H", link.THEIRS, 0, 1) + mode(3, 1, 5, size=335))])
                self.assertEqual(link.state(), 2)
                self.assertEqual(link.ask_mode(mode(3), 21)[0][2][4:6], b"\0\0")  # the receiver may try again

    def test_other_channels_stay_as_in_stock(self):
        for option in (b"", b"\1\2\0\4", b"\1\2\0\4" + mode(0), mode(0), b"\1\2\x10\0", b"\1", b"\2\2\xff\xff", b"\1\1\0", b"\x85\1\0"):
            with self.subTest(option.hex()):
                results = []
                for link in (Link(self.stock), self.link()):
                    result, more = link.connect_to(link.SDP)
                    self.assertEqual(result, 0)
                    results.append((more, link.ask_mode(option), link.agree(more[0]), link.state()))
                self.assertEqual(*results)

    def test_other_channels_refuse_the_mode(self):
        """Stock would say yes and then read the frames as plain data."""
        for kind in (1, 2, 3, 4):
            link = self.link()
            link.connect_to(link.SDP)
            self.assertEqual(link.ask_mode(mode(kind)), [(5, 20, struct.pack("<3H", link.THEIRS, 0, 1) + mode(0, 0, 0, size=0))])
            self.assertEqual(link.ask_mode(b"", 21), [(5, 21, struct.pack("<3H", link.THEIRS, 0, 0))])

    def test_malformed_configuration(self):
        for data in (b"", b"\1", b"\1\2\3", struct.pack("<HH", 0x77, 0), struct.pack("<HH", 0x77, 0) + mode(3)):
            link, stock = self.link(), Link(self.stock)
            self.assertEqual(link.signal(4, 20, data), stock.signal(4, 20, data), data.hex())

    def test_the_player(self):
        link = self.link().open()
        pdu, params = link.answer(0x71, self.LIST)
        status, _, items, kind, size, player, major, sub, play, features, charset, length = struct.unpack_from(">BHHBHHBIB16sHH", params)
        self.assertEqual((pdu, status, items, kind, size, player, major, sub, play), (0x71, 4, 1, 1, len(params) - 8, 1, 1, 0, 0))
        self.assertEqual([bit for bit in range(128) if features[bit // 8] >> bit % 8 & 1], [40, 41, 42, 47, 48, 58])  # play, stop, pause, next, previous, more than buttons
        self.assertEqual((charset, length, params[36:]), (0x6A, 11, b"AGPTEK M3PL"))
        self.assertEqual(link.answer(0x75, b"\0"), (0x75, b"\4\0\0\0\0\0\1"))

    def test_the_play_state(self):
        link = self.link()
        link.write(0xBFC2A06C, p32(link.CONN))  # the receiver's AVRCP session
        link.open()
        states = []
        for state in (None, 7, 9, 7):
            if state:
                link.play_state(state, 0xBFC2A06C) if state != 7 else (link.track(b"One"), link.play_state(state, 0xBFC2A06C))
                link.take()
            states.append(link.answer(0x71, self.LIST)[1][15])
        self.assertEqual(states, [0, 1, 2, 1])

    def test_refused_commands(self):
        not_browsable = 0x12
        cases = [(0x71, b"\1" + self.LIST[1:], not_browsable), (0x71, b"\3" + self.LIST[1:], not_browsable), (0x71, b"\4" + self.LIST[1:], 10),
                 (0x71, b"\0" + struct.pack(">II", 1, 9) + b"\0", 11), (0x71, b"\0" + struct.pack(">II", 5, 2) + b"\0", 11),
                 (0x71, b"\0" + struct.pack(">II", 0x80000000, 0) + b"\0", 11), (0x71, b"\0" * 9, 1), (0x71, b"", 1), (0x75, b"", 1),
                 (0x75, b"\1", not_browsable), (0x75, b"\xff", 10), *((pdu, bytes(12), not_browsable) for pdu in (0x72, 0x73, 0x80)),
                 (0x70, b"\0\1", not_browsable), (0x70, b"\0\2", 0x11), (0x70, b"\1\1", 0x11), (0x70, b"\0", 1)]
        for pdu, params, status in cases:
            with self.subTest(pdu=hex(pdu), params=params.hex()):
                self.assertEqual(self.link().open().answer(pdu, params), (pdu, bytes([status])))
        for pdu in (0, 0x20, 0x6F, 0x74, *range(0x76, 0x80), 0x81, 0xA0, 0xFF):
            self.assertEqual(self.link().open().answer(pdu, b"\0"), (0xA0, b"\0"), hex(pdu))

    def test_malformed_commands(self):
        for body, answer in ((avctp(0x71, self.LIST)[:-1], b"\x32\x11\x0e\x71\0\1\1"), (b"\x30\x11\x0e\x71", b"\x32\x11\x0e\x71\0\1\1"),
                             (b"\x30\x11\x0e", b"\x32\x11\x0e\xa0\0\1\0"), (b"\x30\x12\x34\x71", b"\x33\x12\x34")):
            self.assertEqual(self.link().open().ask(body), [("data", 0, 1, answer)], body.hex())
        for body in (b"", b"\x30", b"\x30\x11", b"\x32" + avctp(0x71, self.LIST)[1:]):
            self.assertEqual(self.link().open().ask(body), [("ready", 0, 0, 1)], body.hex())

    def test_numbers_wrap(self):
        link = self.link().open()
        for i in range(140):
            self.assertEqual(link.answer(0x75, b"\0", i % 16)[0], 0x75)
        self.assertEqual((link.acknowledge(), link.later(60000), link.state()), ([], [], 3))

    def test_a_lost_answer_is_sent_again(self):
        link = self.link().open()
        answer = link.ask(avctp(0x75, b"\0"))
        self.assertEqual(link.acknowledge(0x80), [])  # nobody asked yet
        self.assertEqual((link.later(1990), link.later(20)), ([], [("ready", 1, 0, 1)]))
        self.assertEqual(link.acknowledge(0x80), answer)
        self.assertEqual((link.acknowledge(4), link.acknowledge(12)), (answer, answer))  # rejected, selectively rejected
        link.answered = 1
        self.assertEqual((link.acknowledge(), link.later(60000), link.state()), ([], [], 3))

    def test_a_silent_receiver_is_disconnected(self):
        for transmit, polls in ((1, 1), (3, 3)):
            link = self.link().open(transmit=transmit)
            link.ask(avctp(0x75, b"\0"))
            self.assertEqual(link.later(60000), [("ready", 1, 0, 1)] * polls + [("signal", 6)])

    def test_a_timer_that_ends_too_late_does_nothing(self):
        """It can already be queued when the acknowledgement arrives or the channel closes."""
        link = self.link().open()
        link.ask(avctp(0x75, b"\0"))
        link.answered = 1
        disconnect = struct.pack("<HH", link.ours, link.THEIRS)
        for step in (link.acknowledge, lambda: link.signal(6, 7, disconnect)):
            step()
            link.call(link.symbols["expired"] | 1, 0)
            self.assertEqual((link.take(), link.later(60000)), ([], []))
        self.assertIsNone(link.state())

    def test_no_limit_of_transmissions(self):
        link = self.link().open(transmit=0)
        link.ask(avctp(0x75, b"\0"))
        self.assertEqual((link.later(60000), link.state()), ([("ready", 1, 0, 1)] * 5, 3))

    def test_each_answer_has_its_own_polls(self):
        link = self.link().open(transmit=1)
        for _ in range(3):
            link.answer(0x75, b"\0")
            self.assertEqual(link.later(2010), [("ready", 1, 0, link.asked)])
            self.assertEqual((link.acknowledge(0x80), link.state()), ([], 3))

    def test_a_reply_to_a_poll_on_a_command(self):
        """The receiver says what it lacks in the header of its next command."""
        link = self.link().open()
        ((_, _, _, first),) = link.ask(avctp(0x75, b"\0", 1))
        self.assertEqual(link.later(2010), [("ready", 1, 0, 1)])
        self.assertEqual(link.frame_in(1 << 1 | 0x80, avctp(0x75, b"\0", 2)), [("data", 0, 2, first)])
        link.answered = 1
        ((_, number, _, second),) = link.acknowledge()
        self.assertEqual((number, second[0]), (1, 0x22))

    def test_a_busy_receiver_gets_no_data(self):
        busy = 8
        link = self.link().open(transmit=1)
        link.ask(avctp(0x75, b"\0", 1))
        link.ask(avctp(0x75, b"\0", 2))
        link.answered = 1
        self.assertEqual(link.acknowledge(busy), [])
        self.assertEqual(link.acknowledge(busy | 0x10), [("ready", 0, 1, 2)])
        ((kind, number, _, _),) = link.acknowledge()
        self.assertEqual((kind, number), ("data", 1))
        for wait in (2010, 12010, 12010):  # it dropped the answer, but still replies to each poll
            self.assertEqual(link.later(wait), [("ready", 1, 0, 2)])
            self.assertEqual(link.acknowledge(busy | 0x80), [])
        self.assertEqual(link.later(12010), [("ready", 1, 0, 2)])
        self.assertEqual(link.acknowledge(0x80)[0][:2], ("data", 1))

    def test_repeated_and_missing_commands(self):
        link = self.link().open()
        link.answer(0x75, b"\0")
        link.acknowledge()
        body = avctp(0x75, b"\0")
        self.assertEqual(link.frame_in(0 | 1 << 8, body), [("ready", 0, 0, 1)])
        self.assertEqual(link.frame_in(5 << 1 | 1 << 8, body), [("reject", 0, 0, 1)])
        self.assertEqual(link.acknowledge(0x10), [("ready", 0, 1, 1)])

    def test_a_second_command_waits_for_the_first_answer(self):
        link = self.link().open()
        first = link.ask(avctp(0x75, b"\0", 1))
        self.assertEqual(link.ask(avctp(0x75, b"\0", 2)), [("ready", 0, 0, 2)])
        self.assertEqual(link.ask(avctp(0x75, b"\0", 4)), [("ready", 0, 0, 3)])  # one can wait, not two
        link.answered = 1
        ((_, number, _, body),) = link.acknowledge()
        self.assertEqual((number, body[0], first[0][3][0]), (1, 0x22, 0x12))

    def test_protocol_errors_disconnect(self):
        for control, body in ((7 << 8 | 1, b""), (7 << 8, avctp(0x75, b"\0")), (1 << 14, avctp(0x75, b"\0"))):
            link = self.link().open()
            self.assertEqual(link.frame_in(control, body), [("signal", 6)])
            link.ask_mode(mode(3))  # too late
            self.assertEqual(link.state(), 4)

    def test_damaged_frames_are_ignored(self):
        link = self.link().open()
        data = struct.pack("<H", 0) + avctp(0x75, b"\0")
        for packet in (*(bytes(n) for n in range(5)), data + b"\0\0"):
            self.assertEqual(link.packet(link.ours, packet), [], packet.hex())
        self.assertEqual(link.answer(0x75, b"\0")[0], 0x75)

    def test_open_again(self):
        link = self.link()
        for lost in (False, True, False):
            link.open().answer(0x75, b"\0")  # the answer is never acknowledged
            if lost:
                link.drop()
                link.write(link.CONN + 68, p32(link.SIGNALS + 8) * 2)
                link.write(link.SIGNALS, p32(link.CONN))
                link.write(link.SIGNALS + 8, p32(0))
                link.write(link.SIGNALS + 64, struct.pack("<4H", 1, 672, 1, 672))
            else:
                ids = struct.pack("<HH", link.ours, link.THEIRS)
                self.assertEqual(link.signal(6, 30, ids), [(7, 30, ids)])
            self.assertEqual((link.state(), link.later(60000)), (None, []))
        self.assertEqual(link.live, 1 + 2 * (self.image == "avrcp-debug"))  # and the log with what it belongs to

    def test_a_second_receiver_is_refused(self):
        link = self.link().open()
        link.THEIRS = 0x60
        self.assertNotEqual(link.connect_to(link.BROWSING)[0], 0)

    def test_memory(self):
        link = self.link()
        self.assertEqual(link.live, 0)  # nothing until a receiver opens the channel, which leaves room for an upgrade
        link.free_pages(1)
        self.assertEqual((link.connect_to(link.BROWSING)[0], link.live), (4, 0))
        link.free_pages(7)
        self.assertEqual(link.open().answer(0x75, b"\0")[0], 0x75)

    def test_link_lost_while_waiting_for_a_buffer(self):
        link = self.link().open()
        link.lost_while_waiting = True
        self.assertEqual(link.ask(avctp(0x75, b"\0")), [])
        self.assertEqual(link.free_buffers(), BUFFER_POOLS)

    def test_stack(self):
        """The receive thread has 1,536 bytes."""
        stock = Link(self.stock)
        for image in self.images:
            with self.subTest(image):
                link = self.link(image)
                used = [(link.connect_to(link.BROWSING), link.stack())[1], (link.ask_mode(mode(3)), link.stack())[1]]
                link = self.link(image).open()
                used += [(link.answer(0x71, self.LIST), link.stack())[1]]
                self.assertLess(max(used), 400)
                self.assertLess(used[0] - (stock.connect_to(stock.SDP), stock.stack())[1], 80)

    def test_the_log(self):
        def entries(link):
            link.send, replies = 0xBF069250, []
            _, log = module_trace.read_log(lambda p: replies.extend(link.frame(p[3:], label=p[0] >> 4)), lambda: replies.pop(0))
            return [(module_trace.KINDS[kind], module_trace.describe(kind, data)) for _, kind, _, data in log.values()]

        refused = self.link("avrcp-debug")
        refused.connect_to(refused.BROWSING)
        refused.ask_mode(mode(4))
        self.assertEqual(entries(refused), [("browsing", "receiver wants the channel"), ("browsing", "channel mode 4 refused")])
        other = self.link("avrcp-debug")
        other.connect_to(other.SDP)
        other.ask_mode(mode(3))
        self.assertEqual(entries(other), [("browsing", "channel mode 3 refused on another channel")])
        link = self.link("avrcp-debug").open()
        link.answer(0x71, self.LIST)
        link.answer(0x20, b"\0")
        link.signal(6, 30, struct.pack("<HH", link.ours, link.THEIRS))
        self.assertEqual(entries(link), [("browsing", text) for text in (
            "receiver wants the channel", "channel mode 3 agreed", "opened", "receiver asks GetFolderItems", "module sends GetFolderItems, status 4",
            "receiver asks PDU 0x20", "module sends GeneralReject, status 0", "closed")])


class TestPlayerListDebug(TestPlayerList):
    image = "avrcp-debug"


@unittest.skipUnless(READY, "needs firmware/ inputs, the MIPS toolchain and unicorn")
class TestPairing(unittest.TestCase):
    """The player asks the user to compare a code, but only while it connects to a receiver itself."""

    NO, YES, CAN_ASK = range(3)
    AS_STOCK, COMPARES = (0x42B, ADDRESS + bytes([3, 0, 4])), (0x42B, ADDRESS + bytes([1, 0, 5]))
    ACCEPT, REJECT = 0x42C, 0x42D

    image = "avrcp"

    @classmethod
    def setUpClass(cls):
        _, cls.zephyr, _ = mp.build(*stock_and_matrix(), cls.image, 0x70701)

    def setUp(self):
        self.m = Module(self.zephyr)
        self.m.wait(100000)

    def player(self, value):
        """The player's message; returns the opcode of the command that the module sends to its controller, or None."""
        answer = 0xBFC70300
        self.m.write(answer, bytes(8) + p32(answer + 32) + struct.pack("<HH", 0, 64) + p32(answer + 32) + bytes(64))
        self.m.stub_calls = []
        with mock.patch.object(self.m, "stubs", {0xBF066628: 0xBFC70200, 0xBF061D78: answer, 0xBF061F44: 0, 0xBF067214: 0}):
            self.m.host(bytes([0x10, value]))
            self.m.work()
        sent = [a0 for address, a0 in self.m.stub_calls if address == 0xBF061F44]
        if sent:
            self.assertEqual(self.m.read(answer + 32, 6), ADDRESS)
        return sent[0] if sent else None

    def confirm(self, code=CODE, receiver_can=1):
        """A request to compare a code; returns (opcode of the answer, packets to the player)."""
        answer = self.m.pairing_event(0x33, ADDRESS + code, receiver_can)
        return answer and answer[0], self.m.uart

    def test_as_in_stock_until_the_player_can_ask(self):
        for m in (self.m, Module(stock_and_matrix_image())):
            self.assertEqual(m.pairing_event(0x31, ADDRESS), self.AS_STOCK)
            self.assertEqual((m.pairing_event(0x33, ADDRESS + CODE)[0], m.uart), (self.ACCEPT, []))

    def test_the_user_decides(self):
        for value, answer in ((self.YES, self.ACCEPT), (self.NO, self.REJECT)):
            self.assertIsNone(self.player(self.CAN_ASK))
            self.assertEqual(self.m.pairing_event(0x31, ADDRESS), self.COMPARES)
            body = b"\x00\x07\x27\0\0" + struct.pack("<I", 1 << 31 | 123456)
            self.assertEqual(self.confirm(), (None, [b"\xaa" + body + bytes([-sum(body) & 255])]))
            self.assertEqual(self.player(value), answer)
            self.assertIsNone(self.player(value), "a repeated answer")

    def test_code_zero_is_a_code(self):
        self.player(self.CAN_ASK)
        self.assertEqual(self.confirm(bytes(4))[1][0][4:10], bytes.fromhex("0000 00000080"))

    def test_a_receiver_that_cannot_compare_needs_no_answer(self):
        self.player(self.CAN_ASK)
        for receiver_can in (0, 3):  # display only, nothing
            self.assertEqual(self.confirm(receiver_can=receiver_can), (self.ACCEPT, []))

    def test_a_keyboard_gets_a_code_to_type(self):
        self.player(self.CAN_ASK)
        self.assertIsNone(self.m.pairing_event(0x3B, ADDRESS + CODE, 2))
        self.assertEqual(len(self.m.uart), 1)
        self.assertIsNone(self.player(self.YES))

    def test_the_player_can_ask_for_15_seconds(self):
        self.player(self.CAN_ASK)
        self.m.wait(14000)
        self.assertEqual(self.m.pairing_event(0x31, ADDRESS), self.COMPARES)
        self.m.wait(1100)
        self.assertEqual(self.m.pairing_event(0x31, ADDRESS), self.AS_STOCK)

    def test_a_cancelled_question(self):
        """The Bluetooth host calls the fourth callback, whose stock version only prints a message."""
        self.player(self.CAN_ASK)
        self.confirm()
        self.m.uart = []
        self.m.call(self.m.word(self.m.word(0xBFC28F08) + 12), 0xBFC70200)
        self.assertEqual(self.m.uart, [])

    def test_an_answer_without_a_question_does_nothing(self):
        self.assertIsNone(self.player(self.YES))

    def test_wait_for_the_other_side(self):
        """0xbf0799e4 sets the end of the wait, in units of 312.5 microseconds, for an LMP message."""
        ends = []
        for zephyr in (stock_and_matrix_image(), self.zephyr):
            for opcode in (65, 17):  # DHkey_Check, and any other
                m, state = Module(zephyr), 0xBFC41000
                m.write(0xBF079A38, p32(0xBFC42000))  # the clock's registers
                m.write(0xBFC42000 + 28, p32(1000))
                m.write(0xBFC20280 + 12, p32(0xBFC43000))  # the log functions and their level, 0
                m.write(0xBFC43000, bytes(16))
                m.call(0xBF0799E4, state, opcode)
                ends.append((m.word(state + 104) - 1000) / 3200)
        self.assertEqual(ends, [5, 0.64, 21.04, 0.64])


class TestPairingDebug(TestPairing):
    image = "avrcp-debug"


@unittest.skipUnless(READY, "needs firmware/ inputs, the MIPS toolchain and unicorn")
class TestVolumeSteps(unittest.TestCase):
    def level(self, module, volume, steps=31):
        """The step that the module gives a volume; it sends no volume that is on the step of the last one."""
        with mock.patch.object(module, "stubs", {0xBF02EB54: steps}):
            module.call(0xBF05A80C, volume)
        return module.uc.reg_read(UC_MIPS_REG_V0)

    def test_the_nearest_step(self):
        """The player rounds in the same way, see TestVolumeSteps in test_player_tags.py."""
        m = Module(mp.build(*stock_and_matrix(), "avrcp", 0x70701)[1])
        for steps in (16, 31):
            want = [0] + [max(1, ((v + 1) * steps + 64) >> 7) for v in range(1, 127)] + [steps] * 2
            self.assertEqual([self.level(m, v, steps) for v in range(129)], want)

    def test_no_press_is_lost_when_a_receiver_rounds(self):
        """Values from a car: it answers 74 with 73. The player's steps below and above are 70 and 78."""
        stock, avrcp = Module(stock_and_matrix_image()), Module(mp.build(*stock_and_matrix(), "avrcp", 0x70701)[1])
        self.assertEqual([self.level(stock, v) for v in (73, 70)], [17, 17])
        self.assertEqual([self.level(avrcp, v) for v in (70, 73, 74, 78)], [17, 18, 18, 19])


@unittest.skipUnless(READY, "needs firmware/ inputs, the MIPS toolchain and unicorn")
class TestTrace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.zephyr, cls.symbols = mp.build(*stock_and_matrix(), "avrcp-debug", 0x70701)

    def setUp(self):
        self.m = Module(self.zephyr, send=0xBF069250)
        self.m.symbols = self.symbols

    def tearDown(self):
        for guard in self.m.guards:
            self.assertEqual(self.m.read(guard, 16), b"\xee" * 16, "wrote past an allocation")

    def exchange(self, packet):
        return self.m.frame(packet[3:], label=packet[0] >> 4)

    def log(self):
        replies = []
        now, log = module_trace.read_log(lambda p: replies.extend(self.exchange(p)), lambda: replies.pop(0))
        self.assertLessEqual(len(log), module_trace.ENTRIES)
        return now, log

    def events(self):
        return [(module_trace.KINDS[kind], count, module_trace.describe(kind, data)) for _, kind, count, data in self.log()[1].values()]

    def test_metadata_works_as_in_avrcp(self):
        self.m.track(b"So What", b"Kind of Blue", b"Jazz", b"Miles Davis", 545)
        self.assertEqual(self.m.attributes(), {1: b"So What", 2: b"Miles Davis", 3: b"Kind of Blue", 6: b"Jazz", 7: b"545000"})
        self.m.seconds(30)
        self.assertEqual(self.m.play_status()[:2], (545000, 30000))

    def test_a_song_change(self):
        self.m.clock(1000)
        self.m.avrcp(0x31, b"\x02" + bytes(4), ctype=3)
        self.m.clock(5000)
        self.m.track(b"Secret title", seconds=5)
        self.assertEqual(len(self.m.run_work()), 1)
        self.m.attributes(1, 2, 3)
        self.assertEqual(self.events(), [
            ("receiver asks", 1, "RegisterNotification NOTIFY, track"), ("module sends", 1, "RegisterNotification INTERIM, track"),
            ("new song tags", 1, ""), ("module sends", 1, "RegisterNotification CHANGED, track"),
            ("receiver asks", 1, "GetElementAttributes STATUS, attributes 1 2 3"),
            ("module sends", 1, "GetElementAttributes STABLE, 3 attributes, 37 bytes")])
        now, log = self.log()
        self.assertEqual((now, [e[0] for e in log.values()]), (5000, [1000, 1000] + [5000] * 4))
        self.assertNotIn(b"Secret"[2:].hex(), module_trace.render(now, log))

    def test_polling_is_counted_but_not_across_a_song(self):
        for _ in range(300):
            self.m.attributes(1)
        self.m.track(b"One")
        self.m.attributes(1)
        self.assertEqual([(kind, count) for kind, count, _ in self.events()],
                         [("receiver asks", 255), ("module sends", 255), ("new song tags", 1), ("receiver asks", 1), ("module sends", 1)])

    def volume_calls(self):
        for name, args in (("trace_get_volume", (0,)), ("trace_set_volume", (0, 77)), ("trace_volume_event", (33,))):
            with mock.patch.object(self.m, "stubs", {0xBF05D8D0: 0x80, 0xBF05D920: 0, 0xBF00FA88: 0}):
                self.m.call(self.symbols[name], *args)
        return self.m.uc.reg_read(UC_MIPS_REG_V0)

    def test_volume(self):
        self.volume_calls()
        self.assertEqual(self.m.live, 0)  # no AVRCP message yet
        self.assertEqual(self.events(), [])
        self.m.avrcp(0x10, b"\x03")
        self.m.frame(bytes.fromhex("0a480000195850000001") + b"\1", is_response=1)
        for _ in range(2):
            self.volume_calls()
        self.assertEqual(self.events()[2:], [("receiver answers", 1, "SetAbsoluteVolume REJECTED, error 1")] + [
            ("player reads volume", 1, "128"), ("player sets volume", 1, "77, result 0"), ("volume to player", 1, "33")] * 2)

    def test_pairing_is_logged_without_an_avrcp_message(self):
        code = CODE
        self.m.pairing_event(0x31, ADDRESS)
        self.m.pairing_event(0x32, ADDRESS + bytes([1, 0, 5]))
        self.m.pairing_event(0x33, ADDRESS + code)
        self.m.pairing_log(0x36, b"\x05" + ADDRESS)
        self.m.pairing_log(0x18, ADDRESS + b"\xaa" * 16 + b"\x08")
        self.m.pairing_log(0x03, b"\x04" + bytes(2) + ADDRESS + bytes(2))
        self.m.pairing_log(0x05, b"\x00\x40\x00\x13")
        self.m.pairing_log(0x13, bytes(5))  # not about pairing
        self.assertEqual([(kind, text) for kind, _, text in self.events()], [("pairing", text) for text in (
            "asked what the player can do", "receiver can: display and yes/no, wants 5", "code to compare", "pairing ended, error 0x05",
            "new key, type 8", "connection, error 0x04", "disconnected, reason 0x13")])
        for value in (2, 1, 0):
            self.m.host(bytes([0x10, value]))
        self.assertEqual([text for *_, text in self.events()[-3:]], ["player can ask", "player says yes", "player says no"])
        text = module_trace.render(*self.log())
        for secret in (ADDRESS, code, b"\xaa" * 4):
            self.assertNotIn(secret.hex(), text)

    def test_play_state(self):
        self.m.avrcp(0x10, b"\x03")
        for state in (7, 7, 9):
            self.m.play_state(state)
        self.assertEqual(self.events()[2:], [("play state", 2, "7"), ("play state", 1, "9")])

    def test_ring_wrap(self):
        for _ in range(100):
            self.m.avrcp(0x10, b"\x03")
            self.m.track(b"One")
        _, log = self.log()
        self.assertEqual(sorted(log), list(range(300 - module_trace.ENTRIES, 300)))
        self.assertEqual([e[1] for e in log.values()], [0, 2, 6] * 32)

    def test_low_memory(self):
        self.m.free_pages(1)
        self.assertEqual(self.m.avrcp(0x10, b"\x03"), [(5, 12, 0x10, bytes([3, 11, *range(1, 12)]))])
        self.assertEqual((self.exchange(module_dump.request(1, 0, module_trace.MAGIC)), self.m.live), ([], 0))

    def test_malformed_requests(self):
        for size in range(24):
            self.m.frame(bytes.fromhex("0148000019582000000d")[:size] + b"\xff" * max(0, size - 10))
        self.log()

    def test_commands_of_other_companies_are_not_logged(self):
        self.m.avrcp(0x10, b"\x03")
        count = len(self.events())
        self.m.frame(b"\1\x48\0" + bytes.fromhex("0017f2") + b"\x20" + bytes(12))
        self.assertEqual(len(self.events()), count)

    def test_other_replies_are_ignored(self):
        self.m.avrcp(0x10, b"\x03")
        reply = self.exchange(module_dump.request(1, 0, module_trace.MAGIC))[0]
        self.assertEqual(len(module_trace.page_from(reply, 1, 0)[2]), 2)
        for other, label, first in ((reply[:-1], 1, 0), (reply + b"\0", 1, 0), (reply, 2, 0), (reply, 1, 1), (reply[:20], 1, 0)):
            self.assertIsNone(module_trace.page_from(other, label, first))

    def test_command_line(self):
        self.m.avrcp(0x10, b"\x03")
        link = FakeLink(b"", 0, 0)
        link.send = lambda packet: setattr(link, "reply", self.exchange(packet)[0])
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.multiple(module_trace.socket, create=True, AF_BLUETOOTH=31, BTPROTO_L2CAP=0, socket=link), \
                mock.patch.object(sys, "argv", ["module_trace.py", "00:00:00:00:00:01", str(Path(tmp) / "log.txt")]), \
                contextlib.redirect_stdout(io.StringIO()):
            module_trace.main()
            lines = (Path(tmp) / "log.txt").read_text().splitlines()
            with self.assertRaisesRegex(SystemExit, "exists"):
                module_trace.main()
        self.assertEqual((link.peer, len(lines)), (("00:00:00:00:00:01", 0x17), 3))
        self.assertTrue(lines[2].endswith("GetCapabilities STABLE"), lines)

    def test_silent_or_closed_link(self):
        def silent():
            raise TimeoutError
        for receive, message in ((silent, "no reply"), (lambda: b"", "link closed")):
            with self.assertRaisesRegex(SystemExit, message):
                module_trace.read_log(lambda p: None, receive)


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

    def test_slots_match_the_partition_table(self):
        files = mp.parse_aota(self.stock)
        param = mp.cipher_for(files, self.matrix).decrypt(files["param.bin"][2])
        table = {}
        for at in range(0x10, 0xD0, 24):
            file_id, slot, offset, size = struct.unpack_from("<9xBBxII", param, at)
            table[slot, {1: "mbrec.bin", 2: "param.bin", 4: "zephyr.bin", 5: "sdfs.bin"}[file_id]] = offset, size
        self.assertEqual({k: v[0] for k, v in table.items()}, {(n, name): at for n, slot in enumerate(module_check.SLOTS) for name, at in slot.items()})
        for n in (0, 1):
            self.assertEqual((table[n, "zephyr.bin"][1], table[n, "sdfs.bin"][1]), (module_check.SYSTEM_SIZE, module_check.SDFS_SIZE))

    def test_missing_or_damaged_images_fail(self):
        damaged = [("slot is empty", self.flash(None, self.dump_image)), ("0 slots hold", self.flash(self.stock, None)),
                   ("2 slots hold", self.flash(self.dump_image, self.dump_image))]
        # Five places in the original, one in the installed image.
        for reason, at in (("mbrec.bin header is missing", 0x0000), ("param.bin is damaged", 0x1020), ("param.bin is damaged", 0x1184),
                           ("zephyr.bin does not decrypt", 0x4000), ("sdfs.bin is damaged", 0xEC000 + 0x5000), ("0 slots hold", 0xFE000 + 0x5000)):
            dump = self.flash(self.stock, self.dump_image)
            dump[at] ^= 1
            damaged.append((reason, dump))
        for reason, dump in damaged:
            with self.subTest(reason), self.assertRaisesRegex(SystemExit, reason):
                module_check.check(dump, self.dump_image, self.matrix)

    def edited(self, name, edit):
        """The stock image with one partition changed in plaintext."""
        files = mp.parse_aota(self.stock)
        cipher = mp.cipher_for(files, self.matrix)
        plain = bytearray(cipher.decrypt(files[name][2]))
        edit(plain)
        if name == "param.bin":
            struct.pack_into("<I", plain, 0x17C, zlib.crc32(plain[:0x17C]))
            struct.pack_into("<I", plain, 0x1FC, zlib.crc32(plain[0x180:0x1FC]))
        return mp.build_aota(self.stock, {name: cipher.encrypt(bytes(plain))}, 0x70700)

    def test_unsuitable_originals_are_refused(self):
        def put(at, value):
            return lambda plain: plain.__setitem__(slice(at, at + len(value)), value)

        for reason, image in (
            ("not older", mp.build(self.stock, self.matrix, "stock", 0x70701)[0]),
            ("different boards", self.edited("param.bin", put(0x1CC, b"other"))),
            ("different partition tables", self.edited("param.bin", put(0x40, b"\xff"))),
            ("sdfs.bin header is missing", self.edited("sdfs.bin", put(0, b"xxxx"))),
            ("sdfs.bin header is damaged", self.edited("sdfs.bin", put(12, b"\xff\xff"))),
            ("sdfs.bin header is damaged", self.edited("sdfs.bin", put(16, p32(module_check.SDFS_SIZE + 32)))),
        ):
            with self.subTest(reason), self.assertRaisesRegex(SystemExit, reason):
                module_check.check(self.flash(image, self.dump_image), self.dump_image, self.matrix)
        for check in (lambda d: module_check.check(d, self.dump_image, self.matrix), lambda d: module_check.survey(d, self.matrix)):
            with self.assertRaisesRegex(SystemExit, "not 2 MiB"):
                check(self.flash(self.stock, self.dump_image)[:-1])

    def test_update_must_fit_the_running_firmware(self):
        def put(at, value):
            return lambda plain: plain.__setitem__(slice(at, at + len(value)), value)

        def fits(flash, update=self.dump_image):
            return module_check.check_fits(flash, update, self.matrix)[0]

        newer = mp.build(self.stock, self.matrix, "stock", 0x70702)[0]
        files = mp.parse_aota(self.stock)
        stock = mp.cipher_for(files, self.matrix)
        other = mp.Cipher(self.matrix, random.Random(3).randbytes(32))
        rekeyed = mp.build_aota(self.stock, {n: other.encrypt(stock.decrypt(files[n][2])) for n in module_check.SLOTS[0]}, 0x70700)

        self.assertEqual((fits(self.flash(self.stock)), fits(self.flash(None, self.stock))), (0, 1))
        self.assertEqual(fits(self.flash(self.edited("mbrec.bin", put(0x800, b"\xff")))), 0)
        self.assertEqual(fits(self.flash(self.stock, self.dump_image), newer), 1)
        for reason, flash in (
            ("no complete firmware", self.flash()),
            ("not above the running 0x70701", self.flash(self.dump_image)),
            ("not above the running 0x70702", self.flash(self.stock, newer)),
            ("different board name", self.flash(self.edited("param.bin", put(0x1CC, b"other")))),
            ("different partition table", self.flash(self.edited("param.bin", put(0x40, b"\xff")))),
            ("different cipher key", self.flash(rekeyed)),
            ("different boot signing key", self.flash(self.edited("mbrec.bin", put(0x3C, b"\0")))),
            ("different boot signing key", self.flash(self.edited("mbrec.bin", put(0x23F, b"\0")))),
        ):
            with self.subTest(reason), self.assertRaisesRegex(SystemExit, reason):
                fits(flash)

    def test_boot_signing_key(self):
        """An RSA-2048 public key: -1/n mod 2^32, n, then R^2 mod n for R = 2^2048."""
        files = mp.parse_aota(self.stock)
        key = mp.cipher_for(files, self.matrix).decrypt(files["mbrec.bin"][2])[module_check.BOOT_KEY]
        inverse, n, square = (int.from_bytes(key[a:b], "little") for a, b in ((0, 4), (4, 260), (260, 516)))
        self.assertEqual(n.bit_length(), 2048)
        self.assertEqual((inverse * n + 1) % 2 ** 32, 0)
        self.assertEqual(square, 2 ** 4096 % n)

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            dump, installed, out = (Path(tmp) / n for n in ("flash.bin", "dump.hex", "original.hex"))
            dump.write_bytes(self.flash(self.stock, self.dump_image))
            installed.write_bytes(self.dump_image)

            def run(*args):
                with mock.patch.object(sys, "argv", ["module_check.py", str(dump), *map(str, args)]), \
                        contextlib.redirect_stdout(io.StringIO()) as shown:
                    module_check.main()
                return shown.getvalue()

            for reason, args in (
                ("go together", (installed, "--restore", out)),
                ("go together", (installed, "--version-code", "0x70702")),
                ("needs INSTALLED", ("--restore", out, "--version-code", "0x70702")),
                ("must be above", (installed, "--restore", out, "--version-code", "0x70701")),
                ("must be above", (installed, "--restore", out, "--version-code", "0x100000")),
            ):
                with self.subTest(args=args[1:]), self.assertRaisesRegex(SystemExit, reason):
                    run(*args)
                self.assertFalse(out.exists())
            self.assertIn("PASS: the original firmware is in the dump", run(installed))
            with self.assertRaisesRegex(SystemExit, "takes no INSTALLED"):
                run(installed, "--fits", installed)
            with self.assertRaisesRegex(SystemExit, "not above"):
                run("--fits", installed)
            dump.write_bytes(self.flash(self.stock))
            self.assertIn("PASS: the update fits this module", run("--fits", installed))
            early = Path(tmp) / "early.hex"
            with self.assertRaisesRegex(SystemExit, "must be above"):
                run("--fits", installed, "--restore", early, "--version-code", "0x70701")
            self.assertFalse(early.exists())
            run("--fits", installed, "--restore", early, "--version-code", "0x70702")
            self.assertEqual(early.read_bytes(), mp.build(self.stock, self.matrix, "stock", 0x70702)[0])
            dump.write_bytes(self.flash(self.stock, self.dump_image))
            run(installed, "--restore", out, "--version-code", "0x70702")
            built = out.read_bytes()
            self.assertEqual(built, mp.build(self.stock, self.matrix, "stock", 0x70702)[0])
            with self.assertRaisesRegex(SystemExit, "exists"):
                run(installed, "--restore", out, "--version-code", "0x70703")
            self.assertEqual(out.read_bytes(), built)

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
