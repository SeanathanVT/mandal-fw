"""Run one script of tools/ so that closing the terminal cannot interrupt it."""

import codecs
import fcntl
import os
import signal
import subprocess
import sys
import time
from datetime import datetime

from mandal import ROOT, device, store

import adfu_flash

TOOLS = ROOT / "tools"
WAIT = 2  # seconds


def log_path(name):
    folder = store.data_dir() / "logs"
    folder.mkdir(exist_ok=True)
    return folder / ("%s-%s.log" % (datetime.now().strftime("%Y-%m-%dT%H-%M-%S-%f"), name))


def lock(wait=None):
    """The open lock file, or None if another command still holds the lock.

    It waits a moment, because `mandal status` takes the lock for an instant to test it.
    """
    f = open(store.data_dir() / "lock", "w")
    end = time.monotonic() + (WAIT if wait is None else wait)
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except BlockingIOError:
            if time.monotonic() >= end:
                f.close()
                return None
            time.sleep(0.05)


def run(script, args, log, held):
    """Run the script, show its log as it grows, return its exit code. `held` is the lock."""
    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
    if script.startswith("adfu_"):
        env["ACTIONS_DUMP_DIR"] = str(device.dump_dir())
    with open(log, "wb") as out, open(log, "rb") as shown:
        # its own session and a file instead of a pipe: nothing that happens to this process reaches it,
        # and it keeps the lock for as long as it runs
        child = subprocess.Popen([sys.executable, str(TOOLS / script), *args], env=env, stdin=subprocess.DEVNULL,
                                 stdout=out, stderr=subprocess.STDOUT, start_new_session=True, pass_fds=(held.fileno(),))
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while True:
            try:
                ended = child.poll() is not None
                print(decoder.decode(shown.read()), end="", flush=True)
                if ended:
                    print()  # sets the script's output apart from what follows
                    return child.returncode
                time.sleep(0.1)
            except KeyboardInterrupt:
                child.send_signal(signal.SIGINT)  # adfu_flash.py ignores it once it writes


def outcome(log):
    """How a run of adfu_flash.py ended: "done", "not written" or "unfinished".

    "not written" needs the tool's own word for it. A crash of the computer can lose the end of the log.
    """
    text = log.read_text("utf-8", "replace") if log.exists() else ""
    if any(line.startswith("DONE.") for line in text.splitlines()):
        return "done"
    return "not written" if adfu_flash.NOT_WRITTEN in text else "unfinished"
