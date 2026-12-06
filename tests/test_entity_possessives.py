"""Two production rows that shipped as wrong dossiers.

`/companies/huangs` published as a company called "Huang's" — Jensen Huang's
possessive, captured twice (straight and curly apostrophe) and rendered as a
subject. `/companies/lutnick` filed a sitting Commerce Secretary under
companies. Both are cleanup-plan corrections, so the plan is what gets tested.
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.storage.cleanup import apply_plan, build_plan
from src.storage.db import Database

ENTITIES = [
    # id, key, slug, name, kind, derived
    (1, "jensen huang", "jensen-huang", "Jensen Huang", "person", 0),
    (2, "huang's", "huangs", "Huang's", "company", 2),
    (3, "huang\u2019s", "huangs", "Huang\u2019s", "company", 2),
    (4, "lutnick", "lutnick", "Lutnick", "company", 2),
    (5, "trump", "trump", "Trump", "company", 2),
    (6, "nvidia", "nvidia", "Nvidia", "company", 0),
    (7, "warren", "warren", "Warren", "company", 2),
]

EVENTS = [
    ("e1", "Jensen Huang's brutal congressional hearing was just the start",
     "https://www.reuters.com/a1", "Reuters"),
    ("e2", "After 11 hours, Jensen Huang\u2019s hearing ended",
     "https://www.bloomberg.com/a2", "Bloomberg.com"),
    ("e3", "Lutnick reportedly backs out of Senate testimony on Nvidia",
     "https://www.reuters.com/a3", "Reuters"),
    ("e4", "Trump visits the TSMC plant in Phoenix",
     "https://www.cnbc.com/a4", "CNBC"),
]

LINKS = [
    ("e1", 1), ("e2", 1),
    ("e1", 2), ("e2", 2),        # straight-apostrophe possessive row
    ("e2", 3),                   # curly-apostrophe row, same slug
    ("e3", 4), ("e4", 5), ("e3", 7),
    ("e1", 6), ("e3", 6),
]


def make_db(path: Path) -> None:
    Database(path).engine.dispose()
    conn = sqlite3.connect(path)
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
    conn.close()


class PossessiveMergeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "snap.db"
        make_db(self.db)
        self.conn = sqlite3.connect(self.db)
        self.conn.execute("PRAGMA foreign_keys=ON")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def keys(self):
        return {row[0] for row in self.conn.execute("select key from entities")}

    def test_both_apostrophes_merge_into_the_person(self):
        plan = build_plan(self.conn)
        merged = {m.source: m.target for m in plan.merges}
        self.assertEqual(merged.get("huang's"), "jensen huang")
        self.assertEqual(merged.get("huang\u2019s"), "jensen huang")

    def test_apply_removes_the_company_dossier_and_keeps_the_events(self):
        apply_plan(self.conn, build_plan(self.conn))
        self.assertNotIn("huang's", self.keys())
        self.assertNotIn("huang\u2019s", self.keys())
        self.assertEqual(self.conn.execute("select count(*) from events").fetchone()[0], 4)
        # the hearing events now point at the person, not at a vanished row
        linked = self.conn.execute(
            "select count(*) from event_entities ee join entities e on e.id = ee.entity_id "
            "where e.key = 'jensen huang'"
        ).fetchone()[0]
        self.assertEqual(linked, 2)

    def test_office_holders_are_people_not_companies(self):
        plan = build_plan(self.conn)
        kinds = {r.key: r.new_kind for r in plan.reclassify}
        self.assertEqual(kinds.get("lutnick"), "person")
        self.assertEqual(kinds.get("trump"), "person")
        # Senator Warren: a bare surname that also names a rabbit colony.
        self.assertEqual(kinds.get("warren"), "person")

    def test_plan_is_idempotent(self):
        apply_plan(self.conn, build_plan(self.conn))
        again = build_plan(self.conn)
        self.assertEqual(
            [m.source for m in again.merges if m.source in {"huang's", "huang\u2019s"}], []
        )
        self.assertEqual([r.key for r in again.reclassify if r.key in {"lutnick", "trump"}], [])


if __name__ == "__main__":
    unittest.main()