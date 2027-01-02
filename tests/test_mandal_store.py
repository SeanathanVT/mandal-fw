import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import adfu_dryrun
import player_patch
import repack
from mandal import store

STOCK = ROOT / "firmware" / "m3pl-20250704.fw"


class DataFolder(unittest.TestCase):
    """Gives each test its own data folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"XDG_DATA_HOME": tmp.name})
        env.start()
        self.addCleanup(env.stop)


class TestRecord(DataFolder):
    def test_data_dir(self):
        self.assertEqual(store.data_dir(), self.tmp / "mandal")
        self.assertEqual(store.data_dir().stat().st_mode & 0o777, 0o700)
        for value in ("", "relative"):
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": value, "HOME": str(self.tmp / "home")}):
                self.assertEqual(store.data_dir(), self.tmp / "home/.local/share/mandal")

    def test_save_and_load(self):
        self.assertEqual(store.load(), {})
        store.save({"installed": {"version": "é"}})
        self.assertEqual(store.load(), {"installed": {"version": "é"}})
        self.assertEqual([p.name for p in store.data_dir().iterdir()], ["state.json"])

    def test_damaged_record_is_an_error(self):
        for text in ("{", "[]"):
            (store.data_dir() / "state.json").write_text(text)
            with self.assertRaisesRegex(SystemExit, "state.json"):
                store.load()

    def test_unreadable_backup_file(self):
        for path in (self.tmp / "none.bin", self.tmp):
            with self.assertRaisesRegex(SystemExit, "error: cannot read .*%s" % path.name):
                store.add_backup(path, STOCK)


@unittest.skipUnless(STOCK.exists(), "needs firmware/m3pl-20250704.fw")
class TestBackup(DataFolder):
    @classmethod
    def setUpClass(cls):
        cls.db, _ = adfu_dryrun.load_stock(STOCK)
        cls.stock = repack.build_lfi(cls.db)
        apps = player_patch.stock_apps(STOCK.read_bytes())
        # decrypting takes seconds, so once is enough
        patch = mock.patch.object(player_patch, "stock_apps", lambda fw: apps)
        patch.start()
        cls.addClassCleanup(patch.stop)

    def add(self, data):
        path = self.tmp / "lfi_full.bin"
        path.write_bytes(data)
        return store.add_backup(path, STOCK)

    def refused(self, data, text):
        kept = self.add(self.stock)
        with self.assertRaisesRegex(SystemExit, text) as refusal:
            self.add(data)
        self.assertIn("\n\nYour earlier backup stays in use:\n" + kept["path"], str(refusal.exception))
        self.assertEqual(store.load()["backup"], kept)

    def changed(self, name, edit):
        files = [(n, edit(bytearray(b)) if n == name else b) for n, b in repack.lfi_device_files(self.stock)]
        return repack.build_lfi(self.db, files=files)

    def test_stock_backup_is_kept(self):
        kept = self.add(self.stock)
        self.assertEqual(kept, {"path": str(store.data_dir() / "backups" / (repack.sha256(self.stock) + ".bin")), "sha256": repack.sha256(self.stock)})
        self.assertEqual(Path(kept["path"]).read_bytes(), self.stock)
        self.assertEqual(store.load()["backup"], kept)

    def test_first_backup_of_a_patched_player(self):
        with self.assertRaises(SystemExit) as refusal:
            self.add(self.changed("MUSIC.AP", lambda data: bytes(len(data))))
        self.assertIn("\n\nIf you have a backup from before the patch, run: mandal backup --use PATH", str(refusal.exception))
        self.assertNotIn("backup", store.load())

    def test_patched_backup_is_refused(self):
        def edit(data):
            data[0x100] ^= 1
            return bytes(data)
        self.refused(self.changed("MUSIC.AP", edit), "already patched")

    def test_patched_version_text_is_refused(self):
        def edit(data):
            start, end = player_patch.version_span(data)
            data[start:end] = b"MDL-dev".ljust(end - start, b"\0")
            return bytes(data)
        self.refused(self.changed("CONFIG.BIN", edit), r"already patched .*\n.*System Info shows MDL-dev")

    def test_damaged_backup_is_refused(self):
        self.refused(self.stock[:-512], "damaged or incomplete")
        self.refused(b"short", "damaged or incomplete")
        broken = bytearray(self.stock)
        broken[-600] ^= 1
        self.refused(bytes(broken), "damaged or incomplete")
        struct.pack_into("<I", broken, 0, 0)
        self.refused(bytes(broken), "damaged or incomplete")


if __name__ == "__main__":
    unittest.main()
