"""Fail-closed binary scanner that proves the patched flash driver cannot write NAND.

This is the read-only safety gate required before the ADFU flash backup (hard rule 2)
and before any write-capable tooling exists. Design and ground truth:
docs/research/adfu-dump-design.md (M3PL); ported from the a02-os nand_gate.py.

The scan (no capstone needed, just arm-none-eabi-objdump):

  1. Linear sweep of the disassembly tracking each register's constant value, so a
     store is only attributed to the NAND controller when the base register provably
     holds base 0xC0150000 at that point (register liveness kills false positives).
  2. Every store into the command block is classified against the ground-truth opcode
     table below. An unresolved or unrecognized opcode fails closed.
  3. Patch-site integrity: the two patched functions must begin with the no-op.
  4. Reachability: the original bodies of the two patched functions are dead code;
     the scan proves nothing outside them branches or points into them, then ignores
     the dangerous stores those bodies still contain.

Limits: the sweep follows only a base address loaded straight from a literal pool. It
misses a store through a copied, computed or movw/movt-built address, so a PASS holds for
the 12 vendor drivers this was checked on (fwscf644..fwscf655), not for arbitrary code.
adfu_dryrun.py accepts only those, by SHA-256.

Ground truth (M3PL, docs/research/adfu-dump-design.md): the two NAND-content-changing
issuers — erase 0xd060 (file 0x3fa0) and program 0x80 (file 0x4b44) — are byte-identical
across all 12 fwscf644..fwscf655 drivers and are no-op'd by PATCHES. The 16 extra
"reconfig" opcodes in SAFE_OPCODES are proven controller-reconfiguration (save-config-
issue-restore), not content changes. 0xd060 and 0x80 are the only opcodes that change
NAND content; everything else here is read / reset / status / mode / vendor-read.

Usage:
  python3 nand_gate.py DRIVER.bin [--load-addr 0x11e000] [--quiet]
  exit 0 = proven read-only; exit 1 = FAIL, do not load onto the player.
"""

import argparse
import re
import struct
import subprocess
import sys
from pathlib import Path


class GateFailedError(Exception):
    """Raised when the NAND gate scan finds unauthorized NAND write capability."""


NAND_BASE = 0xC0150000
LOAD_ADDR_DEFAULT = 0x11E000

CMD_OFF = 0x20
ARG_OFFS = (0x24, 0x28, 0x2C, 0x30, 0x34)

# Opcodes at +0x20 that cannot change NAND content.
SAFE_OPCODES = {
    0x3000: "read",
    0xFF: "reset",
    0x90: "mode",
    0x70: "status",
    0xEF: "vendor-read",
    # M3PL extra NAND-command writers: save-config-issue-restore reconfiguration
    # (adfu-dump-design.md, clusters A/B). None is erase/program.
    0x36: "reconfig",
    0x55: "reconfig",
    0x16: "reconfig",
    0x37: "reconfig",
    0xC55C: "reconfig",
    0xB3: "reconfig",
    0x5D26: "reconfig",
    0x17: "reconfig",
    0x04: "reconfig",
    0x19: "reconfig",
    0x38: "reconfig",
    0xA1: "reconfig",
    0x3B: "reconfig",
    0xB9: "reconfig",
    0x53: "reconfig",
    0xB6: "reconfig",
}
# Opcodes at +0x20 that DO change NAND content.
DANGEROUS_OPCODES = {0xD060: "ERASE", 0x80: "PROGRAM"}
# Distinctive argument words belonging to the erase/program sequences.
DANGEROUS_ARG_WORDS = {
    0x6068: "erase arg",
    0x8585: "program arg",
    0x7565: "program arg",
}

# (file offset, expected original bytes, replacement bytes, dead-body end (load addr), name)
PATCHES = [
    (0x3FA0, "f0b587b0", "01207047", 0x122044, "erase issuer FUN_00121fa0"),
    (0x4B44, "70b53f4d", "00207047", 0x122C44, "program issuer FUN_00122b44"),
]

# fwscf654's two parameterized issuers (mov r4,r0; str r4,[base,#0x20]) are
# UNRESOLVED statically; caller-trace proves the opcode argument is only ever
# 0x25 0x26 0x2d 0x55 0x5c 0x5d 0xc5 (plus safe 0xef 0xff), never 0xd060/0x80.
# Keyed by driver stem so the exemption cannot leak to another driver.
PARAM_ISSUER_EXEMPT = {"fwscf654": (0x056E0, 0x056FE)}

