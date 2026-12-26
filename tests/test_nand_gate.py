import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import nand_gate


class TestClassify(unittest.TestCase):
    def test_reconfig_opcodes_are_safe(self):
        for op in (
            0x36,
            0x55,
            0x16,
            0x37,
            0xC55C,
            0xB3,
            0x5D26,
            0x17,
            0x04,
            0x19,
            0x38,
            0xA1,
            0x3B,
            0xB9,
            0x53,
            0xB6,
        ):
            safe, dangerous, unknown = nand_gate.classify(
                [{"offset": 0x20, "value": op}]
            )
            self.assertEqual((len(safe), len(dangerous), len(unknown)), (1, 0, 0))

    def test_a02_safe_opcodes_still_safe(self):
        for op in (0x3000, 0xFF, 0x90, 0x70, 0xEF):
            safe, dangerous, unknown = nand_gate.classify(
                [{"offset": 0x20, "value": op}]
            )
            self.assertEqual((len(safe), len(dangerous), len(unknown)), (1, 0, 0))

    def test_erase_program_are_dangerous(self):
        for op in (0xD060, 0x80):
            safe, dangerous, unknown = nand_gate.classify(
                [{"offset": 0x20, "value": op}]
            )
            self.assertEqual((len(safe), len(dangerous), len(unknown)), (0, 1, 0))

    def test_unrecognized_opcode_fails_closed(self):
        safe, dangerous, unknown = nand_gate.classify(
            [{"offset": 0x20, "value": 0x1234}]
        )
        self.assertEqual((len(safe), len(dangerous), len(unknown)), (0, 0, 1))

    def test_unresolved_opcode_fails_closed(self):
        safe, dangerous, unknown = nand_gate.classify([{"offset": 0x20, "value": None}])
        self.assertEqual((len(safe), len(dangerous), len(unknown)), (0, 0, 1))


class TestPatchDriver(unittest.TestCase):
    def test_patch_driver_noops_both_issuers(self):
        import tempfile, os

        with tempfile.TemporaryDirectory() as td:
            src, dst = os.path.join(td, "stock.bin"), os.path.join(td, "patched.bin")
            data = bytearray(b"\x00" * 0x6000)
            data[0x3FA0:0x3FA4] = bytes.fromhex("f0b587b0")
            data[0x4B44:0x4B48] = bytes.fromhex("70b53f4d")
            Path(src).write_bytes(bytes(data))
            nand_gate.patch_driver(src, dst)
            out = Path(dst).read_bytes()
            self.assertEqual(out[0x3FA0:0x3FA4].hex(), "01207047")
            self.assertEqual(out[0x4B44:0x4B48].hex(), "00207047")

    def test_patch_driver_rejects_unexpected_bytes(self):
        import tempfile, os

        with tempfile.TemporaryDirectory() as td:
            src, dst = os.path.join(td, "bad.bin"), os.path.join(td, "patched.bin")
            data = bytearray(b"\x00" * 0x6000)
            data[0x3FA0:0x3FA4] = bytes.fromhex("deadbeef")  # neither stock nor no-op
            data[0x4B44:0x4B48] = bytes.fromhex("70b53f4d")
            Path(src).write_bytes(bytes(data))
            with self.assertRaises(nand_gate.GateFailedError):
                nand_gate.patch_driver(src, dst)


def _movw(register, value):
    first = 0xF240 | (value >> 11 & 1) << 10 | value >> 12
    return struct.pack("<HH", first, (value >> 8 & 7) << 12 | register << 8 | value & 0xFF)


def _issuer(opcode, register=0x20):
    """Thumb code that stores an opcode in a NAND register, the command register by default, as the drivers do."""
    store = struct.pack("<H", 0x6001 | register << 4)
    code = b"\x10\xb5\x02\x48" + _movw(1, opcode) + store + b"\x10\xbd"  # push; ldr r0; movw r1; str r1,[r0,#register]; pop
    return code + struct.pack("<I", nand_gate.NAND_BASE)


# push {r4,lr}; mov r4,r0; ldr r1,[pc,#4]; str r4,[r1,#32]; pop {r4,pc}: the caller chooses the opcode
_PARAM_ISSUER = b"\x10\xb5\x04\x46\x01\x49\x0c\x62\x10\xbd\x00\x00" + struct.pack("<I", nand_gate.NAND_BASE)


