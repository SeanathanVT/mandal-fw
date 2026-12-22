import sys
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


class TestParamIssuerExemption(unittest.TestCase):
    def test_fwscf654_param_issuers_are_exempt(self):
        # The two parameterized issuers live at file 0x056e0 / 0x056fe; their
        # UNRESOLVED +0x20 stores must be exempted, not counted as live.
        self.assertIn("fwscf654", nand_gate.PARAM_ISSUER_EXEMPT)
        self.assertEqual(nand_gate.PARAM_ISSUER_EXEMPT["fwscf654"], (0x056E0, 0x056FE))

    def test_exemption_does_not_leak_to_other_drivers(self):
        self.assertNotIn("fwscf644", nand_gate.PARAM_ISSUER_EXEMPT)
        self.assertNotIn("fwscf655", nand_gate.PARAM_ISSUER_EXEMPT)


class TestAudit(unittest.TestCase):
    def test_audit_exists_and_takes_driver_path(self):
        self.assertTrue(callable(nand_gate.audit))


if __name__ == "__main__":
    unittest.main()
