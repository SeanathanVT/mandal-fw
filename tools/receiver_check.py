#!/usr/bin/env python3
"""Check on a Linux laptop what the player sends to a Bluetooth receiver, step by step with the user.

The laptop acts as the receiver. Needs a paired and connected player with the patched images, the test songs in its
library, and a bluetoothd whose AVRCP plugin is off (docs/module-flash.md, step 5). Never writes to the player's firmware.
The log of all messages goes to work/receiver-<time>.log. It holds song texts, but no addresses, keys or codes.

Usage: receiver_check.py songs DIR                    write the test songs
       receiver_check.py AA:BB:CC:DD:EE:FF [step ...]  steps: services buttons songs volume mute battery reconnect paused
"""

import re
import select
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SIG, PID = b"\x00\x19\x58", b"\x11\x0e"
END, START, POSITION, BATTERY, TRACK, STATUS, NOW, VOLUME = 3, 4, 5, 6, 2, 1, 9, 13
STATES = {0: "stopped", 1: "playing", 2: "paused"}
LEVELS = {0: "normal", 1: "low", 2: "critical", 3: "charging", 4: "full"}
LONG = " 1234567890" * 9
ALBUM = "7 Netbook " + "й" * 60
# Title, artist, album, genre, seconds. One album, so that the player plays them in this order.
SONGS = [
    ("Long title" + LONG, "Long artist" + LONG, ALBUM, "Long genre" + LONG, 15),
    ("Кино " + "日本語" * 20, "Группа " + "ж" * 60, ALBUM, "Рок " + "ю" * 40, 15),
    ("No genre here", "Mandal Test", ALBUM, None, 15),
    ("Long song", "Mandal Test", ALBUM, "Tango", 900),
    ("After reconnect", "Mandal Test", ALBUM, "Tango", 120),
]


FRAME = b"\xff\xfb\x10\xc0" + bytes(100)  # silent MP3, 32 kbit/s, 1,152 samples at 44.1 kHz


