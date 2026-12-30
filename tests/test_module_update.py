"""Run the Bluetooth module's own updater, heap and boot block against a virtual flash chip.

The vendor code comes from the A09/A16 image. Only the hardware, the settings
store and the boot ROM's helpers are replaced. The boot ROM itself, which loads
the boot block, is not covered. Needs what tests/test_module_avrcp.py needs.
"""

import struct
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import module_check
import module_patch as mp
from test_module_avrcp import FREE_PAGES, READY, STOP, p32, stock_and_matrix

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

Z_MALLOC, PANIC = 0xBF015384, 0xBF0731E4
SECTOR = 0x1000
SOURCE, FLASH = 0xBFC7E400, 0xBFC7E100  # driver tables: the update file, the flash chip
NOTHING, READ, WRITE, ERASE, LOAD = range(0xBFC7E200, 0xBFC7E250, 16)
RECOVERY = "recovery"  # the boot block gave up and entered USB download mode


class Panic(Exception):
    pass


class EraseOutOfRange(Exception):
    pass


class Cpu:
    """Vendor code with hooks at chosen addresses. A hook gets the four arguments and returns the result."""

    def __init__(self, hooks):
        self.uc = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 + UC_MODE_LITTLE_ENDIAN)
        for base, size in ((0x1E000000, 0x1000), (0x1F000000, 0x100000), (0x1FC20000, 0x60000)):
            self.uc.mem_map(base, size)
        self.hooks = hooks
        for address in hooks:
            for alias in (address, address & 0x1FFFFFFF):
                self.uc.hook_add(UC_HOOK_CODE, self._hook, begin=alias, end=alias)

    def _hook(self, uc, address, size, _):
        args = [uc.reg_read(r) for r in (UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_A3)]
        value = self.hooks[(address | 0xA0000000) & 0xFFFFFFFF](*args)
        uc.reg_write(UC_MIPS_REG_V0, value or 0)
        uc.reg_write(UC_MIPS_REG_PC, uc.reg_read(UC_MIPS_REG_RA))

    def write(self, address, data):
        self.uc.mem_write(address & 0x1FFFFFFF, bytes(data))

    def read(self, address, size):
        return bytes(self.uc.mem_read(address & 0x1FFFFFFF, size))

    def string(self, address):
        return self.read(address, 64).split(b"\0")[0].decode()

    def call(self, function, *args):
        for register, value in zip((UC_MIPS_REG_A0, UC_MIPS_REG_A1), args):
            self.uc.reg_write(register, value)
        self.uc.reg_write(UC_MIPS_REG_SP, 0xBFC7D000)
        self.uc.reg_write(UC_MIPS_REG_RA, STOP | 1)
        self.uc.emu_start(function | 1, STOP, count=400_000_000)
        assert self.uc.reg_read(UC_MIPS_REG_PC) & 0x1FFFFFFE == STOP & 0x1FFFFFFF, "did not return"
        return struct.unpack("<i", struct.pack("<I", self.uc.reg_read(UC_MIPS_REG_V0)))[0]


