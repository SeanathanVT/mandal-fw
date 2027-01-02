"""Find the player on USB and switch it to USB recovery. Linux only."""

import os
import subprocess
import time
from pathlib import Path

from mandal import ROOT

SYSFS = Path("/sys/bus/usb/devices")
MODES = {("10d6", "1101"): "normal", ("10d6", "10d6"): "recovery"}


def _players(sysfs):
    """[(mode, USB device directory)] of every connected player."""
    found = []
    for path in sorted(sysfs.glob("*")):
        try:
            mode = MODES.get(tuple((path / name).read_text().strip() for name in ("idVendor", "idProduct")))
        except OSError:  # an interface, or a device that was just unplugged
            continue
        if mode:
            found.append((mode, path))
    if len(found) > 1:
        raise SystemExit("error: connect only one player")
    return found


def mode(sysfs=SYSFS):
    """"normal", "recovery", or None if no player is connected."""
    return next((mode for mode, _ in _players(sysfs)), None)


def mounted(sysfs=SYSFS, mounts=Path("/proc/mounts")):
    """The block devices of the player that are mounted, such as /dev/sdb1."""
    disks = {"/dev/" + disk.name for _, path in _players(sysfs) for block in path.resolve().rglob("block") for disk in block.iterdir()}
    sources = {line.split()[0] for line in mounts.read_text().splitlines()}
    return sorted(s for s in sources if s.rstrip("0123456789") in disks)


def dump_dir():
    """The directory with the built actions_dump."""
    path = Path(os.environ.get("ACTIONS_DUMP_DIR") or ROOT / "tools" / "actions_flash")
    if not (path / "actions_dump").exists():
        raise SystemExit("error: the USB tool is not built. Run: bash tools/setup.sh")
    return path


def enter_recovery(timeout=30):
    """Unmount the player's storage and switch the player from normal mode to USB recovery."""
    now = mode()
    if now is None:
        raise SystemExit("error: no player found. Switch it on and connect the player with a USB cable")
    if now == "recovery":
        raise SystemExit("error: the player is already in USB recovery, where only one backup or flash works.\n"
                         "If a write to the player was interrupted, leave it plugged in and switched on, and run that write again with --retry session.\n"
                         "Otherwise: switch it off, unplug it, switch it on and connect it again")
    tool = dump_dir()
    for disk in mounted():
        r = subprocess.run(["udisksctl", "unmount", "-b", disk], capture_output=True, text=True)
        if r.returncode:
            raise SystemExit("error: cannot unmount %s, close every program that uses the player\n%s" % (disk, r.stderr.strip()))
    print("Switching the player to USB recovery...")
    r = subprocess.run(["./actions_dump", "--id", "10d6:1101", "adfu_reboot"], cwd=tool, capture_output=True, text=True)
    # The player can restart before it answers, which the tool reports as an error. What counts is whether it switched.
    end = time.monotonic() + (min(timeout, 10) if r.returncode else timeout)
    while mode() != "recovery":
        if time.monotonic() > end:
            if r.returncode:
                raise SystemExit("error: the switch to USB recovery failed. If access was denied, run: bash tools/setup.sh\n%s" % (r.stdout + r.stderr).strip())
            raise SystemExit("error: the player did not switch to USB recovery. Now: switch it off, unplug it, switch it on and connect it again")
        time.sleep(0.5)
