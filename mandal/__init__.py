"""The mandal command: back up, patch and restore an AGPTEK M3PL with the scripts in tools/."""

import sys
from pathlib import Path

__version__ = "0.1.0"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
