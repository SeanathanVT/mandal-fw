"""The record of what was installed, and the backups, in the user's data folder."""

import json
import os
import struct
from pathlib import Path

import player_patch
import repack


def data_dir():
    base = Path(os.environ.get("XDG_DATA_HOME", ""))
    path = (base if base.is_absolute() else Path.home() / ".local" / "share") / "mandal"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _replace(path, data):
    """Write a file so that a crash leaves the old one or the new one."""
    part = path.with_name(path.name + ".part")
    with open(part, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    part.replace(path)


def load():
    path = data_dir() / "state.json"
    if not path.exists():
        return {}
    try:
        state = json.loads(path.read_text("utf-8"))
    except ValueError:
        state = None
    if not isinstance(state, dict):
        raise SystemExit("error: %s is damaged. Your backups are safe in the folder next to it" % path)
    return state


def save(state):
    _replace(data_dir() / "state.json", json.dumps(state, indent=2, ensure_ascii=False).encode())


def _shown_version(files):
    """What System Info shows with this firmware, as a sentence, or nothing if it cannot be read."""
    try:
        config = files[player_patch.CONFIG.upper()]
        start, end = player_patch.version_span(config)
    except (KeyError, struct.error, SystemExit):
        return ""
    return "\nSystem Info shows %s with it." % config[start:end].rstrip(b"\0").decode("ascii", "replace")


def add_backup(lfi, fw):
    """Keep a backup as the image for undo. Refuses one that is damaged or not stock."""
    try:
        data = Path(lfi).read_bytes()
    except OSError as e:
        raise SystemExit("error: cannot read %s: %s" % (lfi, e.strerror))
    earlier = load().get("backup")
    hint = ("Your earlier backup stays in use:\n%s" % earlier["path"] if earlier
            else "If you have a backup from before the patch, run: mandal backup --use PATH")
    try:
        if len(data) < 0x2000 or len(data) != repack.lfi_device_extent(data):
            raise ValueError("wrong size")
        files = {name.upper(): blob for name, blob in repack.lfi_device_files(data)}
    except ValueError as e:
        raise SystemExit("error: the backup is damaged or incomplete (%s):\n%s\n\n%s" % (e, lfi, hint))
    stock = player_patch.stock_apps(Path(fw).read_bytes())
    try:
        player_patch.check_device(data, stock)
        config = files.get(player_patch.CONFIG.upper(), b"")
        player_patch.patch_version(config, "check")
    except SystemExit as e:
        raise SystemExit("error: this backup was not kept, because it cannot undo the patch.\n"
                         "It is from a player that is already patched or has another firmware (%s).%s\n\n%s"
                         % (str(e).removeprefix("error: "), _shown_version(files), hint))
    digest = repack.sha256(data)
    path = data_dir() / "backups" / (digest + ".bin")
    path.parent.mkdir(exist_ok=True)
    _replace(path, data)
    backup = {"path": str(path), "sha256": digest}
    save({**load(), "backup": backup})
    return backup
