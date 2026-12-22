"""12-driver NAND gate integration check.

Talks to no device: it reads the git-ignored stock flash drivers under work/ and
grounds the gate's constants in the real binaries rather than the design doc. The
stock->patched step here is exactly what the follow-on read-only ADFU dry-run will
reuse.
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))
import nand_gate as ng

DRIVER_DIR = REPO_ROOT / "work" / "probe" / "extracted" / "FWSC"
PATCHED_DIR = REPO_ROOT / "work" / "probe" / "patched"
DRIVERS = [f"fwscf{n}" for n in range(644, 656)]


def main():
    PATCHED_DIR.mkdir(parents=True, exist_ok=True)
    passed = 0
    for name in DRIVERS:
        stock = DRIVER_DIR / f"{name}.bin"
        patched = PATCHED_DIR / f"{name}.bin"
        if not stock.exists():
            print(f"{name}: FAIL (stock driver not found)")
            continue
        # (1) the stock driver must FAIL the gate: its issuers are not yet no-op'd.
        try:
            ng.scan_nand_gate(str(stock), quiet=True)
        except ng.GateFailedError:
            pass
        else:
            print(f"{name}: FAIL (stock driver unexpectedly passed the gate)")
            continue
        # (2) patch a copy, (3) re-gate: the patched driver must PASS.
        ng.patch_driver(str(stock), str(patched))
        try:
            ng.scan_nand_gate(str(patched), quiet=True)
        except ng.GateFailedError as e:
            print(f"{name}: FAIL (patched driver did not pass: {e})")
            continue
        print(f"{name}: PASS")
        passed += 1
    total = len(DRIVERS)
    print(f"\n{passed}/{total} PASS")
    if passed != total:
        sys.exit(1)


if __name__ == "__main__":
    main()
