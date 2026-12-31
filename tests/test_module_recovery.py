"""Test the tools that read the Bluetooth module through its board.

The module's own shell code and the RAM program run in a MIPS emulator. Only the
boot ROM, the allocator, the line queue and the interrupt and power locks are
replaced. Skipped without the inputs listed in tests/test_module_avrcp.py.
"""

import contextlib
import io
import os
import random
import re
import select
import struct
import sys
import tempfile
import termios
import threading
import tty
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "tools"), str(HERE)]
import module_adfu
import module_check
import module_patch as mp
import module_shell
import test_module_avrcp as avrcp
from test_module_avrcp import READY, p32, stock_and_matrix

if avrcp.Uc:
    from unicorn import (
        UC_ARCH_MIPS,
        UC_HOOK_CODE,
        UC_MODE_LITTLE_ENDIAN,
        UC_MODE_MIPS32,
        Uc,
    )
    from unicorn.mips_const import (
        UC_CPU_MIPS32_4KEM,
        UC_MIPS_REG_A0,
        UC_MIPS_REG_A1,
        UC_MIPS_REG_A2,
        UC_MIPS_REG_A3,
        UC_MIPS_REG_PC,
        UC_MIPS_REG_RA,
        UC_MIPS_REG_SP,
        UC_MIPS_REG_V0,
    )

ROM_TABLE, STACK, STOP = 0xC00A0120, 0xBFC5F000, 0xBFC7F800
FUNCTIONS, OPERATIONS, BUS, STUBS = 0xBFC70000, 0xBFC71000, 0xBFC72000, 0xBFC73000
RAM_DATA, RAM_START = mp.BASE + 0xC14A8, 0xBFC21000  # zephyr.bin's copy of its initial RAM
SHELL_THREAD, SHELL_LINE = 0xBF070A08, 0xBFC50000
FLASH = random.Random(2851).randbytes(module_adfu.FLASH_SIZE)


def physical(address):
    return address if address >= 0xC0000000 else address & 0x1FFFFFFF


class Chip:
    """CPU and memory, with the boot ROM's functions in Python."""

    def __init__(self, zephyr=b""):
        self.uc = Uc(UC_ARCH_MIPS, UC_MODE_MIPS32 + UC_MODE_LITTLE_ENDIAN)
        self.uc.ctl_set_cpu_model(UC_CPU_MIPS32_4KEM)  # fixed memory map: ROM_TABLE needs no TLB entry
        self.uc.mem_map(0x1F000000, 0x100000)
        self.uc.mem_map(0x1FC00000, 0x80000)
        self.uc.mem_map(0xC0000000, 0x200000)
        self.write(mp.BASE, zephyr)
        self.write(RAM_START, zephyr[RAM_DATA - mp.BASE:][:0x43BC])
        self.reads, self.output = [], bytearray()
        self.stubs = 0
        self.write(ROM_TABLE, p32(FUNCTIONS))
        self.write(FUNCTIONS, p32(FUNCTIONS + 0x100))
        for index, function in ((18, self.uart_puts), (19, self.vsnprintf), (21, lambda *_: OPERATIONS), (22, lambda *_: BUS)):
            self.write(FUNCTIONS + 0x100 + 4 * index, p32(self.stub(function)))
        self.write(OPERATIONS + 4 * 5, p32(self.stub(self.flash_read)))
        self.write(BUS, struct.pack("<8I", *range(BUS + 0x100, BUS + 0x108)))

    def write(self, address, data):
        self.uc.mem_write(physical(address), bytes(data))

    def read(self, address, size):
        return bytes(self.uc.mem_read(physical(address), size))

    def text(self, address):
        return self.read(address, 256).split(b"\0")[0].decode()

    def stub(self, function):
        self.stubs += 16
        self.replace(STUBS + self.stubs, function)
        return STUBS + self.stubs | 1

    def replace(self, address, function):
        def hook(uc, *_):
            args = [uc.reg_read(r) for r in (UC_MIPS_REG_A0, UC_MIPS_REG_A1, UC_MIPS_REG_A2, UC_MIPS_REG_A3)]
            uc.reg_write(UC_MIPS_REG_V0, function(*args) or 0)
            uc.reg_write(UC_MIPS_REG_PC, uc.reg_read(UC_MIPS_REG_RA))
        self.uc.hook_add(UC_HOOK_CODE, hook, begin=address, end=address + 1)

    def call(self, address, argument=0):
        self.uc.reg_write(UC_MIPS_REG_A0, argument)
        self.uc.reg_write(UC_MIPS_REG_SP, STACK)
        self.uc.reg_write(UC_MIPS_REG_RA, STOP | address & 1)
        self.uc.emu_start(address, STOP, count=5_000_000)

    def flash_read(self, device, address, buffer, length):
        self.device = list(struct.unpack("<15I", self.read(device, 60)))
        self.reads.append((address, length))
        self.write(buffer, FLASH[address:address + length])

    def uart_puts(self, buffer, length, *_):
        self.output += self.read(buffer, length)

    def vsnprintf(self, buffer, size, _, template):
        values = struct.unpack("<I", self.read(self.uc.reg_read(UC_MIPS_REG_SP) + 16, 4))[0]
        words = iter(struct.unpack("<16I", self.read(values, 64)))
        text = re.sub(r"%(0?\d*)([xs])", lambda m: self.text(next(words)) if m[2] == "s" else format(next(words), m[1] + "x"),
                      self.text(template)).encode("latin1")[:size - 1]
        self.write(buffer, text + b"\0")
        return len(text)


