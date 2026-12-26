#!/usr/bin/env python3
"""Read the Bluetooth module's flash or boot ROM through its debug shell.

Needs the case open and a USB serial adapter on the module's UART0 pads:
docs/research/module-recovery.md. `listen` opens the port read-only and sends
nothing. `read` sends only the shell's flash read or memory display command. It
reads everything twice and writes OUT only if both passes match. A flash dump
contains Bluetooth pairing keys: do not publish it.

Usage: module_shell.py listen PORT
       module_shell.py read PORT OUT [--region {flash,rom}] [--size BYTES]
"""

import argparse
import hashlib
import os
import re
import select
import sys
import termios
import time
from pathlib import Path

CHUNK = 1024
ATTEMPTS = 5
TIMEOUT = 0.5
# (command, first address, size)
REGIONS = {
    "flash": ("kernel flash xspi_nor read %x %x", 0, 0x200000),
    "rom": ("kernel mdb %x %x", 0xBFC00000, 0x10000),
}
# The shell prints its prompt after it takes a command, in front of the first data line.
LINE = re.compile(rb"(?:shell> )?([0-9a-f]{8}):((?: [0-9a-f]{2}){16}) {4}")


class Port:
    """A raw 3,000,000 baud serial port."""

    def __init__(self, path, flags):
        self.fd = os.open(path, flags | os.O_NOCTTY)
        speed = termios.B3000000
        settings = [0, 0, termios.CS8 | termios.CREAD | termios.CLOCAL, 0, speed, speed, termios.tcgetattr(self.fd)[6]]
        settings[6][termios.VMIN], settings[6][termios.VTIME] = 1, 0
        termios.tcsetattr(self.fd, termios.TCSAFLUSH, settings)

    def send(self, line):
        """Type one line. The pause gives the module time to take each character."""
        for byte in line.encode() + b"\r":
            os.write(self.fd, bytes([byte]))
            time.sleep(0.001)

    def receive(self, timeout=None):
        """The next bytes, or b"" after a timeout."""
        if not select.select([self.fd], [], [], timeout)[0]:
            return b""
        data = os.read(self.fd, 4096)
        if not data:
            raise SystemExit("error: the serial port closed")
        return data


def read_chunk(port, command, address):
    """CHUNK bytes from an address, or None if a line is missing or damaged."""
    port.send(command % (address, CHUNK))
    lines, text = {}, b""
    wanted = range(address, address + CHUNK, 16)
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        text += port.receive(TIMEOUT)
        *complete, text = text.split(b"\n")
        for line in complete:
            match = LINE.match(line)
            if match:
                lines[int(match[1], 16)] = bytes.fromhex(match[2].decode())
        if all(at in lines for at in wanted):
            return b"".join(lines[at] for at in wanted)
    return None


def read_region(port, region, size, progress=lambda done: None):
    command, start, _ = REGIONS[region]
    out = bytearray()
    while len(out) < size:
        for _ in range(ATTEMPTS):
            data = read_chunk(port, command, start + len(out))
            if data is not None:
                break
        else:
            raise SystemExit("error: no complete reply for address %#x" % (start + len(out)))
        out += data
        progress(len(out))
    return bytes(out)


def run(args):
    if args.action == "listen":
        port = Port(args.port, os.O_RDONLY)
        try:
            while True:
                sys.stdout.buffer.write(port.receive())
                sys.stdout.buffer.flush()
        except KeyboardInterrupt:
            return
    limit = REGIONS[args.region][2]
    size = limit if args.size is None else args.size
    if not 0 < size <= limit or size % CHUNK:
        raise SystemExit("error: --size must be a multiple of %d, up to %#x" % (CHUNK, limit))
    if args.out.exists():
        raise SystemExit("error: %s exists" % args.out)
    port = Port(args.port, os.O_RDWR)
    port.send("")
    passes = []
    for n in (1, 2):
        passes.append(read_region(port, args.region, size,
                                  lambda done, n=n: print("\rpass %d: %3d%%" % (n, 100 * done // size), end="", flush=True)))
        print("  sha256 %s" % hashlib.sha256(passes[-1]).hexdigest())
    if passes[0] != passes[1]:
        raise SystemExit("error: the two passes differ, nothing written")
    args.out.write_bytes(passes[0])
    print("wrote %s, %d bytes" % (args.out, size))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = ap.add_subparsers(dest="action", required=True)
    commands.add_parser("listen").add_argument("port")
    read = commands.add_parser("read")
    read.add_argument("port")
    read.add_argument("out", type=Path)
    read.add_argument("--region", choices=REGIONS, default="flash")
    read.add_argument("--size", type=lambda s: int(s, 0), help="default: the whole region")
    try:
        run(ap.parse_args())
    except (OSError, termios.error) as error:
        raise SystemExit("error: %s" % error)


if __name__ == "__main__":
    sys.exit(main())