# Mnemonics whose first operand is a destination register (used for liveness).
KILL_MNEM = set(
    "ldr ldrb ldrh ldrsb ldrsh ldrsw ldr.n ldr.w ldrb.w ldrh.w ldrsb.w ldrsh.w "
    "mov movs mov.n mov.w movs.w movw movt mvn mvn.w "
    "add adds add.n add.w sub subs sub.n sub.w rsb rsbs "
    "orr orrs orr.w and ands and.w bic bics bic.w eor eors eor.w orn "
    "lsl lsls lsr lsrs asr asrs ror rors rrx ubfx bfi sbfx bfc "
    "rev rev16 revsh sxtb sxth uxtb uxth clz mul muls adr adr.w".split()
)
REG_MAP = {f"r{i}": i for i in range(16)}
REG_MAP.update({"fp": 11, "sl": 10, "ip": 12, "sp": 13, "lr": 14, "pc": 15})

RE_INSTR = re.compile(r"^\s*([0-9a-f]+):\s+[0-9a-f ]+\s+([a-z][a-z0-9._]*)\s*(.*)$")
RE_PC_REL = re.compile(r"\[pc,\s*#(-?\d+)\]")
RE_IMM = re.compile(r"^#(-?\d+|0x[0-9a-f]+)")
RE_BRACKET = re.compile(r"\[([a-z0-9]+)(?:,\s*#(-?\d+|0x[0-9a-f]+))?\]")
RE_REGNAME = re.compile(r"^[a-z][a-z0-9]*$")
RE_BRANCH = re.compile(
    r"^\s*([0-9a-f]+):\s+[0-9a-f ]+\s+"
    r"(?:bl|blx|b|b\.n|b\.w|beq|bne|bcs|bcc|bmi|bpl|bvs|bvc|bhi|bls|bge|blt|bgt|ble|bal)"
    r"(?:\.n|\.w)?\s+0x([0-9a-f]+)"
)


def _int(s: str) -> int:
    return int(s, 16) if s.startswith("0x") else int(s)


def _reg(name: str):
    name = name.strip()
    return REG_MAP.get(name) if RE_REGNAME.match(name) else None


def _split_operands(payload: str):
    parts, depth, cur = [], 0, ""
    for ch in payload:
        if ch == "[":
            depth += 1
        if ch == "]":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts


class _Bin:
    def __init__(self, path: str, load_addr: int):
        self.load_addr = load_addr
        self.data = Path(path).read_bytes()

    def word(self, addr: int):
        off = addr - self.load_addr
        if off < 0 or off + 4 > len(self.data):
            return None
        return struct.unpack_from("<I", self.data, off)[0]

    def has_bytes(self, addr: int, n: int):
        off = addr - self.load_addr
        return 0 <= off and off + n <= len(self.data)