class ShellPort:
    """The module's real shell, on the far end of the serial line."""

    def __init__(self, zephyr):
        self.chip = Chip(zephyr)
        self.chip.replace(0xBF015384, lambda *_: 0xBFC60000)  # z_malloc
        # z_free, interrupt lock and unlock, power lock and unlock, k_queue_append
        for address in (0xBF015394, 0xBFC23774, 0xBFC23788, 0xBF0581E0, 0xBF05822C, 0xBF075E58):
            self.chip.replace(address, lambda *_: 0)
        self.chip.replace(0xBF075EF8, self.next_line)  # k_queue_get
        self.chip.write(0xBFC290CC, p32(0xBF0BCC8C))  # "shell> ", set by the shell at boot
        self.chip.write(0xBFC292C0, p32(0xBFC61000))  # current thread, for the scheduler lock
        self.chip.write(0xBFC243E0 + 56, p32(OPERATIONS))  # set by the flash driver at boot
        self.sent, self.damage = [], []

    def next_line(self, *_):
        if not self.waiting:
            self.chip.uc.emu_stop()
            return 0
        self.waiting = False
        return SHELL_LINE

    def send(self, line):
        self.sent.append(line)
        self.waiting = True
        self.chip.output[:] = line.encode() + b"\r\n"  # the echo
        self.chip.write(SHELL_LINE, bytes(4) + line.encode() + b"\0")
        self.chip.call(SHELL_THREAD | 1)
        if self.damage:
            self.chip.output[:] = self.damage.pop()(bytes(self.chip.output))

    def receive(self, timeout=None):
        data = bytes(self.chip.output[:700])
        del self.chip.output[:700]
        return data


