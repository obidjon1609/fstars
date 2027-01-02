import os
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from database.volume_launch import launch, prepare


@unittest.skipUnless(os.name == "posix", "Linux volume permissions")
class VolumeLaunchTests(unittest.TestCase):
    def test_sqlite_and_wal_contents_survive_repeated_setup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "bot.db"
            conn = sqlite3.connect(db)
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("CREATE TABLE orders(id INTEGER)")
                conn.execute("INSERT INTO orders VALUES(123)")
                conn.commit()
                extra = root / "unrelated"
                extra.touch()
                extra.chmod(0o644)
                before = {p: p.read_bytes() for p in root.iterdir()}
                for _ in range(2):
                    prepare(root, os.getuid(), os.getgid())
                    self.assertEqual(before, {p: p.read_bytes() for p in root.iterdir()})
                    self.assertEqual(stat.S_IMODE(db.stat().st_mode), 0o600)
                    self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)
                    self.assertEqual(stat.S_IMODE(extra.stat().st_mode), 0o644)
                # A SQLite read can update the -shm read marks. Query after both byte comparisons.
                self.assertEqual(conn.execute("SELECT id FROM orders").fetchone(), (123,))
            finally:
                conn.close()

    def test_unsafe_file_links_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            other = root / "other"
            other.write_bytes(b"unchanged")
            (root / "bot.db").symlink_to(other)
            with self.assertRaises(OSError):
                prepare(root, os.getuid(), os.getgid())
            self.assertEqual(other.read_bytes(), b"unchanged")

    def test_no_unguarded_start(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(RuntimeError):
            launch()

    def test_drop_privileges_before_starting_bot(self):
        user = SimpleNamespace(pw_uid=10001, pw_gid=10001, pw_dir="/home/fstars")
        with patch.dict(os.environ, RAILWAY_VOLUME_MOUNT_PATH="/data", RAILWAY_VOLUME_ID="disk",
                        DB_PATH="/data/bot.db", FSTARS_PROTECT_DB="1"), \
                patch("pwd.getpwnam",return_value=user), patch("database.volume_launch.prepare") as setup, \
                patch("database.volume_launch.os") as system, patch("database.volume_launch.tempfile.TemporaryFile"):
            system.environ = dict(os.environ)
            system.geteuid.side_effect = [0,10001]
            system.getegid.return_value = 10001
            launch()
            setup.assert_called_once_with(Path("/data"),10001,10001)
            steps = [call[0] for call in system.method_calls]
            self.assertLess(steps.index("setgroups"), steps.index("setgid"))
            self.assertLess(steps.index("setgid"), steps.index("setuid"))
            self.assertLess(steps.index("setuid"), steps.index("execv"))