def run_objdump(path: str, load_addr: int) -> str:
    r = subprocess.run(
        [
            "arm-none-eabi-objdump",
            "-D",
            "-b",
            "binary",
            "-m",
            "arm",
            "-M",
            "force-thumb",
            f"--adjust-vma=0x{load_addr:x}",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if r.returncode != 0:
        raise RuntimeError(f"objdump failed: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout


def _is_prologue(mnem: str, ops: str) -> bool:
    return ("push" in mnem or "stmdb" in mnem or "stmfd" in mnem) and "lr" in ops


def _is_return(mnem: str, ops: str) -> bool:
    if mnem in ("bx", "bx.w", "bx.n") and "lr" in ops:
        return True
    if (
        "pop" in mnem or "ldmia" in mnem or "ldmfd" in mnem or "ldm" in mnem
    ) and "pc" in ops:
        return True
    return False


def sweep(lines, reader: _Bin):
    """Linear sweep. Returns (command_stores, all_pc_loads).

    command_stores: list of dicts for stores into a NAND-base command register.
    all_pc_loads: set of addresses loaded via `ldr rX,[pc,#N]` (both const and base).
    """
    regs = {}  # reg -> int value, or absent = unknown
    stores = []
    pc_loads = set()

    for line in lines:
        m = RE_INSTR.match(line)
        if not m:
            continue
        addr, mnem, payload = (
            int(m.group(1), 16),
            m.group(2),
            m.group(3).split("@")[0].strip(),
        )
        if _is_prologue(mnem, payload):
            regs.clear()
            continue
        parts = _split_operands(payload)

        # --- register writes (liveness) ---
        if mnem in KILL_MNEM and parts:
            dest = _reg(parts[0])
            if dest is not None:
                newval = None
                if mnem.startswith(("mov", "mvn")) and len(parts) >= 2:
                    im = RE_IMM.match(parts[1])
                    if im and mnem != "mvn":
                        newval = _int(im.group(1))
                elif mnem.startswith("movw") and len(parts) >= 2:
                    im = RE_IMM.match(parts[1])
                    if im:
                        newval = _int(im.group(1)) & 0xFFFF
                elif mnem.startswith("movt") and len(parts) >= 2:
                    im = RE_IMM.match(parts[1])
                    if im and isinstance(regs.get(dest), int):
                        newval = (regs[dest] & 0xFFFF) | (
                            (_int(im.group(1)) & 0xFFFF) << 16
                        )
                elif mnem.startswith("ldr") and len(parts) >= 2 and "pc" in parts[1]:
                    im = RE_PC_REL.search(parts[1])
                    if im:
                        base = (addr + 4) & ~3
                        pool = base + _int(im.group(1))
                        pc_loads.add(pool)
                        newval = reader.word(pool)
                elif (
                    mnem.startswith(("mov",))
                    and len(parts) >= 2
                    and _reg(parts[1]) is not None
                ):
                    newval = regs.get(_reg(parts[1]))
                regs[dest] = newval

        # --- stores ---
        if mnem.startswith("str") and len(parts) >= 2 and parts[1].startswith("["):
            src = _reg(parts[0])
            bm = RE_BRACKET.match(parts[1])
            if bm:
                base_reg = _reg(bm.group(1))
                off = _int(bm.group(2)) if bm.group(2) else 0
                if base_reg is not None and regs.get(base_reg) == NAND_BASE:
                    stores.append(
                        {
                            "addr": addr,
                            "mnem": mnem,
                            "base": bm.group(1),
                            "offset": off,
                            "src": parts[0],
                            "value": regs.get(src) if src is not None else None,
                        }
                    )

        if _is_return(mnem, payload):
            regs.clear()

    return stores, pc_loads


def prologues(lines):
    """Load addresses of every function prologue (push {...,lr}) in the disassembly."""
    out = []
    for line in lines:
        m = RE_INSTR.match(line)
        if not m:
            continue
        addr, mnem, payload = (
            int(m.group(1), 16),
            m.group(2),
            m.group(3).split("@")[0].strip(),
        )
        if _is_prologue(mnem, payload):
            out.append(addr)
    return out


def enclosing(pros, addr):
    """Load address of the function containing addr (latest prologue <= addr), else None."""
    cand = [p for p in pros if p <= addr]
    return max(cand) if cand else None


def classify(stores):
    safe, dangerous, unknown = [], [], []
    for s in stores:
        off, val = s["offset"], s["value"]
        if off == CMD_OFF:
            if val in SAFE_OPCODES:
                s["status"] = f"OK ({SAFE_OPCODES[val]})"
                safe.append(s)
            elif val in DANGEROUS_OPCODES:
                s["status"] = f"DANGEROUS ({DANGEROUS_OPCODES[val]})"
                dangerous.append(s)
            else:
                s["status"] = (
                    "UNRECOGNIZED opcode" if val is not None else "UNRESOLVED opcode"
                )
                unknown.append(s)
        elif off in ARG_OFFS:
            if val is None:
                s["status"] = "UNRESOLVED argument"
                unknown.append(s)
            elif val in DANGEROUS_ARG_WORDS:
                s["status"] = f"DANGEROUS ({DANGEROUS_ARG_WORDS[val]})"
                dangerous.append(s)
            else:
                s["status"] = "OK (argument)"
                safe.append(s)
        else:
            s["status"] = "OK (other register)"
            safe.append(s)
    return safe, dangerous, unknown


def check_patches(reader: _Bin, load_addr: int, lines):
    """Verify the no-op patches. Returns (problems, verified_regions).

    verified_regions is the list of (entry, dead_end) dead bodies for patches whose
    no-op bytes are actually present; only those bodies are treated as unreachable.
    """
    problems = []
    verified_regions = []
    for file_off, expect, replace, dead_end, name in PATCHES:
        entry = load_addr + file_off
        actual = (
            reader.data[file_off : file_off + 4]
            if file_off + 4 <= len(reader.data)
            else None
        )
        if actual is None or actual.hex() != replace:
            problems.append(
                f"{name}: file 0x{file_off:x} is {actual.hex() if actual else 'oob'}, "
                f"expected no-op {replace}"
            )
            continue
        verified_regions.append((entry, dead_end))
        if not reader.has_bytes(entry, 2):
            problems.append(f"{name}: entry 0x{entry:x} out of range")
    # unreachability of the verified dead bodies: no branch from OUTSIDE, and no
    # data word anywhere may point into one.
    name_by_entry = {load_addr + f: n for f, _, _, _, n in PATCHES}
    for entry, dead_end in verified_regions:
        name = name_by_entry[entry]
        for line in lines:
            bm = RE_BRANCH.match(line)
            if not bm:
                continue
            src, tgt = int(bm.group(1), 16), int(bm.group(2), 16)
            if entry < tgt < dead_end and not (entry < src < dead_end):
                problems.append(
                    f"{name}: external branch 0x{src:x} -> 0x{tgt:x} enters dead body"
                )
        for off in range(0, len(reader.data) - 3):
            v = struct.unpack_from("<I", reader.data, off)[0]
            if entry < v < dead_end:
                problems.append(
                    f"{name}: data word at 0x{load_addr + off:x} = 0x{v:x} "
                    f"points into dead body"
                )
    return problems, verified_regions


def patch_driver(src: str, dst: str) -> None:
    """Write a patched copy of a stock driver: no-op the two NAND-content issuers.

    The extracted M3PL drivers are stock, so the gate needs a patched copy to prove.
    Each PATCHES site must be either the expected stock bytes (patched to the no-op) or
    already the no-op; anything else raises GateFailedError (fail closed).
    """
    data = bytearray(Path(src).read_bytes())
    for file_off, expect, replace, _dead_end, name in PATCHES:
        if file_off + 4 > len(data):
            raise GateFailedError(f"{name}: file 0x{file_off:x} out of range")
        actual = bytes(data[file_off : file_off + 4]).hex()
        if actual == expect:
            data[file_off : file_off + 4] = bytes.fromhex(replace)
        elif actual != replace:
            raise GateFailedError(
                f"{name}: file 0x{file_off:x} is {actual}, expected stock {expect} "
                f"or no-op {replace}"
            )
    Path(dst).write_bytes(bytes(data))


def scan_nand_gate(
    driver_path: str, load_addr: int = LOAD_ADDR_DEFAULT, quiet: bool = False
) -> dict:
    """Prove the driver cannot issue NAND erase/program. Raises GateFailedError on failure."""
    reader = _Bin(driver_path, load_addr)
    lines = run_objdump(driver_path, load_addr).splitlines()

    stores, pc_loads = sweep(lines, reader)
    if NAND_BASE not in {reader.word(p) for p in pc_loads}:
        raise GateFailedError(
            "NAND gate: no literal-pool load of the NAND base 0xC0150000 was resolved; "
            "cannot prove anything, refusing to pass."
        )

    problems, verified_regions = check_patches(reader, load_addr, lines)

    # Stores inside a *verified* patched function's dead body are unreachable;
    # report them but do not let them count as live capability. Also exempt the
    # caller-traced parameterized issuers' UNRESOLVED +0x20 opcode stores; their
    # resolved stores (args, trigger, control regs) still go through classify.
    stem = Path(driver_path).stem
    param_fns = {load_addr + fo for fo in PARAM_ISSUER_EXEMPT.get(stem, ())}
    pros = prologues(lines)
    exempt, live = [], []
    for s in stores:
        if any(a < s["addr"] < b for a, b in verified_regions):
            s["status"] = "exempt (patched function body)"
            exempt.append(s)
        elif (
            s["offset"] == CMD_OFF
            and s["value"] is None
            and enclosing(pros, s["addr"]) in param_fns
        ):
            s["status"] = "exempt (parameterized issuer, caller-traced)"
            exempt.append(s)
        else:
            live.append(s)

    safe, dangerous, unknown = classify(live)
    ok = not dangerous and not unknown and not problems

    if not quiet:
        _report(load_addr, stores, exempt, problems, ok)

    if not ok:
        bits = []
        if dangerous:
            bits.append(f"{len(dangerous)} dangerous store(s)")
        if unknown:
            bits.append(f"{len(unknown)} unproven store(s)")
        if problems:
            bits.append(f"{len(problems)} patch/reachability problem(s)")
        raise GateFailedError(
            "NAND gate FAILED: "
            + ", ".join(bits)
            + ". The driver must not be loaded onto the player."
        )

    return {
        "pass": True,
        "stores": stores,
        "exempt": exempt,
        "safe": safe,
        "dangerous": dangerous,
        "unknown": unknown,
        "problems": problems,
    }


def _report(load_addr, stores, exempt, problems, ok):
    print()
    print("=" * 88)
    print("NAND GATE — read-only proof for the patched flash driver")
    print("=" * 88)
    print(f"  load address 0x{load_addr:x}")
    print(f"  {'addr':<9} {'instr':<8} {'off':<6} {'value':<10} status")
    print(f"  {'-' * 9} {'-' * 8} {'-' * 6} {'-' * 10} {'-' * 34}")
    for s in sorted(stores, key=lambda s: s["addr"]):
        val = "?" if s["value"] is None else hex(s["value"])
        print(
            f"  0x{s['addr']:06x} {s['mnem']:<8} 0x{s['offset']:02x}  {val:<10} {s['status']}"
        )
    print()
    if exempt:
        print(
            f"  {len(exempt)} store(s) exempted inside patched function bodies "
            f"(proved unreachable):"
        )
        for s in exempt:
            val = "?" if s["value"] is None else hex(s["value"])
            print(f"    0x{s['addr']:06x} +0x{s['offset']:02x} = {val}")
        print()
    for p in problems:
        print(f"  PROBLEM: {p}")
    if not problems:
        for file_off, _, replace, _, name in PATCHES:
            print(
                f"  patch OK: {name} @ file 0x{file_off:x} = {replace}; dead body unreachable"
            )
    print()
    print(f"  VERDICT: {'PASS — no NAND write capability remains' if ok else 'FAIL'}")
    print("=" * 88)
    print()


def audit(driver_path: str, load_addr: int = LOAD_ADDR_DEFAULT) -> list:
    """List candidate ERASE/PROGRAM issuing functions on an (unpatched) driver.

    For deriving patch sites on a new driver, NOT a safety proof: prove read-only
    safety with the gate (scan_nand_gate) on the patched result.
    """
    reader = _Bin(driver_path, load_addr)
    lines = run_objdump(driver_path, load_addr).splitlines()
    stores, _ = sweep(lines, reader)
    _, dangerous, _ = classify(stores)
    pros = prologues(lines)
    by_fn = {}
    for s in dangerous:
        by_fn.setdefault(enclosing(pros, s["addr"]), []).append(s)
    candidates = []
    for fn in sorted(by_fn, key=lambda x: (x is None, x)):
        candidates.append(
            {
                "file_offset": fn - load_addr if fn is not None else None,
                "load_addr": fn,
                "opcodes": sorted({s["value"] for s in by_fn[fn]}),
            }
        )
    return candidates


def main():
    ap = argparse.ArgumentParser(
        description="NAND read-only gate for the patched driver"
    )
    ap.add_argument("driver", help="path to the (patched) driver binary")
    ap.add_argument("--load-addr", type=lambda x: int(x, 16), default=LOAD_ADDR_DEFAULT)
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument(
        "--audit",
        action="store_true",
        help="list candidate ERASE/PROGRAM issuers (derive patch sites; not a safety proof)",
    )
    args = ap.parse_args()
    if args.audit:
        for c in audit(args.driver, args.load_addr):
            fo = (
                "file ???"
                if c["file_offset"] is None
                else f"file 0x{c['file_offset']:x}"
            )
            print(
                f"  {fo} (0x{c['load_addr']:x}): "
                + " ".join(hex(v) for v in c["opcodes"])
            )
        return
    try:
        scan_nand_gate(args.driver, args.load_addr, quiet=args.quiet)
    except GateFailedError as e:
        print(f"GATE FAILED: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
