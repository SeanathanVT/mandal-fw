"""Back up, patch and restore an AGPTEK M3PL.

First install: fetch, backup, build, flash. Before each backup, flash or undo, switch the
player off, unplug it, switch it on and connect it again.
"""

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from mandal import ROOT, device, job, store, version

import repack

STOCK = ROOT / "firmware" / "m3pl-20250704.fw"
BEFORE_WRITING = """This writes the player's firmware.
- The settings are reset, and the Bluetooth pairings are removed. Your music stays.
- Charge the player fully, and use a computer that will not go to sleep.
- Do not unplug the player or switch it off until you see DONE.
"""
BEFORE_RETRY = """This writes the image of the interrupted write again.
Connect the same player. All players look the same over USB, and a retry cannot check which one it is.
"""


def need(ok, message):
    if not ok:
        raise SystemExit("error: " + message)


def need_stock():
    need(STOCK.exists(), "the stock firmware is missing. Run: mandal fetch")


def need_file(entry, command):
    """The path of a recorded file, if it is still the same file."""
    need(entry, "nothing to write yet. Run: " + command)
    path = Path(entry["path"])
    need(path.exists() and repack.sha256(path.read_bytes()) == entry["sha256"], "%s is missing or has changed. Run: %s" % (path, command))
    return path


def retry_command(pending):
    return "mandal %s --retry session" % pending["action"]


def unfinished(pending):
    return ("The last write did not finish. Leave the player plugged in and switched on, and run: %s\n"
            "Use the same player. Do not connect another one until this is done.\n"
            "Only if it was already unplugged or switched off, use --retry restart instead." % retry_command(pending))


def settled(state):
    """The record with the result of the last write. Its command may have been closed before it could note that."""
    pending = state.get("pending")
    outcome = job.outcome(Path(pending["log"])) if pending else "unfinished"
    if outcome == "unfinished":
        return state
    state = {key: value for key, value in state.items() if key != "pending"}
    if outcome == "done":
        ended = datetime.fromtimestamp(Path(pending["log"]).stat().st_mtime).isoformat(timespec="seconds")
        state["installed"] = {"version": pending["version"], "sha256": pending["sha256"], "date": ended}
    return state


def fetch(args):
    return subprocess.run(["bash", str(ROOT / "tools" / "fetch_firmware.sh")]).returncode


def backup(args):
    need_stock()
    path = args.use
    if not path:
        pending = store.load().get("pending")
        if pending:
            raise SystemExit("error: " + unfinished(pending))
        device.enter_recovery()
        log = job.log_path("backup")
        code = job.run("adfu_dryrun.py", [str(STOCK), str(store.data_dir() / "sessions")], log, args.lock)
        found = re.search(r"^full logical backup: (.+)  sha256 [0-9a-f]{64}$", log.read_text("utf-8"), re.M)
        need(code == 0 and found, "the backup failed. Nothing was written to the player. Log: %s" % log)
        path = found[1]
    kept = store.add_backup(path, STOCK)
    print("Backup kept: %s" % kept["path"])
    return 0


def build(args):
    need_stock()
    number = args.version or version()
    state = store.load()
    lfi = need_file(state.get("backup"), "mandal backup")
    log = job.log_path("build")
    out = store.data_dir() / "builds" / log.stem
    code = job.run("player_patch.py", [str(STOCK), str(out), "--from-device", str(lfi), "--version", number], log, args.lock)
    need(code == 0, "the build failed. Log: %s" % log)
    image = out / "FWIMAGE.FW"
    store.save({**state, "built": {"path": str(image), "sha256": repack.sha256(image.read_bytes()), "version": number}})
    print("Ready to write version %s. Run: mandal flash" % number)
    return 0


