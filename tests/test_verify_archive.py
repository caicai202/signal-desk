"""Guard tests for scripts/verify_archive.py.

Run:  .venv/Scripts/python.exe -m unittest discover -s tests

The archive is what daily.yml caches as the site's entire memory, so this
script is the last line of defence before a snapshot replaces the last good
one. The case that matters is a hot rollback journal: the previous process was
killed mid-commit, so the pages needed to undo that transaction are in
``signals.db-journal`` — a path the cache does not carry. A file copied in that
state cannot be repaired afterwards by anything downstream, so it has to be
repaired (by opening it) before it is cached.
"""

import contextlib
import io
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from src.storage.db import Database  # noqa: E402
from verify_archive import main, sidecars, verify  # noqa: E402


def make_archive(path: Path) -> None:
    """Real schema through the ORM, then one committed event."""
    Database(path).engine.dispose()
    con = sqlite3.connect(path)
    con.execute(
        "insert into events (id, title, url, status, source_name, published, created_at) "
        "values ('e1', 'keep me', 'https://example.com/1', 'published', 'Reuters', "
        "'2026-12-02', '2026-12-02')"
    )
    con.commit()
    con.close()


class ArchiveTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.db = self.dir / "signals.db"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def counts(self) -> tuple[int, int, int]:
        con = sqlite3.connect(self.db)
        try:
            return con.execute(
                "select (select count(*) from events), (select count(*) from entities),"
                " (select count(*) from event_entities)"
            ).fetchone()
        finally:
            con.close()


class TestHealthyArchive(ArchiveTestCase):
    def test_clean_archive_is_accepted(self):
        make_archive(self.db)
        ok, notes = verify(self.db)
        self.assertTrue(ok, notes)
        self.assertTrue(any("integrity_check=ok" in n for n in notes), notes)
        self.assertTrue(any("1/0/0" in n for n in notes), notes)

    def test_missing_archive_is_not_an_error(self):
        # A purge run has no archive to cache; that must not fail the build.
        ok, notes = verify(self.db)
        self.assertTrue(ok, notes)
        self.assertTrue(any("不存在" in n for n in notes), notes)

    def test_main_returns_zero_for_a_healthy_archive(self):
        make_archive(self.db)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["verify_archive.py", str(self.db)]), 0)


class TestDamagedArchive(ArchiveTestCase):
    def test_malformed_b_tree_page_is_rejected(self):
        make_archive(self.db)
        # Offset 100 is the b-tree page header of page 1 (sqlite_master); an
        # impossible page type makes every read of the schema fail. Zeroing
        # unused bytes elsewhere would not do: SQLite does not checksum pages.
        with self.db.open("r+b") as fh:
            fh.seek(100)
            fh.write(b"\xff")
        ok, notes = verify(self.db)
        self.assertFalse(ok, notes)

    def test_dangling_foreign_key_is_rejected(self):
        make_archive(self.db)
        con = sqlite3.connect(self.db)
        con.execute("PRAGMA foreign_keys=OFF")
        con.execute("insert into event_entities (event_id, entity_id) values ('e1', 999999)")
        con.commit()
        con.close()
        ok, notes = verify(self.db)
        self.assertFalse(ok, notes)
        self.assertTrue(any("foreign_key_check" in n for n in notes), notes)

    def test_not_a_database_is_rejected(self):
        self.db.write_bytes(b"this is not a sqlite file" * 64)
        ok, notes = verify(self.db)
        self.assertFalse(ok, notes)

    def test_main_returns_one_for_a_damaged_archive(self):
        self.db.write_bytes(b"this is not a sqlite file" * 64)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["verify_archive.py", str(self.db)]), 1)


class TestHotJournal(ArchiveTestCase):
    """Kill a writer mid-transaction, then prove the guard repairs the file."""

    def _kill_mid_transaction(self) -> None:
        child = r"""
import os, sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.execute("PRAGMA cache_size=8")
con.execute("BEGIN IMMEDIATE")
insert = ("insert into events (id, title, url, status, source_name, published, created_at) "
          "values (?, 't', ?, 'published', 'X', '2026-12-02', '2026-12-02')")
for i in range(20000):
    con.execute(insert, (f"x{i}", f"https://example.com/dirty/{i}"))
os._exit(9)   # no commit, no close, no rollback — a SIGKILL in all but name
"""
        proc = subprocess.run(
            [sys.executable, "-c", child, str(self.db)], capture_output=True, text=True
        )
        self.assertEqual(proc.returncode, 9, proc.stderr[-500:])

    def test_hot_journal_exists_and_is_rolled_back(self):
        make_archive(self.db)
        self._kill_mid_transaction()

        journal = sidecars(self.db)
        self.assertTrue(journal, "没有复现出 hot journal，测试前提不成立")
        self.assertEqual(journal[0].name, "signals.db-journal")
        self.assertGreater(journal[0].stat().st_size, 0)

        ok, notes = verify(self.db)
        self.assertTrue(ok, notes)
        # The guard must say it saw the journal, not silently ignore it.
        self.assertTrue(any("旁路文件" in n for n in notes), notes)
        # Uncommitted work is gone; the last commit is intact.
        self.assertEqual(self.counts(), (1, 0, 0))
        self.assertEqual(sidecars(self.db), [])


if __name__ == "__main__":
    unittest.main()
