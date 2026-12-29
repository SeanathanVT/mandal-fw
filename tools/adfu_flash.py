#!/usr/bin/env python3
"""WRITES THE PLAYER'S FLASH: replace the firmware image (LFI) over USB recovery (ADFU).

Port of the a02-os writer. Only the image is written, never the boot records. The image
must match the unit's own backup everywhere except the apps and the version text that
tools/player_patch.py changes, which also keeps the unit's touch controller firmware.

Before the first write the whole image is read from the unit and compared with the backup.
After it, the image is read back and compared, and written again on a mismatch. The final
step runs only on a verified image: it resets the player's settings and Bluetooth pairings,
and the vendor's driver erases the boot blocks if its own image check fails there
(docs/recovery.md).

Once writing has started, do not unplug the player or switch it off until this tool prints
DONE. If it stops earlier, follow its last message.

Needs: player in USB recovery (ADFU, 10d6:10d6) from a COLD boot, and ACTIONS_DUMP_DIR set
to a built actions_dump checkout.

Usage: adfu_flash.py <stock.fw> <image> <backup> <workdir> --write
                     [--retry session|restart] [--chip-id 2157]
"""

import argparse
import functools
import signal
import struct
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adfu_dryrun  # noqa: E402
import player_patch  # noqa: E402
import repack  # noqa: E402

# the only driver that has written this NAND (a02-os, same NAND ID and driver bytes)
WRITE_DRIVER = "fwscf651.bin"
CHUNK = 0x4000
LFI_WRITE = 0xC0000000
FINALIZE = 0xFF000000
# the driver writes this buffer to the last settings sector; flag 0 keeps the current one
VRAM_SECTOR_ADDR = 0x100400
VRAM_SECTOR = b"\0" * 510 + b"\xaa\xbb"
ATTEMPTS = 3
PATCHED_APPS = {name.upper() for name in player_patch.APPS}

NOT_WRITTEN = "The firmware image was not written. Now: power switch OFF, unplug, replug, ON."
KEEP_ON = """
THE PLAYER IS NOT FINISHED. Leave it plugged in and switched on.
Run the same command again with --retry session
Only if the player was already unplugged or switched off: put it in USB recovery and use --retry restart"""


def check_image(image: bytes, backup: bytes) -> list[str]:
    """Names of the files that differ; raises ValueError on any other difference."""
    repack.parse_lfi(image)
    entries = repack.parse_lfi(backup)
    if len(image) != len(backup) or len(backup) != repack.lfi_device_extent(backup):
        raise ValueError("size differs (%d and %d bytes)" % (len(image), len(backup)))
    names = [name for name, _ in repack.lfi_device_files(backup)]
    allowed = bytearray(backup)
    changed = []
    spans = [(0x10, 0x14), (0x1FE, 0x200)]
    for i, (name, (_, sec, length, _)) in enumerate(zip(names, entries)):
        start, end = sec * 512, sec * 512 + length
        if image[start:end] == backup[start:end]:
            continue
        changed.append(name)
        checksum = 0x200 + i * 0x20 + 0x1C
        if name.upper() in PATCHED_APPS:
            spans += [(start, end), (checksum, checksum + 4)]
        elif name.upper() == player_patch.CONFIG.upper():
            first, last = player_patch.version_span(backup[start:end])
            spans += [(start + first, start + last), (checksum, checksum + 4)]
    for start, end in spans:
        allowed[start:end] = image[start:end]
    if allowed != image:
        other = [n for n in changed if n.upper() not in PATCHED_APPS]
        raise ValueError("not allowed to differ: %s" % (", ".join(other) or "header or directory"))
    return changed


def check_status(st: bytes, sectors: int):
    """Stop unless the driver started cleanly and its layout fits the image."""
    if len(st) < 0x5C or st[6:12] != b"NAFWSC":
        adfu_dryrun._stop("unexpected driver status %s" % st[:32].hex())
    error = struct.unpack_from("<H", st, 0x18)[0]
    capacity = struct.unpack_from("<I", st, 0x1C)[0]
    page = struct.unpack_from("<I", st, 0x58)[0]
    if error or capacity < sectors or not page or CHUNK % (page * 512):
        adfu_dryrun._stop(
            "driver error %d, room for %d of %d sectors, %d sectors per page"
            % (error, capacity, sectors, page)
        )


def read_image(call, size: int, path: Path, what: str) -> bytes:
    call(["blk_size", hex(CHUNK), "read_lfi", "0", hex(size), str(path)], what)
    data = path.read_bytes()
    if len(data) != size:
        adfu_dryrun._stop("incomplete read: %d of %d bytes" % (len(data), size))
    return data


