"""Unit tests for the production-snapshot handling in scripts/build.py.

The audit renders a live archive. Three properties matter and two were wrong in
an earlier draft: the copy must contain transactions still sitting in the WAL,
the source must come out unchanged, and the temporary directory must not
survive the audit.
"""
import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.build import snapshot_database  # noqa: E402


class TestSnapshotDatabase(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.src = Path(self.tmp.name) / "signals.db"

    def tearDown(self):
        self.tmp.cleanup()

    def make_wal_db(self):
        conn = sqlite3.connect(self.src)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.execute("CREATE TABLE events (id TEXT)")
        conn.execute("INSERT INTO events VALUES ('committed-in-wal')")
        conn.commit()
        return conn

    def test_rows_committed_but_not_checkpointed_are_in_the_copy(self):
        """A bare copy2 of this file returns a database without these rows."""
        conn = self.make_wal_db()
        self.assertTrue(Path(str(self.src) + "-wal").exists(),
                        "fixture should have left data in the WAL")
        with snapshot_database(self.src) as snap:
            copy = sqlite3.connect(snap)
            rows = [r[0] for r in copy.execute("SELECT id FROM events")]
            copy.close()
        conn.close()
        self.assertEqual(rows, ["committed-in-wal"])

    def test_source_and_its_wal_are_unchanged(self):
        # The connection stays open: closing it would checkpoint the WAL and
        # delete the file, hiding exactly the state this test is about.
        conn = self.make_wal_db()

        def read():
            return {name: (self.src.parent / name).read_bytes()
                    for name in ("signals.db", "signals.db-wal")}

        before = read()
        with snapshot_database(self.src):
            pass
        after = read()
        conn.close()
        # Opening a WAL database even read-only creates an empty -shm index;
        # that is a read-side artefact, so the assertion is about the data files.
        self.assertEqual(after, before)

    def test_workdir_is_removed_afterwards(self):
        conn = self.make_wal_db()
        conn.close()
        with snapshot_database(self.src) as snap:
            workdir = Path(snap).parent
            self.assertTrue(workdir.is_dir())
        self.assertFalse(workdir.exists())

    def test_workdir_is_removed_when_the_block_raises(self):
        conn = self.make_wal_db()
        conn.close()
        with self.assertRaises(RuntimeError):
            with snapshot_database(self.src) as snap:
                workdir = Path(snap).parent
                raise RuntimeError("boom")
        self.assertFalse(workdir.exists())

    def test_path_with_uri_metacharacters_still_resolves(self):
        """`%`, `#` and spaces in a directory name must not become URI syntax.

        Windows forbids `?` in filenames, so the `%` case carries the weight:
        unescaped, `100%` becomes `100% <next byte>` once percent-decoded.
        """
        weird = Path(self.tmp.name) / "snap shots 100% #1"
        weird.mkdir()
        src = weird / "signals.db"
        conn = sqlite3.connect(src)
        conn.execute("CREATE TABLE events (id TEXT)")
        conn.execute("INSERT INTO events VALUES ('a')")
        conn.commit()
        conn.close()

        with snapshot_database(src) as snap:
            copy = sqlite3.connect(snap)
            rows = [r[0] for r in copy.execute("SELECT id FROM events")]
            copy.close()
        self.assertEqual(rows, ["a"])

    def test_missing_archive_fails_loudly(self):
        with self.assertRaises(SystemExit):
            with snapshot_database(Path(self.tmp.name) / "nope.db"):
                pass


if __name__ == "__main__":
    unittest.main()