def write(args):
    """flash and undo."""
    need_stock()
    state = store.load()
    pending = state.get("pending")
    if args.retry:
        need(pending, "nothing to retry")
        need(pending["action"] == args.command, "the interrupted write was another one. Run: " + retry_command(pending))
        image = Path(pending["image"])
        need(image.exists() and repack.sha256(image.read_bytes()) == pending["sha256"],
             "the image of the interrupted write is missing or has changed: %s\n"
             "Put that exact file back, then try again. Leave the player plugged in and switched on." % image)
    else:
        need(not pending, unfinished(pending) if pending else "")
        entry = state.get("built") if args.command == "flash" else state.get("backup")
        need_file(entry, "mandal build" if args.command == "flash" else "mandal backup")
        need_file(state.get("backup"), "mandal backup")
        pending = {"action": args.command, "image": entry["path"], "sha256": entry["sha256"], "backup": state["backup"]["path"],
                   "version": entry.get("version", "stock")}

    if not args.yes:
        print(BEFORE_RETRY if args.retry else BEFORE_WRITING)
        need(input("Type yes to go on: ").strip() == "yes",
             "stopped, nothing was written" + (" this time.\n" + unfinished(pending) if args.retry else ""))
    if args.retry and device.mode() == "recovery":
        pass  # where the interrupted write left it
    elif args.retry == "session":
        need(False, "the player is not in USB recovery any more. Connect it, and run: mandal %s --retry restart" % args.command)
    else:
        device.enter_recovery()

    log = job.log_path(args.command)
    pending["log"] = str(log)
    store.save({**state, "pending": pending})
    retry = ["--retry", args.retry] if args.retry else []
    job.run("adfu_flash.py", [str(STOCK), pending["image"], pending["backup"], str(store.data_dir() / "sessions"), "--write", *retry], log, args.lock)
    state = settled(store.load())
    store.save(state)
    if state.get("pending"):
        print(unfinished(pending))
        return 1
    return 0 if job.outcome(log) == "done" else 1


def status(args):
    lock = job.lock(wait=0)
    running = lock is None
    if lock:
        lock.close()
    state, connected = store.load(), device.mode()
    if not running:
        state = settled(state)
    if args.json:
        print(json.dumps({**state, "connected": connected, "running": running}, indent=2, ensure_ascii=False))
        return 0
    installed = state.get("installed")
    shown = installed and ("stock" if installed["version"] == "stock" else "MDL-" + installed["version"])
    print("Player     %s" % {"normal": "connected", "recovery": "connected, in USB recovery", None: "not connected"}[connected])
    print("Installed  %s" % ("%s on %s (last installed with this tool, on any player)" % (shown, installed["date"][:10]) if installed else "nothing with this tool yet"))
    print("Backup     %s" % (state["backup"]["path"] if "backup" in state else "none yet"))
    print("Built      %s" % (state["built"]["version"] if "built" in state else "nothing yet"))
    print("This copy  %s" % version())
    if running:
        print("\nAnother mandal command is still running. Leave the player plugged in and switched on.")
    elif "pending" in state:
        print("\n" + unfinished(state["pending"]))
    return 0


COMMANDS = {"fetch": fetch, "backup": backup, "build": build, "flash": write, "undo": write, "status": status}


def parser():
    ap = argparse.ArgumentParser(prog="mandal", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("fetch", help="download the stock firmware files")
    p = sub.add_parser("backup", help="back up the player over USB, which only reads")
    p.add_argument("--use", metavar="PATH", help="use this existing backup instead")
    p = sub.add_parser("build", help="build the patched firmware from the backup")
    p.add_argument("--version", help="shown as MDL-<version>, at most 7 characters (default: the release tag of this copy)")
    for name, text in (("flash", "WRITE the patched firmware to the player"), ("undo", "WRITE the backup to the player, which removes the patch")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--yes", action="store_true", help="do not ask first")
        p.add_argument("--retry", choices=("session", "restart"),
                       help="after a failed write: the player is still on (session) or was restarted (restart)")
    p = sub.add_parser("status", help="show the player, the backup and what was installed last")
    p.add_argument("--json", action="store_true", help="for other programs")
    return ap


def main(argv=None):
    args = parser().parse_args(argv)
    need(sys.platform == "linux", "only Linux is supported so far")
    if args.command == "status":
        return status(args)
    args.lock = job.lock()
    need(args.lock, "another mandal command is still running. See: mandal status")
    with args.lock:
        state = store.load()
        if "pending" in state:
            store.save(settled(state))
        return COMMANDS[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
