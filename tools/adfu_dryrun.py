#!/usr/bin/env python3
"""READ-ONLY rehearsal of the vendor USB (ADFU) flash procedure, scan-first.

Replays AdfuUpgrade up to the point where it would write, using the gate-proven
read-only driver (erase/program are `return` stubs, see tools/nand_gate.py),
then reads the whole firmware image (LFI) back through the driver's own read
path and compares it with our rebuild. Nothing in this session can change the
NAND.

Unlike the a02 original, the fitted NAND is unknown ahead of time: the hardware
scan reports it, the chip-record search selects the driver, and the gate must
pass before that driver is loaded. Only the 12 known stock drivers are accepted.
Each run writes its session files and an unconditional backup to a timestamped
directory under the workdir.

Needs: player in USB recovery (ADFU, 10d6:10d6) from a COLD boot (power switch
cycle first), and ACTIONS_DUMP_DIR set to a built actions_dump checkout.
Stops at the first unexpected answer. Afterwards: power switch OFF, unplug,
replug, ON.

Usage: adfu_dryrun.py <stock.fw> <workdir> [--chip-id 2157] [--adfus PATH]
"""

import argparse
import functools
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adfu_prep  # noqa: E402
import fwu  # noqa: E402
import nand_gate  # noqa: E402
import repack  # noqa: E402

ADFU_LOAD_ADDR = 0x118000
ADFUS_DB_KEYWORD = "ADFUS"
# sha256 of the proven ADFUS.BIN loader (stable across the M3PL versions checked)
ADFUS_SHA256 = "3ae0cabb7f3bffc98a36a2cbc57e9afdc532feeeb1a9a97e534254c3e3828aca"
# sha256 of the stock flash drivers (same in the four M3PL versions checked); the
# gate's PASS holds only for these, see "Limits" in tools/nand_gate.py
FWSC_SHA256 = {
    "fwscf644.bin": "e068be86d542b4cb362d5c98432e07aa1b5137ec7b94731f5784d751ba9083bd",
    "fwscf645.bin": "5aba8d6eb705fa301749a03ff180ef5905ac5bb778859a98a7e6c967db7d7d31",
    "fwscf646.bin": "8de8ff0fa294c7623d810997ead76bbe1e78c4a1e081aacdaa3477c7ef6b026a",
    "fwscf647.bin": "33fbaaf839315bb999a66c730f74adab1185cb88d90088661f8f42bc514640a9",
    "fwscf648.bin": "d53b97c053435a48dda07071ad90ee7d6ce7b43b4e7035b3f36800795648e4ca",
    "fwscf649.bin": "1a7ff82c6e1417a55d6a3108fc58bb8c108e0b07a553c552291395386811decd",
    "fwscf650.bin": "5c6e027f2c07778bd840c4e456e766f8f4249c185687878649e65288f9ed2038",
    "fwscf651.bin": "93c4686260826e635babb16226e1a348a971892ef09fcdaaa4f70bfde4d7bcf9",
    "fwscf652.bin": "55322c97c173eb33472bc9f288be8662a3385a9dfa8ba5dbe0360ae593d7013a",
    "fwscf653.bin": "9673b2e1f58c5431566dbc0a6668a0f8238481ccf54eefd51c470fac0e03ee23",
    "fwscf654.bin": "303f4764a4b613bdff4c1bcbe5a2acb90e523eb3a90ceb0708c923e83da6e010",
    "fwscf655.bin": "ae955136bd6cc8613b77c9b455ceec3ce3f8d23c28db5ca264ff4f02e46e95bb",
}


def _stop(msg):
    raise SystemExit("STOP: %s" % msg)


def hexdump_bytes(out: str) -> bytes:
    data = bytearray()
    for line in out.splitlines():
        m = re.match(r"^((?:[0-9a-f]{2} ){1,16})\s*\|", line)
        if m:
            data += bytes.fromhex(m.group(1).replace(" ", ""))
    return bytes(data)


def run(
    args: list[str],
    what: str,
    chip_id: str,
    limit: int | None = 900,
    advice: str = " Power-cycle the player (switch OFF, unplug, replug, ON).",
) -> str:
    ad = os.environ.get("ACTIONS_DUMP_DIR")
    if not ad or not (Path(ad) / "actions_dump").exists():
        _stop("set ACTIONS_DUMP_DIR to a built actions_dump checkout (got %r)" % ad)
    cmd = ["./actions_dump", "--wait", "20", "chip", chip_id, "timeout", "60000"] + args
    print("\n== %s\n   %s" % (what, " ".join(cmd)))
    r = subprocess.run(cmd, cwd=ad, capture_output=True, text=True, timeout=limit)
    out = r.stdout + r.stderr
    print("   " + "\n   ".join(out.strip().splitlines()[-12:]))
    if r.returncode or "failed" in out or "unexpected" in out:
        _stop("%s did not complete.%s" % (what, advice))
    return out


