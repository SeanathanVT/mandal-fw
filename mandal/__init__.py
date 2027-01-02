"""The mandal command: back up, patch and restore an AGPTEK M3PL with the scripts in tools/."""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))


def version():
    """The release tag this copy is at, such as 0.7.0, or 0.7.0+2 two commits later. "dev" without tags."""
    try:
        r = subprocess.run(["git", "describe", "--tags", "--long", "--dirty", "--match", "v[0-9]*"], cwd=ROOT, capture_output=True, text=True)
    except OSError:
        return "dev"
    found = re.fullmatch(r"v([0-9.]+)-([0-9]+)-g[0-9a-f]+(-dirty)?", r.stdout.strip())
    if not found:
        return "dev"
    tag, commits, dirty = found.groups()
    if commits == "0" and not dirty:
        return tag
    full = "%s+%s" % (tag, "" if dirty else commits)
    return full if len(full) <= 7 else tag + "+"  # the room in System Info
