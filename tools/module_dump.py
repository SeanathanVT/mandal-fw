#!/usr/bin/env python3
"""Read the Bluetooth module's whole flash over Bluetooth, for a backup.

Needs the `dump` image from tools/module_patch.py running on the module and an
encrypted link from a paired Linux machine whose bluetoothd does not own AVRCP.
Reads everything twice and writes OUT only if both passes match. Never writes to
the module. The dump contains Bluetooth pairing keys: do not publish it.

Usage: module_dump.py AA:BB:CC:DD:EE:FF OUT
"""

import argparse
import hashlib
import socket
import struct
import sys
from pathlib import Path

FLASH_SIZE, CHUNK = 0x200000, 256
AVCTP_PSM = 0x17
AVRCP_PID, BT_SIG = b"\x11\x0e", b"\x00\x19\x58"
ATTEMPTS = 5


def request(label, address, magic=b"MNDL"):
    params = magic + struct.pack(">IB", address, 0)
    return bytes([label << 4]) + AVRCP_PID + b"\x01\x48\x00" + BT_SIG + b"\x20\x00" + struct.pack(">H", len(params)) + params


def chunk_from(reply, label, address):
    """The 256 flash bytes, or None if this is some other message."""
    head = bytes([label << 4 | 2]) + AVRCP_PID + b"\x0c\x48\x00" + BT_SIG + b"\x20\x00" + struct.pack(">HI", 4 + CHUNK, address)
    return reply[len(head):] if reply.startswith(head) and len(reply) == len(head) + CHUNK else None


def chunk_from_link(receive, label, address):
    """Wait for the matching reply, skipping other messages."""
    while True:
        reply = receive()
        if not reply:
            raise SystemExit("error: link closed at address %#x" % address)
        data = chunk_from(reply, label, address)
        if data is not None:
            return data


def read_flash(send, receive, size=FLASH_SIZE, progress=lambda done: None):
    out = bytearray()
    while len(out) < size:
        label = len(out) // CHUNK % 16
        for _ in range(ATTEMPTS):
            send(request(label, len(out)))
            try:
                data = chunk_from_link(receive, label, len(out))
                break
            except TimeoutError:
                continue
        else:
            raise SystemExit("error: no reply for address %#x" % len(out))
        out += data
        progress(len(out))
    return bytes(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("address")
    ap.add_argument("out", type=Path)
    args = ap.parse_args()
    if args.out.exists():
        raise SystemExit("error: %s exists" % args.out)
    passes = []
    with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP) as s:
        s.connect((args.address, AVCTP_PSM))
        s.settimeout(2)
        for n in (1, 2):
            passes.append(read_flash(s.send, lambda: s.recv(1024),
                                     progress=lambda done, n=n: print("\rpass %d: %3d%%" % (n, 100 * done // FLASH_SIZE), end="")))
            print("  sha256 %s" % hashlib.sha256(passes[-1]).hexdigest())
    if passes[0] != passes[1]:
        raise SystemExit("error: the two passes differ, nothing written")
    args.out.write_bytes(passes[0])
    print("wrote %s, %d bytes" % (args.out, len(passes[0])))


if __name__ == "__main__":
    sys.exit(main())