def open_session(runner, db, files: dict[str, bytes], workdir: Path, lfi_sectors, steps):
    """Loader and hardware scan; builds the driver and chip record for the fitted NAND.
    Returns (call, session directory, driver file name)."""
    # the loader is executed on the device; refuse anything but the proven bytes
    if repack.sha256(files["ADFUS.BIN"]) != ADFUS_SHA256:
        _stop("ADFUS.BIN is not the proven loader (sha256 %s)" % ADFUS_SHA256)
    # absolute: actions_dump runs with cwd=ACTIONS_DUMP_DIR, so a relative
    # session path would resolve against that checkout, not the repo
    session = (Path(workdir) / datetime.now().strftime("%Y-%m-%dT%H-%M-%S")).resolve()
    session.mkdir(parents=True, exist_ok=False)
    for name, blob in files.items():
        (session / name).write_bytes(blob)

    def call(args, what):
        out = runner(args, what)
        if "failed" in out or "unexpected" in out:
            _stop("%s reported failure" % what)
        return out

    # loader: the M3PL DB's own ADFUS.BIN, not the checkout's generic adfus.bin
    call(
        ["simple_switch", hex(ADFU_LOAD_ADDR), str(session / "ADFUS.BIN")],
        "1/%d loader (adfus)" % steps,
    )

    # hardware scan: the fitted NAND ID and chip-record slot are only known now
    out = call(
        [
            "write_mem",
            hex(adfu_prep.FWSC_ADDR),
            "0",
            "0",
            str(session / "nandhwsc.bin"),
            "exec_ret",
            hex(adfu_prep.FWSC_ADDR),
            "-1",
        ],
        "2/%d hardware scan (nandhwsc)" % steps,
    )
    hw = hexdump_bytes(out)
    if len(hw) < 0x20 or hw[0:2] != b"HW":
        _stop("unexpected HWScanInfo %s" % hw[:32].hex())
    param = int.from_bytes(hw[0x18:0x1C], "little")
    if param != adfu_prep.NAF_PARAM_ADDR:
        _stop("param address 0x%x, expected 0x%x" % (param, adfu_prep.NAF_PARAM_ADDR))
    # ADFU_HWScanInfo_t.flash_id is DWORD[2] = 8 bytes at hw[16:24]
    id8 = hw[16:24]
    print("   HW scan ok: NAND %s, chip-record slot 0x%x" % (hw[16:24].hex(), param))

    # chip record: the vendor's search rule selects the record and flash type
    rec, ftype = adfu_prep.search_id(files["flash_id.bin"], id8)
    (session / "nandinfo.bin").write_bytes(rec)

    # images: brec first, its size feeds the FWSC header's brec_cap
    if not [
        r for r in db.db.execute("select FileName, NumberD from BREC") if r[1] == ftype
    ]:
        _stop("no BREC row for flash type 0x%04x" % ftype)
    brec, res = adfu_prep.brec_image(db, lfi_sectors, ftype)
    brec_cap = (len(brec) + len(res)) // 512

    # driver: FWSC row for the scanned flash type, with the vendor script's header fields
    names = [
        r[0]
        for r in db.db.execute("select FileName, NumberD from FWSC")
        if r[1] == ftype
    ]
    if not names:
        _stop("no FWSC driver for flash type 0x%04x" % ftype)
    if repack.sha256(files[names[0]]) != FWSC_SHA256.get(names[0]):
        _stop("%s is not a known stock driver" % names[0])
    drv = adfu_prep.fwsc_image(db, files[names[0]], brec_cap, lfi_sectors)
    (session / "fwsc-built.bin").write_bytes(drv)
    return call, session, names[0]


def load_driver(call, session: Path, driver: Path, what: str) -> bytes:
    """Load the flash driver and chip record, start the driver, return its status."""
    out = call(
        [
            "write_mem",
            hex(adfu_prep.FWSC_ADDR),
            "0",
            "0",
            str(driver),
            "write_mem",
            hex(adfu_prep.NAF_PARAM_ADDR),
            "0",
            "0",
            str(session / "nandinfo.bin"),
            "exec_ret",
            # 0x11e200 = FWSC_ADDR + 0x200: the FWSC driver's entry point
            "0x11e200",
            "-1",
        ],
        what,
    )
    st = hexdump_bytes(out)
    print("   driver status (%d bytes): %s" % (len(st), st[:32].hex()))
    (session / "fwsc_status.bin").write_bytes(st)
    return st


