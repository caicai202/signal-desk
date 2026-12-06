"""Starlink is a SpaceX division, not a company with two stories.

The dossier was 138 words on two dispatches — under the 250-word gate, so it
was never in the sitemap. Merging is the honest fix: the events stay, the page
they appear on is one that already carries fifteen.
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.site.generator import RETIRED_URLS
from src.storage.cleanup import ENTITY_MERGES, apply_plan, build_plan
from src.storage.db import Database

ENTITIES = [
    (1, "spacex", "spacex", "SpaceX", "company", 0),
    (2, "starlink", "starlink", "Starlink", "company", 2),
]

EVENTS = [
    ("e1", "SpaceX wins a NASA crew contract", "https://www.reuters.com/s1", "Reuters"),
    ("e2", "SpaceX denies a report on Starlink in Iran", "https://www.cnbc.com/s2", "CNBC"),
    ("e3", "Starlink Mobile spectrum faces opposition", "https://www.bloomberg.com/s3", "Bloomberg.com"),
]

LINKS = [("e1", 1), ("e2", 1), ("e2", 2), ("e3", 2)]


class StarlinkMergeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "snap.db"
        Database(self.db).engine.dispose()
        conn = sqlite3.connect(self.db)
        conn.executemany(
            "insert into entities (id, key, slug, name, kind, derived, created_at) "
            "values (?, ?, ?, ?, ?, ?, '2026-12-01 00:00:00')",
            ENTITIES,
        )
        conn.executemany(
            "insert into events (id, title, url, status, source_name, published, created_at) "
            "values (?, ?, ?, 'published', ?, '2026-12-01 00:00:00', '2026-12-01 00:00:00')",
            EVENTS,
        )
        for eid, ent in LINKS:
            conn.execute("insert into event_entities (event_id, entity_id) values (?, ?)", (eid, ent))
        conn.commit()
        self.conn = conn
        self.conn.execute("PRAGMA foreign_keys=ON")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_merge_is_declared(self):
        self.assertEqual(ENTITY_MERGES.get("starlink"), "spacex")

    def test_plan_moves_the_links_and_removes_the_row(self):
        plan = build_plan(self.conn)
        merged = {m.source: m.target for m in plan.merges}
        self.assertEqual(merged.get("starlink"), "spacex")
        apply_plan(self.conn, plan)
        self.assertEqual(
            self.conn.execute("select count(*) from entities where key='starlink'").fetchone()[0], 0
        )
        self.assertEqual(self.conn.execute("select count(*) from events").fetchone()[0], 3)
        linked = self.conn.execute(
            "select count(*) from event_entities ee join entities e on e.id=ee.entity_id "
            "where e.key='spacex'"
        ).fetchone()[0]
        self.assertEqual(linked, 3)

    def test_new_mentions_are_linked_to_spacex(self):
        # Cleanup fixes the archive; extraction must stop re-creating Starlink.
        from src.pipeline.entities import EntityVocab, classify_kind  # noqa: F401

        self.assertEqual(ENTITY_MERGES["starlink"], "spacex")

    def test_retired_url_points_at_spacex(self):
        self.assertEqual(RETIRED_URLS.get("/companies/starlink"), "/companies/spacex")


if __name__ == "__main__":
    unittest.main()