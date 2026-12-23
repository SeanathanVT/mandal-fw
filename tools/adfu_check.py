#!/usr/bin/env python3
"""Human-run ADFU prep integration check (no device, no actions_dump).

Grounds in the real stock firmware the two things the unit tests cannot: the
a02 manufacturer table against the M3PL flash_id.bin (every gated chip record
must resolve to a real flash type, never the default), and the prep chain
(adfu_prep + repack + nand_gate) against the decrypted DB: BREC/FWSC images
and the NAND gate on the selected stock driver. Human-run because the stock
.fw is git-ignored; nothing under work/ is executed. Extraction mirrors
tools/adfu_dryrun.py.

Usage: adfu_check.py <stock.fw> [--workdir DIR]
"""

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))
import adfu_prep  # noqa: E402
import fwu  # noqa: E402
import nand_gate  # noqa: E402
import repack  # noqa: E402


def check_table(db):
    """Every gated chip record must resolve to a real flash type: the a02
    table never returns FLASH_TYPE_DEFAULT for a gated record."""
    ftype_default = adfu_prep.FLASH_TYPE_DEFAULT
    try:
        flash_id_bin = dict(db.files("NAND_ID")).get("flash_id.bin")
        if flash_id_bin is None:
            return False, "no flash_id.bin under NAND_ID"
        gated = 0
        for off in range(512, len(flash_id_bin) - 127, 128):
            rec = flash_id_bin[off : off + 128]
            if not rec[22] & 8:
                continue  # ungated records return the default by design
            gated += 1
            mrec, ftype = adfu_prep.search_id(flash_id_bin, rec[0:8])
            if ftype == ftype_default:
                return False, (
                    f"record at 0x{off:x} (id {rec[0:8].hex()}) matched record at "
                    f"0x{flash_id_bin.find(mrec, 512):x}, type 0x{ftype:04x}"
                )
        if not gated:
            return False, "flash_id.bin has no gated chip records"
    except Exception as e:
        return False, str(e)
    return True, f"{gated} gated records, none fell back to 0x{ftype_default:04x}"


def check_prep(db):
    """Mirror the dry-run derivation chain with FLASH_TYPE_DEFAULT."""
    ftype = adfu_prep.FLASH_TYPE_DEFAULT
    try:
        exp = repack.build_lfi(db)
        if not exp or len(exp) % 512:
            return (
                False,
                f"build_lfi is {len(exp)} bytes, not a nonzero multiple of 512",
            )
        lfi_sectors = len(exp) // 512
        if not [
            r
            for r in db.db.execute("select FileName, NumberD from BREC")
            if r[1] == ftype
        ]:
            return False, f"no BREC row for flash type 0x{ftype:04x}"
        brec, res = adfu_prep.brec_image(db, lfi_sectors, ftype)
        brec_cap = (len(brec) + len(res)) // 512
        names = [
            r[0]
            for r in db.db.execute("select FileName, NumberD from FWSC")
            if r[1] == ftype
        ]
        if not names:
            return False, f"no FWSC row for flash type 0x{ftype:04x}"
        driver = dict(db.files("FWSC"))[names[0]]
        drv = adfu_prep.fwsc_image(db, driver, brec_cap, lfi_sectors)
        if len(drv) != len(driver):
            return (
                False,
                f"fwsc_image returned {len(drv)} bytes, stock driver is {len(driver)}",
            )
    except Exception as e:
        return False, str(e)
    return (
        True,
        f"lfi {lfi_sectors} sectors, brec_cap {brec_cap}, fwsc {names[0]} patched in place",
    )


def check_gate(db, workdir):
    """The selected stock FWSC driver must pass the NAND gate after patch_driver."""
    ftype = adfu_prep.FLASH_TYPE_DEFAULT
    try:
        names = [
            r[0]
            for r in db.db.execute("select FileName, NumberD from FWSC")
            if r[1] == ftype
        ]
        if not names:
            return False, f"no FWSC row for flash type 0x{ftype:04x}"
        name = names[0]
        # keep the DB FileName (the gate's exemptions key on the file stem)
        stock = workdir / "stock" / name
        patched = workdir / "patched" / name
        stock.parent.mkdir(parents=True, exist_ok=True)
        patched.parent.mkdir(parents=True, exist_ok=True)
        stock.write_bytes(dict(db.files("FWSC"))[name])
        nand_gate.patch_driver(str(stock), str(patched))
        nand_gate.scan_nand_gate(str(patched), adfu_prep.FWSC_ADDR, quiet=True)
    except Exception as e:
        return False, str(e)
    return True, f"{name} passes the gate after patch_driver"


def main():
    ap = argparse.ArgumentParser(
        description="No-device ADFU prep check (see module docstring)."
    )
    ap.add_argument("fw", help="stock .fw firmware file")
    ap.add_argument(
        "--workdir",
        default=str(REPO_ROOT / "work" / "adfu-check"),
        help="scratch dir for the gated driver copy (default: %(default)s)",
    )
    a = ap.parse_args()
    workdir = Path(a.workdir)

    try:
        stock = Path(a.fw).read_bytes()
        if stock[:16] != fwu.FWU_SIG or stock[0x1A:0x2A] != fwu.SIG2_V3:
            raise ValueError("not an FWU v3 file")
        keybuf, _, _, checks = fwu.get_key(stock)
        failed = [k for k, v in checks.items() if v is False]
        if failed:
            raise ValueError("envelope self-checks failed: " + ", ".join(failed))
        plain, _, _ = fwu.decrypt_body(stock, keybuf)
        db = repack.FirmwareDB(plain)
    except Exception as e:
        print(f"extraction: FAIL ({e})")
        return 1

    passed = 0
    for name, (ok, msg) in (
        ("table", check_table(db)),
        ("prep", check_prep(db)),
        ("gate", check_gate(db, workdir)),
    ):
        print(f"{name}: {'PASS' if ok else 'FAIL'} ({msg})")
        if ok:
            passed += 1
    print(f"\n{passed}/3 PASS")
    return 0 if passed == 3 else 1


if __name__ == "__main__":
    sys.exit(main())