@unittest.skipUnless(READY, "needs unicorn, the MIPS toolchain and firmware/")
class TestShell(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw, matrix = stock_and_matrix()
        files = mp.parse_aota(raw)
        cls.zephyr = mp.cipher_for(files, matrix).decrypt(files["zephyr.bin"][2])

    def setUp(self):
        self.port = ShellPort(self.zephyr)
        patch = mock.patch.object(module_shell, "TIMEOUT", 0.05)
        patch.start()
        self.addCleanup(patch.stop)

    def test_flash_through_the_real_shell_command(self):
        self.assertEqual(module_shell.read_region(self.port, "flash", 0x1000), FLASH[:0x1000])
        self.assertEqual(self.port.chip.reads, [(at, 256) for at in range(0, 0x1000, 256)])

    def test_end_of_flash(self):
        address = module_shell.REGIONS["flash"][2] - module_shell.CHUNK
        self.assertEqual(module_shell.read_chunk(self.port, module_shell.REGIONS["flash"][0], address), FLASH[address:])

    def test_boot_rom_through_the_real_shell_command(self):
        rom = random.Random(1).randbytes(0x1000)
        self.port.chip.write(0xBFC00000, rom)
        self.assertEqual(module_shell.read_region(self.port, "rom", 0x1000), rom)

    def test_lost_and_mixed_lines_are_read_again(self):
        self.port.damage = [
            lambda out: out.replace(b"\n", b"", 9),
            lambda out: out[:1500] + b"[log] volume 5\n" + out[1500:],
            lambda out: out[:200],
        ]
        self.assertEqual(module_shell.read_region(self.port, "flash", module_shell.CHUNK), FLASH[:module_shell.CHUNK])
        self.assertEqual(len(self.port.sent), 4)

    def test_no_reply_stops(self):
        self.port.damage = [lambda out: b""] * module_shell.ATTEMPTS
        with self.assertRaisesRegex(SystemExit, "no complete reply for address 0x0"):
            module_shell.read_region(self.port, "flash", module_shell.CHUNK)


class TestSerialPort(unittest.TestCase):
    """The command line, over a pseudo-terminal."""

    def setUp(self):
        self.module, tool = os.openpty()
        tty.setraw(tool)  # or the terminal itself echoes
        self.path = os.ttyname(tool)
        self.typed = []
        self.addCleanup(os.close, self.module)
        self.addCleanup(os.close, tool)

    def answer(self, flip_after=None):
        line = b""
        with contextlib.suppress(OSError):
            while True:
                byte = os.read(self.module, 1)
                if byte != b"\r":
                    line += byte
                    continue
                self.typed.append(line.decode())
                os.write(self.module, line + b"\r\nshell> ")
                match = re.fullmatch(rb"kernel flash xspi_nor read (\w+) (\w+)", line)
                line = b""
                if match:
                    address, length = int(match[1], 16), int(match[2], 16)
                    data = bytearray(FLASH[address:address + length])
                    data[0] ^= flip_after is not None and len(self.typed) > flip_after
                    for at in range(0, length, 16):
                        os.write(self.module, b"%08x: %s    ................\r\n" % (address + at, data[at:at + 16].hex(" ").encode()))

    def run_tool(self, out, **kwargs):
        threading.Thread(target=self.answer, kwargs=kwargs, daemon=True).start()
        with mock.patch.object(sys, "argv", ["module_shell.py", "read", self.path, str(out), "--size", "0x800"]), \
                contextlib.redirect_stdout(io.StringIO()):
            module_shell.main()

    def test_read_writes_the_file_and_types_only_read_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "flash.bin"
            self.run_tool(out)
            self.assertEqual(out.read_bytes(), FLASH[:0x800])
            self.assertEqual(self.typed, ["", *["kernel flash xspi_nor read 0 400", "kernel flash xspi_nor read 400 400"] * 2])
            with self.assertRaisesRegex(SystemExit, "exists"):
                self.run_tool(out)

    def test_passes_that_differ_write_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "flash.bin"
            with self.assertRaisesRegex(SystemExit, "passes differ"):
                self.run_tool(out, flip_after=3)
            self.assertFalse(out.exists())

    def test_port_is_raw_at_3_000_000_baud(self):
        port = module_shell.Port(self.path, os.O_RDWR)
        self.addCleanup(os.close, port.fd)
        iflag, oflag, cflag, lflag, ispeed, ospeed, cc = termios.tcgetattr(port.fd)
        self.assertEqual((iflag, oflag, lflag, ispeed, ospeed), (0, 0, 0, termios.B3000000, termios.B3000000))
        self.assertEqual(cflag & (termios.CSIZE | termios.PARENB | termios.CSTOPB | termios.CREAD), termios.CS8 | termios.CREAD)
        self.assertEqual((cc[termios.VMIN], cc[termios.VTIME]), (1, 0))

    def test_listen_prints_and_sends_nothing(self):
        shown = mock.Mock(buffer=mock.Mock())
        shown.buffer.write.side_effect = KeyboardInterrupt
        os.write(self.module, b"boot text")
        with mock.patch.object(sys, "argv", ["module_shell.py", "listen", self.path]), mock.patch.object(sys, "stdout", shown), \
                mock.patch.object(module_shell.termios, "TCSAFLUSH", termios.TCSANOW), \
                mock.patch.object(module_shell.os, "open", wraps=os.open) as opened:
            module_shell.main()
        shown.buffer.write.assert_called_once_with(b"boot text")
        self.assertEqual(opened.call_args.args[1] & os.O_ACCMODE, os.O_RDONLY)
        self.assertEqual(select.select([self.module], [], [], 0.05)[0], [])

    def test_unusable_size_is_refused(self):
        for region, size in (("flash", "0"), ("flash", "0x401"), ("flash", "0x200400"), ("rom", "0x10400")):
            with self.subTest(region + size), self.assertRaisesRegex(SystemExit, "--size must be a multiple of 1024"), \
                    mock.patch.object(sys, "argv", ["module_shell.py", "read", "/none", "/none", "--region", region, "--size", size]):
                module_shell.main()

    def test_missing_port_is_a_plain_error(self):
        with mock.patch.object(sys, "argv", ["module_shell.py", "listen", self.path + "-missing"]), \
                self.assertRaisesRegex(SystemExit, "error: .*No such file"):
            module_shell.main()


@contextlib.contextmanager
def usb_devices(*links, driver=False, endpoints=(0x01, 0x82)):
    """Replace pyusb. Each link is one device in recovery mode."""
    def device(link):
        ends = [mock.Mock(bEndpointAddress=address, wMaxPacketSize=512) for address in endpoints]
        for end in ends:
            end.write = lambda data, timeout: link.send(data)
            end.read = lambda size, timeout: link.receive(size) if size % 512 == 0 else None
        interface = mock.MagicMock(bInterfaceNumber=0)
        interface.__iter__.side_effect = lambda: iter(ends)
        return mock.Mock(**{"get_active_configuration.return_value": {(0, 0): interface}, "is_kernel_driver_active.return_value": driver})

    usb, devices = mock.MagicMock(), [device(link) for link in links]
    usb.core.find = lambda find_all, idVendor, idProduct: iter(devices if (idVendor, idProduct) == (0x10D6, 0x10D6) else [])
    usb.util.ENDPOINT_OUT, usb.util.ENDPOINT_IN = 0, 0x80
    usb.util.endpoint_direction = lambda address: address & 0x80
    usb.util.endpoint_type.return_value = usb.util.ENDPOINT_TYPE_BULK
    with mock.patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core, "usb.util": usb.util}):
        yield devices


