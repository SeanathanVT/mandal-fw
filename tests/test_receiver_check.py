"""Run the laptop's receiver check against the patched module and playback engine in the emulators, in simulated time.

Needs what test_module_avrcp.py and test_player_tags.py need; skipped without it.
"""

import contextlib
import io
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import module_patch as mp
import receiver_check as rc
import test_module_avrcp as module
import test_player_tags as player

READY = module.READY and player.READY
FAULTS = {
    "phone": "Phone features are not announced",
    "buttons": "Rewind, fast forward, mute and volume are refused",
    "cut texts": "Long names",
    "stored time": "First song starts at 0",
    "volume steps": "Volume down: every press counts",
    "unmute": "A muted receiver stays muted",
    "battery": "Battery: charger plugged in",
}


def setUpModule():
    global IMAGE, SYMBOLS, SONGS
    if READY:
        player.setUpModule()
        _, IMAGE, SYMBOLS = mp.build(*module.stock_and_matrix(), "avrcp", 0x70701)
        SONGS = [engine_texts(number) for number in range(len(rc.SONGS))]


def engine_texts(number):
    """Title, artist, album, genre, track and number of tracks as the playback engine sends them."""
    engine = player.Engine(player.PATCHED_APPS)
    engine.connect()
    return engine.start(rc.song(number))[0][2]


class ServiceSearch:
    """The module's own service records."""

    def __init__(self, faults):
        self.m, self.faults = module.Module(IMAGE), faults
        self.m.stubs.update({0xBF075DD4: 0, 0xBF0455D8: 0})

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def send(self, packet):
        uuid = struct.unpack(">H", packet[8:10])[0]
        if "phone" in self.faults and uuid == 0x111F:
            uuid = 0x110A
        records = self.m.service_record(uuid, 672, register=0xBF06F590)
        self.reply = b"\7\0\1" + struct.pack(">HH", len(records) + 3, len(records)) + records + b"\0"

    def recv(self, _):
        return self.reply


class Player:
    """The module in the emulator, a user who does as told, and the time for both sides."""

    def __init__(self, faults=()):
        self.faults, self.now, self.jobs, self.inbox, self.level, self.battery = faults, 0.0, [], [], 60, 4
        self.m = module.Module(IMAGE)
        self.m.symbols = SYMBOLS
        self.sessions, self.session, self.song = 0, None, None
        self.callbacks()

    def callbacks(self):
        for address, data in ((0xBFC28718, b"\1"), (0xBFC7E700, module.p32(0xBFC7E301) * 7), (0xBFC27624, module.p32(0xBFC7E700))):
            self.m.write(address, data)

    # The time and select modules for the script.
    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.select([], [], [], seconds)

    def select(self, read, _write, _error, seconds):
        end = self.now + seconds
        while True:
            for job in sorted((j for j in self.jobs if j[0] <= self.now), key=lambda j: j[0]):
                self.jobs.remove(job)
                job[1]()
            self.forward(self.m.wait(0))
            if self.inbox and read:
                return [read[0]], [], []
            if self.now >= end:
                return [], [], []
            step = min(0.01, end - self.now)
            self.now += step
            self.m.now = int(self.now * 1000)
            self.forward(self.m.wait(10))

    def after(self, seconds, job):
        self.jobs.append((self.now + seconds, job))

    # The connection.
    def open(self, psm):
        if psm == 1:
            return ServiceSearch(self.faults)
        self.sessions += 1
        self.session = module.SESSION + 0x400 * (self.sessions % 2)
        self.m.write(self.session, bytes(256))
        self.inbox.clear()
        self.after(0.1, lambda: self.command(0, 0x50, bytes([self.level])))
        self.after(0.3, lambda: self.command(3, 0x31, b"\x0d" + bytes(4)))
        self.after(1.9, lambda session=self.session: self.stream(session))
        return self

    def stream(self, session):
        """The module opens its audio stream after connecting, whether or not a song plays."""
        if session == self.session:
            self.forward(self.m.play_state(7, session))

    def close(self):
        """The firmware's disconnect handler."""
        with mock.patch.object(self.m, "stubs", {0xBFC7E300: 0, 0xBF077870: 0}):
            self.m.call(self.m.word(mp.DISCONNECTED_PTR) & ~1, self.session)
        self.session = None

    def deliver(self, packet):
        if self.session:
            self.inbox.append(packet)

    def recv(self, _):
        return self.inbox.pop(0)

    def forward(self, replies):
        for label, ctype, pdu, params in replies:
            self.deliver(self.packet(label << 4 | 2, ctype, pdu, params))

    def command(self, ctype, pdu, params):
        self.deliver(self.packet(0x70, ctype, pdu, params))

    @staticmethod
    def packet(first, ctype, pdu, params):
        return bytes([first]) + rc.PID + bytes([ctype, 0x48, 0]) + rc.SIG + bytes([pdu, 0]) + struct.pack(">H", len(params)) + params

    def send(self, packet):
        if packet[0] & 2:
            self.answered(packet)
        elif packet[5] == 0x7C:
            state = self.m.read(self.session, 256)
            (reply,), _ = self.m.receive(packet[3:], self.session)
            self.m.write(self.session, state)
            self.callbacks()
            accepted = "buttons" in self.faults and packet[6] == 0x49
            self.deliver(bytes([packet[0] | 2]) + reply[1:3] + (b"\x09" if accepted else reply[3:4]) + reply[4:])
        else:
            state = self.m.read(self.session + 148, 1)
            with mock.patch.object(self.m, "write", self.keep_state(state)):
                for reply in self.m.frame(packet[3:], packet[0] >> 4, self.session):
                    self.deliver(reply)

    def keep_state(self, state):
        """frame() clears the session; the firmware keeps the play state in it."""
        write, session = self.m.write, self.session

        def keep(address, data):
            write(address, data)
            if address == session and len(data) == 256:
                write(session + 148, state)

        return keep

    def answered(self, packet):
        if packet[9] != 0x31:
            return
        level = packet[14]
        if packet[3] == 13:
            self.after(0.02, lambda: self.command(3, 0x31, b"\x0d" + bytes(4)))
            if not level and "unmute" in self.faults:
                self.after(0.1, lambda old=self.level: self.press(old))
        self.level = level

    # The user.
    def press(self, change):
        self.level += change
        self.command(0, 0x50, bytes([self.level]))

    def report(self, paused=False):
        self.m.settings(paused=paused, battery=self.battery)

    def play(self, number, connected=True):
        *texts, track, tracks = SONGS[number]
        title, artist, album, genre = (t.encode() for t in texts)
        if "cut texts" in self.faults:
            title = title[:60]
        self.m.track(title, album, genre.ljust(50, b"\0") + bytes([track, tracks]), artist, rc.SONGS[number][4])
        self.report()
        self.m.seconds(4 if "stored time" in self.faults else 0)
        self.jobs = [j for j in self.jobs if len(j) == 2]
        # The sound of the connection started before the laptop opened its AVRCP channel.
        self.forward(self.m.play_state(7, module.SESSION + 0x1000))
        if number < 3:
            self.jobs.append((self.now + rc.SONGS[number][4], lambda: self.play(number + 1), "end of song"))

    def pause(self):
        self.report(paused=True)
        self.forward(self.m.play_state(9, module.SESSION + 0x1000))

    def charger(self, plugged):
        self.battery = 0 if "battery" in self.faults else 3 * plugged
        self.report()

    def told(self, text):
        """What the user does before pressing Enter."""
        if "Stop or pause" in text:
            self.after(2, lambda: self.play(0))
        elif "Press volume" in text:
            for i in range(6):
                if i != 3 or "volume steps" not in self.faults:
                    self.after(1 + i, lambda: self.press(-4 if "down" in text else 4))
            self.after(8, lambda: None)
        elif text.startswith(("Plug", "Unplug")):
            self.after(3, lambda: self.charger(text.startswith("Plug")))
        elif "Turn the player off" in text:
            self.play(3)
            self.sleep(15)
            self.pause()
        else:
            raise AssertionError("unexpected question: " + text)
        return ""


