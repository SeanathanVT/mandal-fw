#!/usr/bin/env python3
"""Read the log of the `avrcp-debug` module image over Bluetooth and save it as text.

Needs the `avrcp-debug` image (tools/module_patch.py avrcp --debug) running on the module, and the
same kind of link as tools/module_dump.py. Never writes to the module. The log is
lost when the module restarts. It holds no song text, addresses, keys or codes.

Usage: module_trace.py AA:BB:CC:DD:EE:FF OUT
"""

import argparse
import socket
import struct
import sys
from pathlib import Path

import module_dump

MAGIC, ENTRIES, ENTRY = b"MNDT", 96, struct.Struct("<IBB10s")
KINDS = ("receiver asks", "receiver answers", "module sends", "player reads volume", "player sets volume",
         "volume to player", "new song tags", "play state", "pairing", "browsing")
OUT, PAIRING, BROWSING = 2, 8, 9
STEPS = {3: "connection", 5: "disconnected, reason 0x%02x", 6: "authentication", 8: "encryption", 0x16: "PIN wanted",
         0x17: "stored key wanted", 0x18: "new key, type %d", 0x31: "asked what the player can do", 0x33: "code to compare",
         0x36: "pairing ended", 0x3B: "code to type on the receiver", 0xF0: "player says no", 0xF1: "player says yes",
         0xF2: "player can ask"}
ABILITIES = {0: "display", 1: "display and yes/no", 2: "keyboard", 3: "nothing"}
TYPES = {0: "CONTROL", 1: "STATUS", 3: "NOTIFY", 8: "NOT IMPLEMENTED", 9: "ACCEPTED", 10: "REJECTED", 12: "STABLE",
         13: "CHANGED", 15: "INTERIM"}
PDUS = {0x10: "GetCapabilities", 0x11: "ListPlayerApplicationSettingAttributes", 0x12: "ListPlayerApplicationSettingValues",
        0x13: "GetCurrentPlayerApplicationSettingValue", 0x14: "SetPlayerApplicationSettingValue",
        0x17: "InformDisplayableCharacterSet", 0x18: "InformBatteryStatus", 0x20: "GetElementAttributes", 0x30: "GetPlayStatus",
        0x31: "RegisterNotification", 0x40: "RequestContinuingResponse", 0x41: "AbortContinuingResponse", 0x50: "SetAbsoluteVolume",
        0x60: "SetAddressedPlayer"}
BROWSING_STEPS = {0: "receiver wants the channel", 2: "opened", 3: "closed"}
BROWSING_PDUS = {0x70: "SetBrowsedPlayer", 0x71: "GetFolderItems", 0x72: "ChangePath", 0x73: "GetItemAttributes",
                 0x75: "GetTotalNumberOfItems", 0x80: "Search", 0xA0: "GeneralReject"}
EVENTS = {1: "playback status", 2: "track", 3: "track end", 4: "track start", 5: "position", 6: "battery", 7: "system status",
          8: "settings", 9: "now playing", 10: "available players", 11: "addressed player", 13: "volume"}


def page_from(reply, label, first):
    """(module clock, entry count, entries), or None if this is some other message."""
    head = bytes([label << 4 | 2]) + module_dump.AVRCP_PID + b"\x0c\x48\x00" + module_dump.BT_SIG + b"\x20\x00"
    if not reply.startswith(head) or len(reply) < 25 or struct.unpack_from(">HI", reply, 11) != (len(reply) - 13, first):
        return None
    if (len(reply) - 25) % ENTRY.size:
        return None
    return *struct.unpack_from(">II", reply, 17), list(ENTRY.iter_unpack(reply[25:]))


def read_page(send, receive, label, first):
    for _ in range(module_dump.ATTEMPTS):
        send(module_dump.request(label, first, MAGIC))
        try:
            while reply := receive():
                if page := page_from(reply, label, first):
                    return page
            raise SystemExit("error: link closed")
        except TimeoutError:
            continue
    raise SystemExit("error: no reply, is the avrcp-debug image running?")


def read_log(send, receive):
    """(module clock, {entry number: entry}). Entries added while reading are left out."""
    now, end, _ = read_page(send, receive, 0, 0xFFFFFFFF)
    at, total, log = max(0, end - ENTRIES), end, {}
    while at < end:
        _, total, entries = read_page(send, receive, at % 16, at)
        if not entries:
            raise SystemExit("error: the log was cleared while reading")
        log.update(enumerate(entries[:end - at], at))
        at += len(entries)
    return now, {n: e for n, e in log.items() if n >= total - ENTRIES}


def describe_step(data):
    code, value = data[:2]
    if code == 0x32:
        return "receiver can: %s, wants %d" % (ABILITIES.get(value, value), data[3])
    text = STEPS.get(code, "event %#x" % code)
    if "%" in text:
        return text % value
    if code in (3, 6, 8, 0x36):
        return text + (", error 0x%02x" % value if value else ", ok")
    return text


def describe_browsing(data):
    step, first = data[:2]
    if step == 1:
        return "channel mode %d %s" % (data[2], "refused" if first else "agreed") + ("" if data[3] else " on another channel")
    if step in BROWSING_STEPS:
        return BROWSING_STEPS[step]
    text = "%s %s" % ("receiver asks" if step == 4 else "module sends", BROWSING_PDUS.get(first, "PDU %#x" % first))
    return text if step == 4 else text + ", status %d" % data[4]


def describe(kind, data):
    if kind == BROWSING:
        return describe_browsing(data)
    if kind == PAIRING:
        return describe_step(data)
    if kind > OUT:
        value = {3: "%d" % data[0], 4: "%d, result %d" % (data[0], data[1]), 5: "%d" % data[0], 7: "%d" % data[0]}
        return value.get(kind, "")
    ctype, pdu = data[:2]
    text = "%s %s" % (PDUS.get(pdu, "PDU %#x" % pdu), TYPES.get(ctype, "type %d" % ctype))
    if ctype == 10:
        return text + ", error %d" % data[2]
    if pdu == 0x20:
        if ctype < 8:
            return text + ", attributes %s" % (" ".join(map(str, data[3:3 + min(data[2], 7)])) or "all")
        return text + ", %d attributes, %d bytes" % (data[2], data[3] << 8 | data[4])
    if pdu == 0x31:
        text += ", " + EVENTS.get(data[2], "event %d" % data[2])
    return text


def render(now, log):
    lines = ["module clock at read-out: %.3f s, %d entries" % (now / 1000, len(log))]
    for n, (ms, kind, count, data) in sorted(log.items()):
        name = KINDS[kind] if kind < len(KINDS) else "kind %d" % kind
        lines.append(("%4d %10.3f  %-19s  %s  %s%s" % (n, ms / 1000, name, data.hex(), describe(kind, data),
                                                      "  (%d times)" % count if count > 1 else "")).rstrip())
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("address")
    ap.add_argument("out", type=Path)
    args = ap.parse_args()
    if args.out.exists():
        raise SystemExit("error: %s exists" % args.out)
    with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP) as s:
        s.connect((args.address, module_dump.AVCTP_PSM))
        s.settimeout(2)
        text = render(*read_log(s.send, lambda: s.recv(1024)))
    args.out.write_text(text)
    print(text + "wrote %s" % args.out)


if __name__ == "__main__":
    sys.exit(main())
