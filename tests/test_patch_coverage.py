"""Check how the coverage report finds an executed block in the code of a patch."""

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import patch_coverage as pc  # noqa: E402

CODE = random.Random(1).randbytes(100)
STOCK = random.Random(2).randbytes(100)


class TestMatches(unittest.TestCase):
    def covered(self, start, end, memory=STOCK + CODE + STOCK):
        """The offsets in CODE that a block from start to end covers, with CODE at 100."""
        return pc.matches(CODE, memory[start - pc.AROUND:start], memory[start:end], memory[end:end + pc.AROUND])

    def test_a_block_covers_only_itself(self):
        self.assertEqual(self.covered(140, 144), set(range(40, 44)))

    def test_blocks_that_begin_or_end_in_stock_code(self):
        self.assertEqual(self.covered(90, 106), set(range(6)))
        self.assertEqual(self.covered(196, 210), set(range(96, 100)))
        self.assertEqual(self.covered(90, 210), set(range(100)))

    def test_the_same_bytes_elsewhere_do_not_count(self):
        self.assertEqual(self.covered(140, 144, STOCK + STOCK[:40] + CODE[40:44] + STOCK), set())

    def test_variables_next_to_the_code_can_change(self):
        self.assertEqual(self.covered(140, 144, STOCK + CODE[:44] + STOCK), set(range(40, 44)))


class TestInstructions(unittest.TestCase):
    def test_padding_and_constants_are_left_out(self):
        lines = [("10", "", "f"), ("10", "nop", ""), ("12", "jrc\tra", ""), ("14", "nop", ""), ("16", ".word\t1", ""),
                 ("1a", "", "g"), ("1a", "jr\tra", ""), ("1c", "nop", ""), ("1e", "nop", ""), ("20", "", "h"), ("20", "break\t7", "")]
        self.assertEqual(sorted(pc.instructions(lines)), [0x0, 0x2, 0xA, 0xC])


if __name__ == "__main__":
    unittest.main()