def check(faults=(), steps=rc.STEPS):
    """{name of the check: passed}"""
    user = Player(faults)

    class Receiver(rc.Receiver):
        def prompt(self, text):
            user.told(text)
            self.pump(9 if "Press" in text else 0.5)

    class Check(rc.Check):
        def open(self, psm):
            return user.open(psm)

        def bluetoothctl(self, command):
            return True

        def wait_for_song(self, number, seconds):
            if number == 4:
                user.after(1, lambda: user.play(4))
            return super().wait_for_song(number, seconds)

    with tempfile.TemporaryFile("w") as log, contextlib.redirect_stdout(io.StringIO()) as out, \
            mock.patch.multiple(rc, time=user, select=user, Receiver=Receiver, input=user.told, create=True):
        log = mock.Mock(write=log.write)
        log.name = "log"
        test = Check("", log)
        rc.run(test, list(steps))
    return {name: ok for name, ok, _ in test.results}, out.getvalue()


@unittest.skipUnless(READY, "needs firmware/ inputs, both toolchains and unicorn")
class TestReceiverCheck(unittest.TestCase):
    def test_the_engine_sends_the_expected_texts(self):
        for number, (title, artist, album, genre, track, tracks) in enumerate(SONGS):
            self.assertEqual({1: title, 2: artist, 3: album, 4: str(track), 5: str(tracks), 6: genre}, rc.expected(number))

    def test_the_player_lists_one_album(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            rc.write_songs(Path(tmp) / "songs")
            files = [(p.stem, "MP3", p.read_bytes()) for p in sorted((Path(tmp) / "songs").iterdir())]
        library = player.Player("playlist.ap", player.PATCHED_APPS["playlist.ap"])
        library.scan(files)
        order, groups = library.lists["album"]
        self.assertEqual(len(set(groups)), 1)
        self.assertEqual([files[i][0] for i in order], list("cadbe"))

    def test_patched_images_pass(self):
        results, out = check()
        self.assertEqual([name for name, ok in results.items() if not ok], [], out)
        self.assertEqual(len(results), 20, out)


@unittest.skipUnless(READY, "needs firmware/ inputs, both toolchains and unicorn")
class TestFaults(unittest.TestCase):
    def test_each_fault_is_found(self):
        results, out = check(tuple(FAULTS))
        for fault, name in FAULTS.items():
            with self.subTest(fault):
                self.assertIs(results[name], False, out)


class TestSongs(unittest.TestCase):
    def test_songs_are_written_once(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            folder = Path(tmp) / "songs"
            with mock.patch.object(sys, "argv", ["receiver_check.py", "songs", str(folder)]):
                rc.main()
                self.assertEqual(sorted(p.name for p in folder.iterdir()), ["a.mp3", "b.mp3", "c.mp3", "d.mp3", "e.mp3"])
                with self.assertRaises(FileExistsError):
                    rc.main()


class TestLog(unittest.TestCase):
    def test_the_log_goes_to_work(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(rc, "ROOT", Path(tmp)), mock.patch.object(rc, "run") as run, \
                mock.patch.object(sys, "argv", ["receiver_check.py", "00:00:00:00:00:01", "services"]):
            rc.main()
            (log,) = Path(tmp).glob("work/receiver-*.log")
            self.assertEqual((Path(run.call_args[0][0].log.name), run.call_args[0][1]), (log, ["services"]))


if __name__ == "__main__":
    unittest.main()
