#!/usr/bin/env python3
"""Find instructions of the patches that no test runs in an emulator. run_tests.sh uses it.

Usage: patch_coverage.py run DIR TEST   run one test like `python3 -m unittest TEST`, and note in DIR what ran
       patch_coverage.py report DIR     list the instructions that never ran, and fail if there are any
"""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import module_adfu  # noqa: E402
import module_patch as mp  # noqa: E402
import player_patch as pp  # noqa: E402

NO_RETURN = ("jrc", "b", "b.n", "b.w", "bx", "pop", "ldmia.w")  # the jumps without a delay slot
AROUND = 24  # bytes on each side of a block that tell it from a similar one
UNREACHABLE = {
    # GCC keeps a branch for a loop that ends early and yet has handled every item.
    ("avrcp.c", "serve_settings", "b"), ("avrcp-debug.c", "serve_settings", "b"),
    # GCC 16 keeps one for a request that is neither of the two that pass check().
    ("browse.c", "answer", "b"),
}
MODULE_CODE = ((mp.CODE_STUB, mp.CODE_END), (mp.SELF_TEST, mp.SELF_TEST_END), (module_adfu.PROGRAM, module_adfu.REQUEST))


def run(folder, test):
    import unicorn

    real, blocks = unicorn.Uc, set()

    def watched(arch, *args):
        uc, seen = real(arch, *args), set()
        start = uc.emu_start

        def block(uc, address, size, _):
            if (address, size) not in seen:
                seen.add((address, size))
                if arch == unicorn.UC_ARCH_MIPS and 0x80000000 <= address < 0xC0000000:
                    address &= 0x1FFFFFFF  # mem_read takes the physical address
                parts = []
                for at, length in ((address - AROUND, AROUND), (address, size), (address + size, AROUND)):
                    try:
                        parts.append(uc.mem_read(at, length).hex())
                    except unicorn.UcError:  # the edge of the mapped memory
                        parts.append("")
                blocks.add(tuple(parts))

        # The module's own code is slow to watch, and some of its tests run hundreds of millions of instructions.
        ranges = [(a & mask, b & mask) for a, b in MODULE_CODE for mask in (0xFFFFFFFF, 0x1FFFFFFF)] if arch == unicorn.UC_ARCH_MIPS else [(1, 0)]

        def first_start(*args, **options):  # a hook fixes the CPU model, which a test sets before it starts
            uc.emu_start = start
            for begin, end in ranges:
                uc.hook_add(unicorn.UC_HOOK_BLOCK, block, begin=begin, end=end)
            return start(*args, **options)

        uc.emu_start = first_start
        return uc

    unicorn.Uc = watched
    passed = unittest.main(module=None, argv=["unittest", test], exit=False).result.wasSuccessful()
    (Path(folder) / (test + ".json")).write_text(json.dumps(sorted(blocks)))
    return not passed


def pieces():
    """{(source, code): {offset: instruction}} for everything the tools compile or assemble."""
    out, real = {}, subprocess.run

    def spy(command, **options):
        result = real(command, **options)
        tool = Path(command[0]).name.rpartition("-")
        if tool[2] in ("gcc", "as"):
            spy.source = Path(command[-3]).name
        if tool[2] == "ld" or command[0] == "arm-none-eabi-as":
            listing = real([tool[0] + "-objdump", "-d", command[-1]], check=True, capture_output=True, text=True).stdout
            for section in listing.split("Disassembly of section ")[1:]:
                name = section.split(":")[0]
                with tempfile.NamedTemporaryFile() as raw:
                    real([tool[0] + "-objcopy", "-O", "binary", "-j", name, command[-1], raw.name], check=True)
                    code = Path(raw.name).read_bytes()
                lines = re.findall(r"^ *([0-9a-f]+)(?::\t[0-9a-f ]+\t(.*)| <(.*)>:)$", section, re.M)
                out[spy.source, code] = instructions(lines)
        return result

    with mock.patch.object(subprocess, "run", spy):
        stock, matrix = mp.STOCK.read_bytes(), json.loads(mp.MATRIX.read_text())["columns"]
        for image in ("dump", "avrcp", "avrcp-debug"):
            mp.build(stock, matrix, image, 0x70701)
        mp.compile_patch(module_adfu.SOURCE, module_adfu.PROGRAM, "read_flash", ())
        for name, data in pp.stock_apps((ROOT / "firmware" / "m3pl-20250704.fw").read_bytes()).items():
            pp.patch(name, data)
    return out


def instructions(lines):
    """{offset: "function  instruction"} of a disassembly, without the ones that cannot run."""
    found, function, start, code = {}, "", None, []
    for address, text, label in lines:
        start = int(address, 16) if start is None else start
        function = label or function
        name = "" if text.startswith(".") else "zeros" if text == "movs\tr0, r0" else text.partition("\t")[0]
        code.append((int(address, 16) - start, function, name))
        if code[-1][2]:
            found[code[-1][0]] = "%-20s %s" % (function, text)
    code.append((0, "", ""))
    for (_, _, jump), (_, _, slot), (offset, _, name), (_, _, following) in zip(code, code[1:], code[2:], code[3:]):
        if name == "break" or is_padding(jump, slot, name, following):  # GCC uses break for division by zero: every divisor is a constant
            del found[offset]
    return found


def is_padding(jump, slot, name, following):
    """Whether an instruction only fills the space after a jump. A jump named jr also runs the one after it."""
    return (name == "zeros" or name == "nop" and not following) and (slot in ("", *NO_RETURN) or jump == "jr")


def matches(code, before, block, after):
    """The offsets in the code that a block covers. A short block also needs the right bytes on one side.
    The other side can differ, since the guard keeps variables next to its code."""
    whole, left, right, short = before + block + after, len(before), len(before + block), min(len(code), 12)
    starts = {whole.find(code[:short]), whole.find(code[-short:]) + short - len(code)}  # the block can begin or end in stock code
    at = code.find(block)
    while at >= 0:
        starts.add(left - at)
        at = code.find(block, at + 1)

    def same(a, b, start):
        """How many bytes from a to b belong to the code, if they are all equal."""
        a, b = max(a, start, 0), min(b, start + len(code))
        return max(0, b - a) if whole[a:b] == code[a - start:b - start] else 0

    return {i for start in starts if (n := same(left, right, start)) and (n >= AROUND or n == len(code) or same(0, left, start) or same(right, len(whole), start))
            for i in range(max(0, left - start), min(len(code), right - start))}


def report(folder):
    blocks = {tuple(map(bytes.fromhex, b)) for f in Path(folder).glob("*.json") for b in json.loads(f.read_text())}
    missing = total = 0
    for (source, code), listing in pieces().items():
        ran = {i for b in blocks for i in matches(code, *b)}
        for offset, text in listing.items():
            if offset not in ran and (source, *text.split()[:2]) in UNREACHABLE:
                continue
            total += 1
            if offset not in ran:
                missing += 1
                print("never ran: %-14s %#06x  %s" % (source, offset, text))
    print("coverage: %d of %d patch instructions ran" % (total - missing, total))
    return missing or not total


if __name__ == "__main__":
    sys.exit(bool({"run": run, "report": report}[sys.argv[1]](*sys.argv[2:])))