class TestUsbDevice(unittest.TestCase):
    def test_disk_driver_is_detached(self):
        for driver in (True, False):
            with self.subTest(driver), usb_devices(None, driver=driver) as devices:
                module_adfu.open_rom()
                self.assertEqual(devices[0].detach_kernel_driver.mock_calls, [mock.call(0)] * driver)

    def test_anything_but_one_usable_device_is_refused(self):
        for links, endpoints, reason in (((), (1, 0x82), "0 devices"), ((None, None), (1, 0x82), "2 devices"), ((None,), (1,), "bulk endpoints")):
            with self.subTest(reason), usb_devices(*links, endpoints=endpoints), self.assertRaisesRegex(SystemExit, reason):
                module_adfu.open_rom()


class RomLink:
    """The boot ROM's USB commands. `run` executes the uploaded program."""

    def __init__(self):
        self.chip, self.reply, self.block, self.runs = Chip(), [], None, 0
        self.corrupt, self.flip = False, ()

    def send(self, data):
        if self.block is None:
            magic, tag, length, flags, unit, size, block = struct.unpack("<4sIIBBB16s", data)
            assert (magic, tag, unit, size) == (b"USBC", 0, 0, 16)
            assert flags == (0x80 if block[0] == 0xCC or block[:2] == b"\xcd\x93" else 0)  # 0x80: the module sends data
            self.block = block
            if block[:2] == b"\xcd\x13":
                self.expected = length
                return
        code, count, address = self.block[:2], *struct.unpack_from("<II", self.block, 5)
        if code[0] == 0xCC:
            self.reply.append(b"\0CADFUD\x16QA\0")
        elif code == b"\xcd\x13":
            assert len(data) == self.expected == count
            self.chip.write(address, b"\0" + data[1:] if self.corrupt else data)
        elif code == b"\xcd\x93":
            data = self.chip.read(address, count)
            self.reply.append(data[:-1] + bytes([data[-1] ^ 1]) if self.runs in self.flip else data)
        elif code == b"\xcd\x20":
            self.runs += 1
            self.chip.call(address)
        else:
            raise AssertionError("unexpected command " + code.hex())
        self.reply.append(b"USBS" + bytes(9))
        self.block = None

    def receive(self, length):
        assert length >= len(self.reply[0])
        return self.reply.pop(0)