def song(number):
    """An MP3 file with an ID3v2.3 tag in UTF-16."""
    title, artist, album, genre, seconds = SONGS[number]
    body = b""
    for name, text in ((b"TIT2", title), (b"TPE1", artist), (b"TALB", album), (b"TCON", genre), (b"TRCK", "%d/%d" % (number + 1, len(SONGS)))):
        if text:
            data = b"\1" + text.encode("utf-16")
            body += name + struct.pack(">IH", len(data), 0) + data
    size = bytes(len(body) >> shift & 127 for shift in (21, 14, 7, 0))
    return b"ID3\3\0\0" + size + body + FRAME * (seconds * 44100 // 1152)


def write_songs(folder):
    """The file names sort in another order than the tracks."""
    folder.mkdir(parents=True)
    for number, name in enumerate("cadbe"):
        (folder / (name + ".mp3")).write_bytes(song(number))
    print("wrote %d songs to %s" % (len(SONGS), folder))


class Skip(Exception):
    pass


def cut(text, size):
    return text.encode()[:size].decode(errors="ignore")


def expected(number):
    title, artist, album, genre, _ = SONGS[number]
    return {1: cut(title, 72), 2: cut(artist, 52), 3: cut(album, 52), 4: str(number + 1), 5: str(len(SONGS)), 6: cut(genre or "Unknown", 40)}


class Receiver:
    def __init__(self, link, log):
        self.link, self.log, self.replies, self.events, self.sets = link, log, {}, [], []
        self.level, self.volume_label, self.round, self.due, self.query, self.values = None, None, False, [], 13, {}
        self.watched = set()

    def write(self, packet):
        self.log.write("%.3f > %s\n" % (time.monotonic(), packet.hex()))
        self.link.send(packet)

    def vendor(self, label, response, ctype, pdu, params):
        self.write(bytes([label << 4 | 2 * response]) + PID + bytes([ctype, 0x48, 0]) + SIG + bytes([pdu, 0]) + struct.pack(">H", len(params)) + params)

    def pump(self, seconds, until=lambda: False, keyboard=False):
        """Serve the player until the time is up or the condition holds. Returns a typed line, if asked to."""
        end = time.monotonic() + seconds
        while not until():
            now = time.monotonic()
            for item in [d for d in self.due if d[0] <= now]:
                self.due.remove(item)
                item[1]()
            if now >= end:
                return None
            wait = min([end] + [d[0] for d in self.due]) - now
            ready, _, _ = select.select([self.link] + [sys.stdin] * keyboard, [], [], max(0, min(wait, 0.2)))
            if self.link in ready:
                packet = self.link.recv(2048)
                if not packet:
                    raise ConnectionError("the player closed the link")
                self.log.write("%.3f < %s\n" % (time.monotonic(), packet.hex()))
                self.handle(packet)
            if keyboard and sys.stdin in ready:
                return sys.stdin.readline().strip()
        return None

    def handle(self, p):
        if len(p) < 6 or p[1:3] != PID:
            return
        label, response, ctype, opcode = p[0] >> 4, p[0] & 2, p[3], p[5]
        if opcode != 0:
            if response:
                self.replies[label, opcode] = (ctype, p[6:])
            else:
                self.write(bytes([p[0] | 2]) + PID + b"\x08" + p[4:])
            return
        pdu, params = p[9], p[13:]
        if not response:
            self.command(label, pdu, params)
        elif pdu == 0x31 and ctype in (13, 15):
            event = params[0]
            self.values[event] = params[1:]
            self.events.append((time.monotonic(), ctype, event, params[1:]))
            if ctype == 13 and event in self.watched:
                self.watch(event)
        else:
            self.replies[label, pdu] = (ctype, params)

    def command(self, label, pdu, params):
        """The player's own requests, answered as a speaker with volume control does."""
        if pdu == 0x50:
            self.level = params[0] & 127
            self.sets.append(self.level)
            self.vendor(label, 1, 9, pdu, bytes([self.level]))
            if self.round and self.level:
                self.due.append((time.monotonic() + 0.1, lambda v=self.level - 1: self.report(v)))
        elif pdu == 0x10:
            self.vendor(label, 1, 12, pdu, b"\x02\x01" + SIG if params == b"\x02" else bytes([3, 1, VOLUME]))
        elif pdu == 0x31 and params[0] == VOLUME:
            self.volume_label = label
            self.vendor(label, 1, 15, pdu, bytes([VOLUME, self.level or 0]))
        else:
            self.vendor(label, 1, 10, pdu, b"\0")

    def report(self, level):
        """The receiver's volume has changed."""
        self.level = level
        if self.volume_label is not None:
            label, self.volume_label = self.volume_label, None
            self.vendor(label, 1, 13, 0x31, bytes([VOLUME, level]))

    def watch(self, event):
        self.watched.add(event)
        self.vendor(event, 0, 3, 0x31, bytes([event]) + struct.pack(">I", 2))

    def ask(self, pdu, params=b""):
        self.query = 14 + (self.query + 1) % 2
        key = (self.query, pdu)
        self.replies.pop(key, None)
        self.vendor(self.query, 0, 1, pdu, params)
        self.pump(3, lambda: key in self.replies)
        return self.replies.get(key, (None, b""))

    def press(self, key):
        self.replies.pop((0, 0x7C), None)
        self.write(b"\0" + PID + bytes([0, 0x48, 0x7C, key, 0]))
        self.pump(3, lambda: (0, 0x7C) in self.replies)
        return self.replies.get((0, 0x7C), (None,))[0]

    def tags(self):
        _, p = self.ask(0x20, bytes(9))
        at, out = 1, {}
        for _ in range(p[0] if p else 0):
            number, _, size = struct.unpack_from(">IHH", p, at)
            out[number] = p[at + 8:at + 8 + size].decode(errors="replace")
            at += 8 + size
        return out

    def status(self):
        """(length, position, state), in milliseconds"""
        ctype, p = self.ask(0x30)
        return struct.unpack(">IIB", p) if ctype == 12 and len(p) == 9 else (0, 0xFFFFFFFF, None)

    def prompt(self, text):
        print("\n>>> " + text + "\n    Then press Enter (s and Enter skips this step). ", end="", flush=True)
        line = None
        while line is None:
            line = self.pump(3600, keyboard=True)
        if line.lower() == "s":
            raise Skip


class Check:
    def __init__(self, address, log):
        self.address, self.log, self.results, self.r, self.early = address, log, [], None, []

    def result(self, name, ok, detail=""):
        self.results.append((name, ok, detail))
        line = "%s  %s%s" % ({True: "PASS", False: "FAIL", None: "SKIP"}[ok], name, ": " + detail if detail else "")
        print("  " + line, flush=True)
        self.log.write(line + "\n")

    def open(self, psm):
        link = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
        link.settimeout(10)
        try:
            link.connect((self.address, psm))
        except OSError:
            link.close()
            raise
        return link

    def bluetoothctl(self, command):
        try:
            done = subprocess.run(["bluetoothctl", command, self.address], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
            return done.returncode == 0
        except subprocess.TimeoutExpired:
            return False

    def attach(self, tries=10):
        for n in range(tries):
            try:
                self.r = Receiver(self.open(0x17), self.log)
                break
            except OSError as error:
                if n == tries - 1:
                    raise SystemExit("error: %s. Is the player connected, and is the AVRCP plugin off?" % error)
                time.sleep(2)
        for event in (STATUS, TRACK, END, START, POSITION, BATTERY, NOW):
            self.r.watch(event)
        self.r.pump(3)

    def announced(self, link, uuid):
        body = struct.pack(">BBBH", 0x35, 3, 0x19, uuid) + b"\x02\x58" + bytes.fromhex("35050a0000ffff") + b"\0"
        link.send(struct.pack(">BHH", 6, 1, len(body)) + body)
        reply = link.recv(4096)
        return reply[:1] == b"\x07" and not reply[7:].startswith((b"\x35\0", b"\x36\0\0"))  # an empty list, with a size of 1 or 2 bytes

    def services(self):
        with self.open(1) as link:
            found = {name: self.announced(link, uuid) for name, uuid in
                     (("audio source", 0x110A), ("phone", 0x111F), ("headset", 0x111E), ("speaker", 0x110B))}
        self.result("Phone features are not announced", found == {"audio source": True, "phone": False, "headset": False, "speaker": False},
                    "announced: " + ", ".join(n for n, yes in found.items() if yes))

    def buttons(self):
        bad = [name for name, key in (("rewind", 0x48), ("fast forward", 0x49), ("mute", 0x43), ("volume up", 0x41), ("volume down", 0x42))
               if self.r.press(key) != 8]
        self.result("Rewind, fast forward, mute and volume are refused", not bad, "not refused: " + ", ".join(bad) if bad else "")

    def first_seconds(self, name):
        """Positions of a song that has just started: 0, 4 and 0 again was the fault."""
        seen, end = list(self.early), time.monotonic() + 2
        while time.monotonic() < end:
            _, position, state = self.r.status()
            if position != 0xFFFFFFFF:
                seen.append(position)
            self.r.pump(0.05)
        seen += [struct.unpack(">I", v)[0] for at, _, event, v in self.r.events if event == POSITION and at > end - 2.5]
        seen = [p for p in seen if p != 0xFFFFFFFF]
        self.result(name, bool(seen) and max(seen) < 3000, "highest position in the first 2 seconds: %.1f s" % (max(seen) / 1000) if seen else "no position")

    def wait_for_song(self, number, seconds):
        self.r.pump(seconds, lambda: any(c == 13 and e == TRACK for _, c, e, _ in self.r.events))
        self.r.pump(0.3)
        changes = [(at, event) for at, ctype, event, _ in self.r.events if ctype == 13]
        order = [event for _, event in changes if event in (END, TRACK, START, NOW)]
        began = next((at for at, event in changes if event == TRACK), time.monotonic())
        self.early = [struct.unpack(">I", v)[0] for at, _, event, v in self.r.events if event == POSITION and at >= began]
        self.r.events.clear()
        tags = self.r.tags()
        want = expected(number)
        wrong = ["%d is %r, not %r" % (k, tags.get(k), v) for k, v in want.items() if tags.get(k) != v]
        return order, wrong, tags

    def songs(self):
        self.r.prompt("Stop or pause the music. Turn shuffle off and repeat to all.")
        self.r.events.clear()
        print("\n>>> Albums, '7 Netbook...': play the first song, 'Long title'. Then do not touch the player for a minute.\n    The test goes on by itself when the song starts.")
        names = ["Long names", "Long names with other alphabets", "Song without a genre shows Unknown", "Song number 4 follows"]
        for number, name in enumerate(names):
            order, wrong, tags = self.wait_for_song(number, 300 if not number else 40)
            self.result(name, not wrong, "; ".join(wrong))
            if number == 0:
                if not tags.get(1, "").startswith("Long title"):
                    raise SystemExit("error: that was not the song 'Long title'. Start again.")
                self.first_seconds("First song starts at 0")
            elif number in (1, 2):
                last = order[-4:]
                self.result("Notices at the end of a song", last == [END, TRACK, START, NOW], "order %s" % order)
        self.r.pump(1)
        self.r.events.clear()
        self.r.pump(9)
        at = [(t, struct.unpack(">I", v)[0]) for t, ctype, event, v in self.r.events if event == POSITION and ctype == 13]
        state = self.r.status()[2]
        told = self.r.values.get(STATUS, b"\xff")[0]
        self.result("A song that plays is reported as playing", state == told == 1, "answer: %s, notice: %s" % (STATES.get(state, state), STATES.get(told, told)))
        steps = [(b[0] - a[0], (b[1] - a[1]) / 1000) for a, b in zip(at, at[1:])]
        self.result("Progress display", len(at) >= 3 and all(1.4 < t < 3 and abs(t - p) < 0.6 for t, p in steps),
                    "%d updates, positions %s s" % (len(at), " ".join("%.1f" % (p / 1000) for _, p in at)))

    def playing(self):
        if self.r.status()[2] != 1:
            print("\n    The player reports: %s" % STATES.get(self.r.status()[2]))
            self.r.prompt("Play 'Long song' from the '7 Netbook...' album.")
            self.r.pump(1)

    def volume(self):
        """Report each level one lower, as a car does with 74 and 73."""
        self.playing()
        self.r.round = True
        self.r.report(64)
        self.r.pump(1.5)
        try:
            for name in ("down", "up"):
                self.r.sets.clear()
                self.r.prompt("Press volume %s on the player 6 times, about one press a second." % name)
                self.r.pump(1)
                got = list(self.r.sets)
                rising = all((b > a) == (name == "up") and a != b for a, b in zip(got, got[1:]))
                self.result("Volume %s: every press counts" % name, len(got) == 6 and rising, "%d of 6 arrived: %s" % (len(got), got))
        finally:
            self.r.round = False

    def mute(self):
        if self.r.volume_label is None or not self.r.level:
            self.result("Muting the receiver", None, "the player did not ask for the volume")
            return
        before = self.r.level
        self.r.sets.clear()
        self.r.report(0)
        self.r.pump(6)
        self.result("A muted receiver stays muted", not self.r.sets, "the player sent %s" % self.r.sets if self.r.sets else "")
        self.r.report(before)
        self.r.pump(1)

    def battery(self):
        self.playing()

        def level():
            return self.r.values.get(BATTERY, b"\xff")[0]

        for text, want, name in (("Unplug the player, also from this laptop.", (0, 1, 2), "Battery: not plugged in"),
                                 ("Plug the player into a WALL charger, not into a computer.", (3, 4), "Battery: charger plugged in"),
                                 ("Unplug the charger again.", (0, 1, 2), "Battery: charger unplugged")):
            before = level()
            self.r.prompt(text)
            self.r.pump(60, lambda want=want: level() in want)
            self.result(name, level() in want, "%s, before that %s" % (LEVELS.get(level(), level()), LEVELS.get(before, before)))
            if self.r.status()[2] != 1:
                print("    (the player is not playing, and it reports the battery only while it plays)")

    def reconnect(self):
        self.playing()
        self.r.pump(10)
        _, before, _ = self.r.status()
        began = time.monotonic()
        print("\n>>> Do not touch the player. Disconnecting for 30 seconds.")
        self.r.link.close()
        self.bluetoothctl("disconnect")
        time.sleep(30)
        if not self.bluetoothctl("connect"):
            input("\n>>> Connect to this laptop from the player. Then press Enter. ")
        self.attach()
        self.r.pump(2)
        _, after, state = self.r.status()
        gone = (time.monotonic() - began) * 1000
        limit = before + gone + 3000 if state == 1 else before + 4000
        self.result("A song that was cut off keeps its place", state is not None and before - 3000 <= after <= limit,
                    "%.0f s before, %.0f s and %s after %.0f s" % (before / 1000, after / 1000, STATES.get(state, state), gone / 1000))
        self.r.events.clear()
        print("\n>>> On the player, play 'After reconnect' from the '7 Netbook...' album. The test goes on by itself when it starts.")
        _, wrong, _ = self.wait_for_song(4, 300)
        self.first_seconds("First song after a reconnect starts at 0")
        self.result("Tags after a reconnect", not wrong, "; ".join(wrong))

    def paused(self):
        print("\n>>> The laptop refuses the player for a moment, so that it cannot connect too early.")
        if self.r:
            self.r.link.close()
        self.bluetoothctl("block")
        try:
            line = input(">>> Turn the player off and on. Play 'Long song' without Bluetooth for about 15 seconds, then pause it.\n"
                         "    The player cannot connect until you press Enter. Then the laptop connects by itself.\n"
                         "    Then press Enter (s and Enter skips this step). ")
        finally:
            self.bluetoothctl("unblock")
        if line.strip().lower() == "s":
            raise Skip
        if not self.bluetoothctl("connect"):
            input("\n>>> Connect to this laptop from the player, and leave the song paused. Then press Enter. ")
        self.attach()
        length, position, state = self.r.status()
        tags = self.r.tags()
        good = state == 2 and tags.get(1) == SONGS[3][0] and 3000 < position < 120000
        self.result("Connecting while paused, after a restart", good, "%s at %.0f s, title %r" % (STATES.get(state, state), position / 1000, tags.get(1)))


STEPS = ("services", "buttons", "songs", "volume", "mute", "battery", "reconnect", "paused")


def run(check, steps):
    try:
        if steps != ["paused"]:
            check.attach()
        for step in steps:
            print("\n=== " + step)
            try:
                getattr(check, step)()
            except Skip:
                check.result(step, None, "skipped")
            except (ConnectionError, TimeoutError) as error:
                check.result(step, False, "link lost: %s" % error)
                check.attach()
    finally:
        print("\n===== Results")
        for name, ok, detail in check.results:
            print("%s  %s%s" % ({True: "PASS", False: "FAIL", None: "SKIP"}[ok], name, "  (%s)" % detail if detail and not ok else ""))
        print("The full log is in %s" % check.log.name)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "songs":
        return write_songs(Path(sys.argv[2]))
    if len(sys.argv) < 2 or not re.fullmatch("([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", sys.argv[1]) or set(sys.argv[2:]) - set(STEPS):
        raise SystemExit(__doc__)
    (ROOT / "work").mkdir(exist_ok=True)
    with open(ROOT / "work" / time.strftime("receiver-%H%M%S.log"), "x") as log:
        run(Check(sys.argv[1], log), sys.argv[2:] or list(STEPS))


if __name__ == "__main__":
    sys.exit(main())
