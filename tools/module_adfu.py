#!/usr/bin/env python3
"""Read the Bluetooth module's flash over USB while the module is in recovery mode (ADFU).

Needs the case open and a USB cable on the module's own USB pads:
docs/research/module-recovery.md. `identify` sends one query. `read` puts a small
program in the module's RAM that can only read flash, reads everything twice, and
writes OUT only if both passes match. A power cycle clears the RAM. The dump
contains Bluetooth pairing keys: do not publish it.

Disconnect the player's own USB port first: its main chip uses the same USB ID.
`read` needs the mips64-linux-gnu toolchain. Both need pyusb.

Usage: module_adfu.py identify
       module_adfu.py read OUT
"""

import argparse
import hashlib
import struct
import sys
import time
from pathlib import Path

import module_patch as mp

USB_ID = 0x10D6
SOURCE = mp.ROOT / "patches" / "module_adfu" / "read.c"
# The boot ROM loads the boot block at PROGRAM. REQUEST and DONE match read.c.
PROGRAM, REQUEST, DONE = 0xBFC38000, 0xBFC39000, 0x4B4F4E4D
FLASH_SIZE, CHUNK, HEADER = 0x200000, 4096, 12
IDENTIFY, RAM_WRITE, RAM_READ, RUN = (0xCC,), (0xCD, 0x13), (0xCD, 0x93), (0xCD, 0x20)
IDENTITY_LENGTH = 11
ATTEMPTS = 10


class Rom:
    """Boot ROM commands, over send(bytes) and receive(length)."""

    def __init__(self, send, receive):
        self.send, self.receive = send, receive

    def _command(self, block, data=b"", reply=0):
        self.send(struct.pack("<4sIIBBB16s", b"USBC", 0, reply or len(data), 0x80 if reply else 0, 0, 16, block))
        if data:
            self.send(data)
        answer = self.receive(reply) if reply else b""
        status = self.receive(13)
        mp.require(len(answer) == reply and len(status) == 13 and status[:4] == b"USBS" and status[12] == 0,
                   "recovery mode refused command %s. Power-cycle the module before you try again" % block[:2].hex())
        return answer

    def _vendor(self, command, length, address, **transfer):
        return self._command(struct.pack("<BB3xII", *command, length, address), **transfer)

    def identify(self):
        answer = self._command(struct.pack("<B6xH", *IDENTIFY, IDENTITY_LENGTH), reply=IDENTITY_LENGTH)
        mp.require(b"ADFU" in answer, "unexpected identity %s" % answer.hex())
        return answer

    def write_ram(self, address, data):
        self._vendor(RAM_WRITE, len(data), address, data=data)

    def read_ram(self, address, length):
        return self._vendor(RAM_READ, length, address, reply=length)

    def run(self, address):
        self._vendor(RUN, 0, address)


def load_program(rom):
    """Put the reader in RAM, check it, and return its entry address."""
    code, symbols = mp.compile_patch(SOURCE, PROGRAM, "read_flash", ())
    mp.require(PROGRAM + len(code) <= REQUEST, "the RAM program is too large")
    rom.write_ram(PROGRAM, code)
    mp.require(rom.read_ram(PROGRAM, len(code)) == code, "the RAM program did not arrive intact, not running it")
    return symbols["read_flash"]


def read_chunk(rom, entry, address):
    rom.write_ram(REQUEST, struct.pack("<III", address, CHUNK, 0))
    rom.run(entry)
    for _ in range(ATTEMPTS):
        reply = rom.read_ram(REQUEST, HEADER + CHUNK)
        if reply[:HEADER] == struct.pack("<III", address, CHUNK, DONE):
            return reply[HEADER:]
        time.sleep(0.01)
    raise SystemExit("error: the RAM program did not finish at address %#x" % address)


def read_flash(rom, entry, size=FLASH_SIZE, progress=lambda done: None):
    out = bytearray()
    while len(out) < size:
        out += read_chunk(rom, entry, len(out))
        progress(len(out))
    return bytes(out)


def open_rom():
    import usb.core
    import usb.util
    devices = list(usb.core.find(find_all=True, idVendor=USB_ID, idProduct=USB_ID))
    mp.require(len(devices) == 1, "%d devices in recovery mode, expected 1" % len(devices))
    device = devices[0]
    interface = device.get_active_configuration()[(0, 0)]
    ends = {usb.util.endpoint_direction(e.bEndpointAddress): e for e in interface
            if usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK}
    mp.require(len(ends) == 2, "no pair of bulk endpoints")
    if device.is_kernel_driver_active(interface.bInterfaceNumber):  # Linux may take it for a USB disk
        device.detach_kernel_driver(interface.bInterfaceNumber)
    out, into = ends[usb.util.ENDPOINT_OUT], ends[usb.util.ENDPOINT_IN]
    packet = into.wMaxPacketSize

    def receive(length):
        return bytes(into.read(-(-length // packet) * packet, timeout=5000))

    return Rom(lambda data: out.write(data, timeout=5000), receive)


def run(args):
    if args.action == "read":
        mp.require(not args.out.exists(), "%s exists" % args.out)
    rom = open_rom()
    print("identity %s" % rom.identify())
    if args.action == "identify":
        return
    entry = load_program(rom)
    passes = []
    for n in (1, 2):
        passes.append(read_flash(rom, entry,
                                 progress=lambda done, n=n: print("\rpass %d: %3d%%" % (n, 100 * done // FLASH_SIZE), end="", flush=True)))
        print("  sha256 %s" % hashlib.sha256(passes[-1]).hexdigest())
    mp.require(passes[0] == passes[1], "the two passes differ, nothing written")
    args.out.write_bytes(passes[0])
    print("wrote %s, %d bytes" % (args.out, len(passes[0])))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = ap.add_subparsers(dest="action", required=True)
    commands.add_parser("identify")
    commands.add_parser("read").add_argument("out", type=Path)
    try:
        run(ap.parse_args())
    except OSError as error:
        raise SystemExit("error: %s. Power-cycle the module before you try again" % error)


if __name__ == "__main__":
    sys.exit(main())