def dryrun(runner, db, files: dict[str, bytes], workdir: Path, chip_id: str) -> dict:
    """The scan-first session; returns {"backup", "sectors_differ", "lfi_sha256"}."""
    print(
        "ADFU dry-run: chip %s, %d session file(s), read-only" % (chip_id, len(files))
    )
    exp = repack.build_lfi(db)
    call, session, _ = open_session(runner, db, files, workdir, len(exp) // 512, 5)

    ro = session / "fwsc-ro.bin"
    nand_gate.patch_driver(str(session / "fwsc-built.bin"), str(ro))
    try:
        nand_gate.scan_nand_gate(str(ro), adfu_prep.FWSC_ADDR, quiet=True)
    except nand_gate.GateFailedError as e:
        _stop("driver failed the read-only gate: %s" % e)
    print("   read-only gate: PASS (driver cannot erase or program)")

    load_driver(call, session, ro, "3/5 read-only flash driver + chip record")

    # read the LFI head; differences are informational, never a stop
    call(
        ["read_lfi", "0", "0x2000", str(session / "lfi_head.bin")],
        "4/5 read firmware header",
    )
    head = (session / "lfi_head.bin").read_bytes()
    if head == exp[:0x2000]:
        print("   header + directory: identical to our rebuild")
    else:
        # per-unit serial (0x4F), UID (0x50) and capacity fields legitimately differ
        print(
            "   header differs from our rebuild (per-unit fields are expected); saved lfi_head.bin"
        )

    # read the whole image; the device can lay files past the rebuild's end, so
    # size it off its directory
    size = max(len(exp), repack.lfi_device_extent(head))
    call(
        [
            "blk_size",
            "0x4000",
            "read_lfi",
            "0",
            hex(size),
            str(session / "lfi_full.bin"),
        ],
        "5/5 read the whole firmware image",
    )
    full = (session / "lfi_full.bin").read_bytes()
    if len(full) != size:
        _stop("incomplete backup: %d of %d bytes" % (len(full), size))
    diff = sum(
        1 for i in range(0, len(exp), 512) if full[i : i + 512] != exp[i : i + 512]
    )
    backup = session / "lfi_full.bin"
    print(
        "\nRESULT: %d of %d sectors differ from our rebuild" % (diff, len(exp) // 512)
    )
    print("full logical backup: %s  sha256 %s" % (backup, repack.sha256(full)))
    print(
        "Now: power switch OFF, unplug, replug, ON (the read session leaves recovery half-working)."
    )
    return {"backup": backup, "sectors_differ": diff, "lfi_sha256": repack.sha256(full)}


def load_stock(path):
    """Session database and files from a stock .fw; exits if the file is not one."""
    stock = Path(path).read_bytes()
    if stock[:16] != fwu.FWU_SIG or stock[0x1A:0x2A] != fwu.SIG2_V3:
        raise SystemExit("not an FWU v3 file")
    keybuf, _, _, checks = fwu.get_key(stock)
    failed = [k for k, v in checks.items() if v is False]
    if failed:
        raise SystemExit("envelope self-checks failed: %s" % ", ".join(failed))
    plain, _, _ = fwu.decrypt_body(stock, keybuf)
    db = repack.FirmwareDB(plain)
    files = {}
    for keyword in (ADFUS_DB_KEYWORD, "HWSC", "NAND_ID", "FWSC"):
        files.update(dict(db.files(keyword)))
    return db, files


def main():
    ap = argparse.ArgumentParser(
        description="Read-only ADFU dry-run (see module docstring)."
    )
    ap.add_argument("fw", help="stock .fw firmware file")
    ap.add_argument("workdir", help="directory for the timestamped session/backup")
    ap.add_argument(
        "--chip-id", default="2157", help="actions_dump chip id (default: 2157)"
    )
    ap.add_argument("--adfus", help="override the loader (default: the DB's ADFUS.BIN)")
    a = ap.parse_args()

    db, files = load_stock(a.fw)
    if a.adfus:
        files["ADFUS.BIN"] = Path(a.adfus).read_bytes()

    workdir = Path(a.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    dryrun(functools.partial(run, chip_id=a.chip_id), db, files, workdir, a.chip_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