class Module:
    """A module with 2 MiB of flash, started from the slot its boot block picks."""

    def __init__(self, cipher, boot_block, flash, settings=None):
        self.cipher, self.boot_block = cipher, boot_block
        self.flash, self.settings, self.journal = bytearray(flash), dict(settings or {}), []
        self.start()

    def start(self):
        self.slot = boot(self.cipher, self.boot_block, self.flash)
        assert self.slot in (0, 1), self.slot
        offsets = module_check.SLOTS[self.slot]
        self.system, self.clock, self.source = offsets["zephyr.bin"], 0, b""
        nothing = dict.fromkeys((
            0xBF024B2C, 0xBF07485C,  # printk, heap dump
            0xBF076480, 0xBF0762E4, 0xBFC23710, 0xBFC23748, 0xBFC23774, 0xBFC23788,  # scheduler and interrupt locks
            NOTHING), lambda *_: 0)
        self.cpu = cpu = Cpu({
            **nothing,
            READ: self._read, WRITE: self._write, ERASE: self._erase, LOAD: self._load,
            PANIC: self._panic, 0xBF0156C4: self._panic,
            0xBF073CDC: lambda *_: 0xBFC7E000,  # device_get_binding
            0xBF072CBC: lambda a, *_: self.system + (a & 0xFFFFF if a >> 20 == 0xBF0 else 0),  # flash address of mapped code
            0xBF023010: self._save, 0xBF023048: self._recall,
            0xBF076A8C: self._tick,
        })
        cpu.write(0xBF000000, self.cipher.decrypt(bytes(self.flash[self.system:self.system + module_check.SYSTEM_SIZE])))
        cpu.write(0xBE000000, self.cipher.decrypt(bytes(self.flash[offsets["param.bin"]:][:0x200])))
        cpu.call(0xBF073DFC)  # clear .bss
        cpu.call(0xBF073E18)  # copy .data
        cpu.call(0xBF074FBC)  # heap pages
        cpu.call(0xBF015404)  # heap
        for size in (600, 0x800):  # the UART service's receive buffer and thread stack (0xbf01348c)
            self.allocate(size)
        cpu.write(0xBFC290EC, p32(0xBE000000))  # partition table
        cpu.write(0xBFC7E000, p32(0) + p32(FLASH))
        cpu.write(FLASH, b"".join(p32(f | 1) for f in (NOTHING, READ, WRITE, NOTHING, ERASE)))
        cpu.write(SOURCE, b"".join(p32(f | 1) for f in (NOTHING, NOTHING, NOTHING, LOAD, NOTHING, NOTHING)))
        cpu.write(0xBFC7E300, p32(0xBF09B22C) + p32(0xBF00A1C5) + p32(4))
        cpu.call(0xBF031048, 0xBFC7E300)  # main() prepares the updater at every start (0xbf00962c)

    def _panic(self, message, *_):
        raise Panic(self.cpu.string(message))

    def _tick(self, *_):
        self.clock += 50
        return self.clock

    def _read(self, _, offset, to, size):
        assert offset + size <= len(self.flash)
        self.cpu.write(to, self.flash[offset:offset + size])

    def _write(self, _, offset, data, size):
        self._change("write", offset, self.cpu.read(data, size))

    def _erase(self, _, offset, size, __):
        assert offset % SECTOR == size % SECTOR == 0
        if offset + size > len(self.flash):
            raise EraseOutOfRange("%#x bytes at %#x" % (size, offset))
        for at in range(offset, offset + size, SECTOR):
            self._change("erase", at, SECTOR)

    def _save(self, name, data, size, _):
        self._change("save", self.cpu.string(name), self.cpu.read(data, size))

    def _recall(self, name, to, size, _):
        value = self.settings.get(self.cpu.string(name))
        if not value:
            return 0xFFFFFFFF
        self.cpu.write(to, value[:size])
        return len(value)

    def _load(self, _, offset, to, size):
        self.cpu.write(to, self.source[offset:offset + size].ljust(size, b"\0"))

    def _change(self, *step):
        self.journal.append(step)
        apply(step, self.flash, self.settings)

    def allocate(self, size):
        return self.cpu.call(Z_MALLOC, size) & 0xFFFFFFFF

    def pages(self):
        return self.cpu.read(FREE_PAGES, 1)[0]

    def update(self, image):
        """The calls the UART command 0x20 handler makes; returns the updater's result."""
        cpu, self.source = self.cpu, image
        for size in (0x200, 0x210):  # the handler's own buffers
            self.allocate(size)
        cpu.write(0xBFC7E300, p32(0xBF09B22C) + bytes(8))
        updater = cpu.call(0xBF031048, 0xBFC7E300) & 0xFFFFFFFF
        cpu.write(0xBFC7E380, p32(SOURCE) + p32(4))
        cpu.call(0xBF030F9C, updater, 0xBFC7E380)
        return cpu.call(0xBF0302A4, updater)