@unittest.skipUnless(READY, "needs unicorn, the MIPS toolchain and firmware/")
class TestRecoveryMode(unittest.TestCase):
    def setUp(self):
        self.link = RomLink()
        self.rom = module_adfu.Rom(self.link.send, self.link.receive)

    def test_flash_through_the_ram_program(self):
        self.assertIn(b"ADFU", self.rom.identify())
        entry = module_adfu.load_program(self.rom)
        self.assertEqual(module_adfu.read_flash(self.rom, entry, 0x3000), FLASH[:0x3000])
        last = module_adfu.FLASH_SIZE - module_adfu.CHUNK
        self.assertEqual(module_adfu.read_chunk(self.rom, entry, last), FLASH[last:])
        self.assertEqual(self.link.chip.reads, [(at, 4096) for at in (0, 0x1000, 0x2000, last)])

    def test_ram_program_uses_the_firmwares_flash_settings(self):
        raw, matrix = stock_and_matrix()
        files = mp.parse_aota(raw)
        firmware = Chip(mp.cipher_for(files, matrix).decrypt(files["zephyr.bin"][2]))
        want = list(struct.unpack("<15I", firmware.read(0xBFC243E0, 60)))
        self.assertEqual(want[2] >> 16 & 0xFF, 4)  # four data lines, which the firmware sets up after its first reads
        want[2] += (1 - 4) << 16
        want[5], want[8], want[14] = BUS, BUS + 0x104, OPERATIONS
        want[13] = 0  # flag for the wait after a write

        module_adfu.read_chunk(self.rom, module_adfu.load_program(self.rom), 0)
        got = self.link.chip.device
        for hook in got[10:12]:
            self.assertIn(hook, range(module_adfu.PROGRAM, module_adfu.REQUEST))
            self.link.chip.call(hook)
        got[10:12] = want[10:12]
        self.assertEqual(got, want)

    def test_program_refuses_addresses_outside_the_flash(self):
        entry = module_adfu.load_program(self.rom)
        for address, length in ((module_adfu.FLASH_SIZE - 4095, 4096), (0xFFFFF000, 4096), (0, 4097)):
            self.rom.write_ram(module_adfu.REQUEST, struct.pack("<III", address, length, 0))
            self.rom.run(entry)
            self.assertEqual(self.rom.read_ram(module_adfu.REQUEST + 8, 4), bytes(4))
        self.assertEqual(self.link.chip.reads, [])

    def run_tool(self, *args):
        with usb_devices(self.link), mock.patch.object(sys, "argv", ["module_adfu.py", *map(str, args)]), \
                mock.patch.object(module_adfu.read_flash, "__defaults__", (0x3000, lambda done: None)), \
                contextlib.redirect_stdout(io.StringIO()):
            module_adfu.main()

    def test_command_line(self):
        self.run_tool("identify")
        self.assertEqual(self.link.runs, 0)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "flash.bin"
            self.link.flip = (5,)  # second pass, second piece
            with self.assertRaisesRegex(SystemExit, "passes differ"):
                self.run_tool("read", out)
            self.assertFalse(out.exists())
            self.run_tool("read", out)
            self.assertEqual(out.read_bytes(), FLASH[:0x3000])
            with self.assertRaisesRegex(SystemExit, "exists"):
                self.run_tool("read", out)
        with mock.patch.object(self.link, "send", side_effect=OSError("pipe")), self.assertRaisesRegex(SystemExit, "error: pipe"):
            self.run_tool("identify")

    def test_other_devices_are_refused(self):
        with mock.patch.object(self.rom, "receive", side_effect=[b"SOMETHINGXX", b"USBS" + bytes(9)]), \
                self.assertRaisesRegex(SystemExit, "unexpected identity"):
            self.rom.identify()

    def test_damaged_upload_is_not_run(self):
        self.link.corrupt = True
        with self.assertRaisesRegex(SystemExit, "did not arrive intact"):
            module_adfu.load_program(self.rom)
        self.assertEqual(self.link.runs, 0)

    def test_oversized_program_is_not_uploaded(self):
        size = len(mp.compile_patch(module_adfu.SOURCE, module_adfu.PROGRAM, "read_flash", ())[0])
        with mock.patch.object(module_adfu, "REQUEST", module_adfu.PROGRAM + size - 1), self.assertRaisesRegex(SystemExit, "too large"):
            module_adfu.load_program(self.rom)
        self.assertEqual(self.link.chip.read(module_adfu.PROGRAM, 4), bytes(4))

    def test_program_that_does_not_finish_stops_the_read(self):
        with mock.patch.object(self.link.chip, "call"), self.assertRaisesRegex(SystemExit, "did not finish at address 0x0"):
            module_adfu.read_chunk(self.rom, module_adfu.PROGRAM, 0)

    def test_refused_command_stops(self):
        with mock.patch.object(self.link.chip, "call"), \
                mock.patch.object(self.rom, "receive", lambda length: b"USBS" + bytes(8) + b"\2"), \
                self.assertRaisesRegex(SystemExit, "refused command cd20"):
            self.rom.run(0)


@unittest.skipUnless(READY, "needs unicorn, the MIPS toolchain and firmware/")
class TestUntouchedDump(unittest.TestCase):
    def test_complete_and_empty_slots(self):
        raw, matrix = stock_and_matrix()
        dump = bytearray(b"\xff" * module_check.FLASH_SIZE)
        self.assertEqual([type(slot) for slot in module_check.survey(dump, matrix)], [str, str])
        for name, (_, _, data) in mp.parse_aota(raw).items():
            if name in module_check.SLOTS[0]:
                at = module_check.SLOTS[0][name]
                dump[at:at + len(data)] = data
        first, second = module_check.survey(dump, matrix)
        self.assertEqual((first.code, second), (0x70700, "slot is empty"))
        self.assertIn("PASS: the dump holds complete firmware", self.run_tool(dump))
        with self.assertRaisesRegex(SystemExit, "no complete firmware"):
            self.run_tool(b"\xff" * module_check.FLASH_SIZE)

    def run_tool(self, dump):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "flash.bin"
            path.write_bytes(dump)
            with mock.patch.object(sys, "argv", ["module_check.py", str(path)]), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                module_check.main()
            return out.getvalue()


if __name__ == "__main__":
    unittest.main()