@unittest.skipUnless(shutil.which("arm-none-eabi-objdump"), "needs arm-none-eabi-objdump")
class TestScan(unittest.TestCase):
    """The whole gate, on small synthetic drivers."""

    def driver(self, *pieces, name="fwscf644", patched=True):
        data = bytearray(0x6000)
        for at, stock, noop, _, _ in nand_gate.PATCHES:
            data[at : at + 4] = bytes.fromhex(noop if patched else stock)
        for at, piece in ((0x100, _issuer(0x3000)), *pieces):
            data[at : at + len(piece)] = piece
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / (name + ".bin")
        path.write_bytes(data)
        return str(path)

    def refused(self, reason, *pieces, **options):
        with self.assertRaisesRegex(nand_gate.GateFailedError, reason):
            nand_gate.scan_nand_gate(self.driver(*pieces, **options), quiet=True)

    def test_read_only_driver_passes(self):
        result = nand_gate.scan_nand_gate(self.driver(), quiet=True)
        self.assertEqual([(s["offset"], s["value"]) for s in result["safe"]], [(0x20, 0x3000)])

    def test_erase_program_and_unknown_opcodes_are_refused(self):
        self.refused("1 dangerous", (0x200, _issuer(0xD060)))
        self.refused("1 dangerous", (0x200, _issuer(0x80)))
        self.refused("1 unproven", (0x200, _issuer(0x1234)))

    def test_erase_and_program_arguments_are_refused(self):
        for register in nand_gate.ARG_OFFS:
            self.refused("1 dangerous", (0x200, _issuer(0x6068, register)))
        self.refused("1 dangerous", (0x200, _issuer(0x8585, 0x24)), (0x300, _issuer(0x1234, 0x24)))
        self.refused("1 dangerous", (0x200, _issuer(0x7565, 0x24)))

    def test_register_values_do_not_carry_over_to_the_next_function(self):
        push, ldr, store, pop = b"\x10\xb5", b"\x03\x48", b"\x01\x62", b"\x10\xbd"
        for name, code in (("return", pop + store + bytes(2)), ("prologue", push + store + pop)):
            with self.subTest(name):
                piece = push + ldr + _movw(1, 0x3000) + store + code + struct.pack("<I", nand_gate.NAND_BASE)
                stores = nand_gate.scan_nand_gate(self.driver((0x200, piece)), quiet=True)["stores"]
                self.assertEqual([s["addr"] & 0xFFF for s in stores], [0x108, 0x208])

    def test_command_line_exit_code(self):
        for opcode, code in ((0x3000, 0), (0xD060, 1)):
            path = self.driver((0x200, _issuer(opcode)))
            result = subprocess.run([sys.executable, nand_gate.__file__, path], capture_output=True, text=True, check=False)
            self.assertEqual((result.returncode, "VERDICT: PASS" in result.stdout), (code, code == 0))

    def test_unpatched_or_short_driver_is_refused(self):
        self.refused("2 patch/reachability", patched=False)
        path = Path(self.driver())
        path.write_bytes(path.read_bytes()[:0x4B46])
        with self.assertRaisesRegex(nand_gate.GateFailedError, "1 patch/reachability"):
            nand_gate.scan_nand_gate(str(path), quiet=True)
        with self.assertRaisesRegex(nand_gate.GateFailedError, "out of range"):
            nand_gate.patch_driver(str(path), str(path))

    def test_issuer_inside_a_patched_body_is_exempt_until_something_reaches_it(self):
        body = (0x4000, _issuer(0xD060))
        self.assertEqual(len(nand_gate.scan_nand_gate(self.driver(body), quiet=True)["exempt"]), 1)
        self.refused("1 patch/reachability", body, (0x3F00, b"\x7e\xe0"))  # b.n 0x4000
        self.refused("1 patch/reachability", body, (0x300, struct.pack("<I", nand_gate.LOAD_ADDR_DEFAULT + 0x4001)))

    def test_driver_without_the_nand_base_is_refused(self):
        self.refused("cannot prove anything", (0x100, bytes(16)))

    def test_parameterized_issuers_are_exempt_only_in_fwscf654(self):
        for at in (0x56E0, 0x56FE):
            with self.subTest(hex(at)):
                # The literal must be word-aligned, so pad the second site by one halfword.
                piece = _PARAM_ISSUER if at % 4 == 0 else b"\x10\xb5\x04\x46\x01\x49\x0c\x62\x10\xbd" + _PARAM_ISSUER[-4:]
                scan = nand_gate.scan_nand_gate(self.driver((at, piece), name="fwscf654"), quiet=True)
                self.assertEqual(len(scan["exempt"]), 1)
                self.refused("1 unproven", (at, piece), name="fwscf655")
        self.refused("1 unproven", (0x200, _PARAM_ISSUER), name="fwscf654")

    def test_audit_lists_the_issuers(self):
        found = nand_gate.audit(self.driver((0x200, _issuer(0xD060)), (0x300, _issuer(0x80))))
        self.assertEqual([(c["file_offset"], c["opcodes"]) for c in found], [(0x200, [0xD060]), (0x300, [0x80])])


if __name__ == "__main__":
    unittest.main()