def apply(step, flash, settings, partly=False):
    """One flash or settings change; partly: power fails halfway through it."""
    kind, where, what = step
    if kind == "save":
        if not partly:
            settings[where] = what
    elif kind == "erase":
        size = what // 2 if partly else what
        flash[where:where + size] = b"\xff" * size
    else:  # programming flash can only clear bits
        what = what[:len(what) // 2] if partly else what
        old = int.from_bytes(flash[where:where + len(what)], "little")
        flash[where:where + len(what)] = (old & int.from_bytes(what, "little")).to_bytes(len(what), "little")


def power_cuts(journal, flash, points):
    """(step, flash, settings) as power loss halfway through each of the chosen steps leaves them."""
    flash, settings = bytearray(flash), {}
    for i, step in enumerate(journal):
        if i in points:
            cut, kept = bytearray(flash), dict(settings)
            apply(step, cut, kept, partly=True)
            yield i, cut, kept
        apply(step, flash, settings)


def boot(cipher, boot_block, flash):
    """Run the vendor's boot block: the slot it starts, or RECOVERY."""
    mapped = {}

    def map_flash(index, offset, to, _):
        cpu.write(to, cipher.decrypt(bytes(flash[offset:offset + SECTOR])))
        mapped[index] = offset

    def finish(result):
        def stop(*_):
            ended.append(result)
            cpu.uc.reg_write(UC_MIPS_REG_RA, STOP | 1)
        return stop

    ended = []
    cpu = Cpu({
        **dict.fromkeys((0xBFC38A2C, 0xBFC38A44, 0xBFC38B08, 0xBFC38B7C, 0xBFC389CC, 0xBFC38BB0,
                         0xBFC38BE8, 0xBFC38BF8, 0xBFC38C1C), lambda *_: 0),  # clocks, pins, console, reset reason
        0xBFC38B2C: lambda *_: 1,  # chip ready
        0xBFC38B54: lambda to, value, size, _: cpu.write(to, bytes([value]) * size),
        0xBFC38B68: lambda to, data, size, _: cpu.write(to, cpu.read(data, size)),
        0xBFC38604: map_flash,
        0xBFC385C8: finish(RECOVERY),
        0xBF000030: finish("system"),
    })
    cpu.write(0xBFC38000, boot_block)
    cpu.call(0xBFC38750)
    if ended[0] == RECOVERY:
        return RECOVERY
    return [slot["zephyr.bin"] for slot in module_check.SLOTS].index(mapped[1])


@unittest.skipUnless(READY, "needs firmware/ inputs, the MIPS toolchain and unicorn")
class TestUpdate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock, cls.matrix = stock_and_matrix()
        files = mp.parse_aota(cls.stock)
        cls.cipher = mp.cipher_for(files, cls.matrix)
        cls.boot_block = cls.cipher.decrypt(files["mbrec.bin"][2])
        cls.dump = cls.build("dump", 0x70701)

    @classmethod
    def build(cls, name, code):
        return mp.build(cls.stock, cls.matrix, name, code)[0]

    def flash(self, *images):
        out = bytearray(b"\xff" * module_check.FLASH_SIZE)
        for slot, image in enumerate(images):
            if image:
                self.install(out, slot, image)
        return out

    @staticmethod
    def install(flash, slot, image):
        files = mp.parse_aota(image)
        for name, at in module_check.SLOTS[slot].items():
            flash[at:at + len(files[name][2])] = files[name][2]

    def holds(self, flash, slot, image):
        expected = bytearray(flash)
        self.install(expected, slot, image)
        return expected == flash

    def module(self, flash, settings=None):
        return Module(self.cipher, self.boot_block, flash, settings)

    def boot(self, flash):
        return boot(self.cipher, self.boot_block, flash)

    def test_boot_block_choice(self):
        newer = self.build("stock", 0x70701)
        no_system = self.flash(self.stock, newer)
        no_system[0xFE000:0xFF000] = b"\xff" * SECTOR
        bad_version = self.flash(self.stock, newer)
        bad_version[0x3184] ^= 1
        for name, flash, slot in (
            ("newer in slot 1", self.flash(self.stock, newer), 1),
            ("newer in slot 0", self.flash(newer, self.stock), 0),
            ("same version", self.flash(self.stock, self.stock), 0),
            ("only slot 1", self.flash(None, self.stock), 1),
            ("newer without a system", no_system, 0),
            ("newer with a damaged version block", bad_version, 0),
            ("empty", self.flash(), RECOVERY),
        ):
            with self.subTest(name):
                self.assertEqual(self.boot(flash), slot)

    def test_planned_flashes(self):
        """docs/module-flash.md from either starting slot: dump, original, avrcp, avrcp-debug, original."""
        for start in (0, 1):
            m = self.module(self.flash(*(None,) * start, self.stock))
            self.assertEqual((m.slot, m.update(self.dump)), (start, 0))
            original = module_check.check(m.flash, self.dump, self.matrix)[1][1]
            m.start()
            self.assertTrue(self.holds(m.flash, m.slot, self.dump))
            for image in (module_check.restore(self.dump, original, 0x70702), self.build("avrcp", 0x70703),
                          self.build("avrcp-debug", 0x70704), module_check.restore(self.dump, original, 0x70705)):
                before = m.slot
                self.assertEqual(m.update(image), 0)
                m.start()
                self.assertEqual(m.slot, 1 - before)
                self.assertTrue(self.holds(m.flash, m.slot, image))

    def damaged(self, name, at):
        out = bytearray(self.dump)
        out[mp.parse_aota(self.dump)[name][1] + at] ^= 1
        return bytes(out)

    def test_refused_files_erase_only_the_other_slot(self):
        renamed = bytearray(self.dump.replace(b"ats2851_dvb", b"ats2851_xyz"))
        at, size = struct.unpack_from("<II", renamed, 0x210)
        struct.pack_into("<I", renamed, 0x21C, zlib.crc32(renamed[at:at + size]))
        struct.pack_into("<I", renamed, 0x18, zlib.crc32(renamed[0x400:]))
        struct.pack_into("<I", renamed, 4, zlib.crc32(renamed[8:0x400]))
        mp.parse_aota(bytes(renamed))
        for name, image in (
            ("same version", self.build("stock", 0x70700)),
            ("damaged header", b"X" + self.dump[1:]),
            ("other board", bytes(renamed)),
            ("damaged system", self.damaged("zephyr.bin", 0x5000)),
            ("damaged boot block", self.damaged("mbrec.bin", 0x800)),
            ("damaged version block", self.damaged("param.bin", 0x100)),
            ("truncated", self.dump[:0x60000]),
        ):
            with self.subTest(name):
                m = self.module(self.flash(self.stock, self.stock))
                self.assertNotEqual(m.update(image), 0)
                self.assertTrue(self.holds(m.flash, 0, self.stock))
                self.assertFalse(self.holds(m.flash, 1, self.stock))
                self.assertEqual(self.boot(m.flash), 0)

    def test_first_start_erases_the_old_slot(self):
        m = self.module(self.flash(self.stock))
        self.assertEqual(m.update(self.dump), 0)
        self.assertTrue(self.holds(m.flash, 0, self.stock))
        m.start()
        self.assertEqual(m.flash, self.flash(None, self.dump))
        self.assertEqual(m.update(self.dump), -11)
        self.assertEqual(m.flash, self.flash(None, self.dump))

    def check_power_loss(self, start, flash, settings, retry):
        self.assertTrue(self.holds(flash, start, self.stock))
        slot = self.boot(flash)
        self.assertTrue(slot == start or self.holds(flash, slot, self.dump))
        if retry:
            m = self.module(flash, settings)
            self.assertEqual(m.update(self.dump), 0)
            self.assertTrue(self.holds(m.flash, 1 - start, self.dump))
            self.assertEqual(self.boot(m.flash), 1 - start)

    def test_power_loss(self):
        for start in (0, 1):
            before = self.flash(*(None,) * start, self.stock)
            m = self.module(before)
            self.assertEqual(m.update(self.dump), 0)
            last = len(m.journal) - 1
            erased, written = (self.first(m.journal, kind, module_check.SLOTS[1 - start]["mbrec.bin"]) for kind in ("erase", "write"))
            self.assertTrue(erased < 0.01 * last and written > 0.99 * last, (erased, written, last))
            saves = {i for i, step in enumerate(m.journal) if step[0] == "save"}
            # Cuts during the last three steps start the new image: test_power_loss_after_the_version_block.
            retries = {i for i in saves | {i - 1 for i in saves} | {last // 2} if 0 <= i < last - 2}
            points = {*range(0, last, 500), *range(last - 60, last + 1)} | retries
            for i, flash, settings in power_cuts(m.journal, before, points):
                with self.subTest(start=start, step=i, of=last):
                    self.check_power_loss(start, flash, settings, i in retries)

    def test_power_loss_after_the_version_block(self):
        """The new image already starts. Until the module has recorded that, its first start destroys it."""
        for start in (0, 1):
            before = self.flash(*(None,) * start, self.stock)
            m = self.module(before)
            self.assertEqual(m.update(self.dump), 0)
            last = len(m.journal) - 1
            for i, flash, settings in power_cuts(m.journal, before, {last - 2, last - 1, last}):
                with self.subTest(start=start, step=i, of=last):
                    self.assertEqual(self.boot(flash), 1 - start)
                    if i == last - 2 and start == 0:
                        with self.assertRaisesRegex(EraseOutOfRange, "0xfffff000 bytes at 0x3000"):
                            self.module(flash, settings)
                        continue
                    again = self.module(flash, settings)
                    if i == last - 2:
                        self.assertEqual(self.boot(again.flash), RECOVERY)
                        continue
                    self.assertTrue(self.holds(again.flash, 1 - start, self.dump))
                    self.assertEqual(again.update(self.dump), -11)
                    self.assertTrue(self.holds(again.flash, 1 - start, self.dump))

    @staticmethod
    def first(journal, kind, where):
        return next(i for i, step in enumerate(journal) if step[:2] == (kind, where))

    def test_interrupted_update_refuses_another_version_once(self):
        before = self.flash(self.stock)
        m = self.module(before)
        self.assertEqual(m.update(self.dump), 0)
        _, flash, settings = next(power_cuts(m.journal, before, {len(m.journal) // 2}))
        m, higher = self.module(flash, settings), self.build("dump", 0x70702)
        self.assertEqual([m.update(higher), m.update(higher)], [-11, 0])

    def test_heap(self):
        """The free page count the patches read, and what happens when the heap runs out."""
        m = self.module(self.flash(self.stock))
        self.assertEqual(m.pages(), 5)
        seen = [m.pages() for _ in range(17) if m.allocate(292)]
        self.assertEqual(seen, [5, 5] + [n for n in range(4, -1, -1) for _ in range(3)])
        with self.assertRaisesRegex(Panic, "malloc"):
            m.allocate(292)

    def test_update_needs_three_pages(self):
        for held, works in ((2, True), (3, False)):
            m = self.module(self.flash(self.stock))
            for _ in range(held):
                m.allocate(0x700)
            with self.subTest(free=m.pages()):
                if works:
                    self.assertEqual(m.update(self.dump), 0)
                else:
                    with self.assertRaises(Panic):
                        m.update(self.dump)


if __name__ == "__main__":
    unittest.main()
