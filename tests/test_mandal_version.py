import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import mandal


class TestVersion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        patch = mock.patch.object(mandal, "ROOT", self.root)
        patch.start()
        self.addCleanup(patch.stop)

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                       cwd=self.root, check=True, capture_output=True)

    def release(self, tag):
        self.git("init", "--quiet")
        (self.root / "file").write_text("1")
        self.git("add", "file")
        self.git("commit", "-m", "1")
        self.git("tag", tag)

    def test_release(self):
        self.release("v0.7.0")
        self.assertEqual(mandal.version(), "0.7.0")

    def test_commits_after_a_release(self):
        self.release("v0.7.0")
        self.git("commit", "--allow-empty", "-m", "2")
        self.git("tag", "other")  # not a version
        self.git("commit", "--allow-empty", "-m", "3")
        self.assertEqual(mandal.version(), "0.7.0+2")

    def test_changed_files(self):
        self.release("v0.7.0")
        (self.root / "file").write_text("2")
        self.assertEqual(mandal.version(), "0.7.0+")

    def test_too_long_for_the_player(self):
        """System Info has room for 7 characters after MDL-."""
        self.release("v0.10.0")
        for _ in range(3):
            self.git("commit", "--allow-empty", "-m", "x")
        self.assertEqual(mandal.version(), "0.10.0+")

    def test_no_tags(self):
        self.assertEqual(mandal.version(), "dev")  # not a clone
        self.git("init", "--quiet")
        self.assertEqual(mandal.version(), "dev")


if __name__ == "__main__":
    unittest.main()
