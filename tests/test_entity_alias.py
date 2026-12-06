"""An alias resolves to its subject at extraction time.

Cleanup can merge a row that already exists, but the next run would simply
create it again — extraction runs after reconcile, and it is the renderer that
follows. Starlink therefore has to resolve to SpaceX before the row is written,
or the two-story stub comes back on every build.
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.config import Settings
from src.pipeline.entities import entity_vocab
from src.storage.db import Database


class AliasExtractionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.settings = Settings.load()
        self.db = Database(self.dir / "alias.db")

    def tearDown(self):
        self.db.engine.dispose()
        self.tmp.cleanup()

    def extractor(self):
        from src.pipeline.entities import EntityExtractor

        return EntityExtractor(self.settings, self.db)

    def test_config_declares_the_alias(self):
        self.assertEqual(entity_vocab(force=True).aliases.get("starlink"), "SpaceX")

    def test_mention_is_persisted_under_the_subject(self):
        mentions = self.extractor().extract(
            "Musk's push to acquire Starlink Mobile spectrum faces opposition from "
            "Ukrainian-American groups, and Starlink criticized the report.",
            "Bloomberg.com",
        )
        names = {m.name for m in mentions}
        self.assertIn("SpaceX", names)
        self.assertNotIn("Starlink", names)

    def test_one_subject_is_listed_once(self):
        mentions = self.extractor().extract(
            "SpaceX denied a report that Iran used Starlink terminals, saying the claim "
            "was false and that Starlink service was never enabled there.",
            "Reuters",
        )
        ids = [m.db_id for m in mentions]
        self.assertEqual(len(ids), len(set(ids)))

    def test_no_starlink_row_is_created(self):
        self.extractor().extract(
            "Musk's push to acquire Starlink Mobile spectrum faces opposition from "
            "Ukrainian-American groups, and Starlink criticized the report.",
            "Bloomberg.com",
        )
        conn = sqlite3.connect(self.dir / "alias.db")
        keys = {row[0] for row in conn.execute("select key from entities")}
        conn.close()
        self.assertIn("spacex", keys)
        self.assertNotIn("starlink", keys)


if __name__ == "__main__":
    unittest.main()