def write_verified(call, image: bytes, session: Path):
    """Write and read back until they match, then finalize."""
    for attempt in range(1, ATTEMPTS + 1):
        readback = session / ("readback-%d.bin" % attempt)
        try:
            call(
                ["blk_size", hex(CHUNK), "write_flash", hex(LFI_WRITE), "0", "0",
                 str(session / "image.bin")],
                "5/7 WRITE the firmware image (attempt %d)" % attempt,
            )
            back = read_image(call, len(image), readback, "6/7 read back and compare")
        except SystemExit:
            print("   attempt %d did not complete" % attempt)
            continue
        bad = sum(back[i : i + 512] != image[i : i + 512] for i in range(0, len(image), 512))
        if not bad:
            break
        print("   attempt %d: %d sectors differ" % (attempt, bad))
    else:
        adfu_dryrun._stop("the image could not be verified")
    print("   verified: all %d sectors read back identical" % (len(image) // 512))
    call(["write_flash", hex(FINALIZE), "0", "0", str(session / "vram_last.bin")], "7/7 finalize")


def prepare(runner, db, files, image: bytes, backup: bytes, workdir: Path, retry):
    """Everything before the first write. Returns (call, session directory)."""
    if retry == "session":
        call = runner
        name = datetime.now().strftime("%Y-%m-%dT%H-%M-%S") + "-retry"
        session = (Path(workdir) / name).resolve()
        session.mkdir(parents=True, exist_ok=False)
    else:
        sectors = len(image) // 512
        call, session, driver = adfu_dryrun.open_session(runner, db, files, workdir, sectors, 7)
        if driver != WRITE_DRIVER:
            adfu_dryrun._stop("only %s is known to write, not %s" % (WRITE_DRIVER, driver))
        built = session / "fwsc-built.bin"
        st = adfu_dryrun.load_driver(call, session, built, "3/7 flash driver + chip record")
        check_status(st, sectors)
    (session / "image.bin").write_bytes(image)
    (session / "vram_last.bin").write_bytes(VRAM_SECTOR)

    if retry is None:
        before = read_image(call, len(image), session / "before.bin", "4/7 read the current image")
        try:
            check_image(before, backup)
        except ValueError as e:
            adfu_dryrun._stop("the player does not match the backup: %s" % e)
    sector = session / "vram_check.bin"
    call(
        ["write_mem", hex(VRAM_SECTOR_ADDR), "0", "0", str(session / "vram_last.bin"),
         "read_mem", hex(VRAM_SECTOR_ADDR), "0x200", str(sector)],
        "4/7 settings sector buffer",
    )
    if sector.read_bytes() != VRAM_SECTOR:
        adfu_dryrun._stop("the settings sector buffer did not read back")
    return call, session


def flash(runner, db, files, image: bytes, backup: bytes, workdir: Path, retry=None) -> Path:
    """The whole session; returns its directory. `retry` is None, "session" or "restart"."""
    advice = KEEP_ON if retry else NOT_WRITTEN
    try:
        try:
            changed = check_image(image, backup)
        except ValueError as e:
            adfu_dryrun._stop("refusing this image: %s" % e)
        print("image sha256 %s" % repack.sha256(image))
        print("changed files: %s" % (", ".join(changed) or "none"))
        call, session = prepare(runner, db, files, image, backup, workdir, retry)
        advice = KEEP_ON
        # actions_dump inherits this, so Ctrl-C cannot cut a transfer short
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        print("\nWriting. No progress is shown. Do not unplug the player or switch it off.")
        write_verified(call, image, session)
    except (SystemExit, KeyboardInterrupt, OSError, ValueError, subprocess.SubprocessError) as e:
        raise SystemExit("%s\n%s" % (e or "STOP: interrupted", advice)) from e
    print("\nDONE. Now: power switch OFF, unplug, replug, ON.")
    return session


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("fw", help="stock .fw firmware file")
    ap.add_argument("image", help="FWIMAGE.FW built with --from-device")
    ap.add_argument("backup", help="the unit's own lfi_full.bin")
    ap.add_argument("workdir", help="directory for the timestamped session")
    ap.add_argument("--write", action="store_true", help="required: write the player's flash")
    ap.add_argument(
        "--retry",
        choices=("session", "restart"),
        help="after a failed write: the player is still on (session) or was restarted (restart)",
    )
    ap.add_argument("--chip-id", default="2157", help="actions_dump chip id (default: 2157)")
    a = ap.parse_args()
    if not a.write:
        raise SystemExit("refusing without --write (tools/adfu_dryrun.py is the read-only session)")

    try:
        db, files = adfu_dryrun.load_stock(a.fw)
        image, backup = Path(a.image).read_bytes(), Path(a.backup).read_bytes()
    except (Exception, SystemExit, KeyboardInterrupt) as e:
        advice = KEEP_ON if a.retry else NOT_WRITTEN
        raise SystemExit("STOP: %s\n%s" % (e or "interrupted", advice)) from e
    # no overall limit: killing actions_dump would interrupt a write, and it has its own timeout
    runner = functools.partial(adfu_dryrun.run, chip_id=a.chip_id, limit=None, advice="")
    flash(runner, db, files, image, backup, Path(a.workdir), a.retry)
    return 0


if __name__ == "__main__":
    sys.exit(main())
