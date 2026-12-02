"""Cleanup planner tests. Stdlib unittest only — no extra dependencies.

Run:  .venv/Scripts/python.exe -m unittest discover -s tests -v
"""

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.pipeline.entities import is_publishable_entity  # noqa: E402
from src.storage.cleanup import (  # noqa: E402
    NewEntity,
    Plan,
    Reclassify,
    apply_plan,
    build_plan,
    expected_counts,
    restore_undo,
)
from src.storage.db import Database  # noqa: E402

ENTITIES = [
    # id, key, slug, name, kind, derived
    (1, "chips", "chips", "chips", "topic", 0),
    (2, "chip", "chip", "Chip", "company", 1),
    (3, "nvidia", "nvidia", "Nvidia", "company", 0),
    (4, "board", "board", "Board", "company", 1),
    (5, "musk", "musk", "Musk", "company", 1),
    (6, "beijing", "beijing", "Beijing", "company", 1),
    (7, "nuvacore", "nuvacore", "Nuvacore", "company", 1),
]

EVENTS = [
    # id, title, url, source_name
    ("e1", "Nvidia ships new chips to China", "https://www.reuters.com/a1", "Reuters"),
    ("e2", "Chip demand lifts Nvidia orders", "https://www.reuters.com/a2", "Reuters"),
    ("e3", "Chip startup Nuvacore valued at $2.2 billion", "https://www.bloomberg.com/a3", "Bloomberg.com"),
    ("e4", "Chip startup Nuvacore valued at $2.2 billion",
     "https://news.google.com/rss/articles/CBMi123?oc=5", "Bloomberg.com"),
    ("e5", "Beijing weighs new export rules", "https://www.reuters.com/a5", "Reuters"),
]

LINKS = [
    # event_id, entity_id
    ("e1", 1), ("e2", 1),
    ("e1", 2), ("e2", 2), ("e3", 2), ("e4", 2),
    ("e3", 3), ("e4", 3),
    ("e4", 7),
    ("e1", 4), ("e5", 4),
    ("e5", 5), ("e5", 6),
]


def make_db(path: Path) -> None:
    """Create the real schema through the ORM, then seed rows with sqlite3."""
    Database(path).engine.dispose()
    conn = sqlite3.connect(path)
    conn.executemany(
        "insert into entities (id, key, slug, name, kind, derived, created_at) "
        "values (?, ?, ?, ?, ?, ?, '2026-11-30 00:00:00')",
        ENTITIES,
    )
    conn.executemany(
        "insert into events (id, title, url, status, source_name, published, created_at) "
        "values (?, ?, ?, 'published', ?, '2026-11-30 00:00:00', '2026-11-30 00:00:00')",
        EVENTS,
    )
    for eid, ent in LINKS:
        conn.execute("insert into event_entities (event_id, entity_id) values (?, ?)", (eid, ent))
    conn.execute(
        "insert into briefs (entity_key, title, body, event_count, generated_at, model) "
        "values ('chip', 'Chip: a sector', 'body', 3, '2026-11-30 00:00:00', 'test')"
    )
    conn.commit()
    conn.close()


class CleanupTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.db = self.dir / "snap.db"
        make_db(self.db)
        self.conn = sqlite3.connect(self.db)
        self.conn.execute("PRAGMA foreign_keys=ON")

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def counts(self):
        return {
            "events": self.conn.execute("select count(*) from events").fetchone()[0],
            "entities": self.conn.execute("select count(*) from entities").fetchone()[0],
            "links": self.conn.execute("select count(*) from event_entities").fetchone()[0],
        }


class TestPlan(CleanupTestCase):
    def test_plan_is_read_only(self):
        before = self.counts()
        build_plan(self.conn)
        self.assertEqual(self.counts(), before)

    def test_generic_entity_is_dropped(self):
        plan = build_plan(self.conn)
        self.assertIn("board", [d.key for d in plan.drops])

    def test_curated_entity_is_never_dropped(self):
        plan = build_plan(self.conn)
        dropped = {d.key for d in plan.drops}
        self.assertNotIn("chips", dropped)
        self.assertNotIn("nvidia", dropped)

    def test_concept_pair_merges_even_when_kinds_differ(self):
        # "Chip" is a mislabelled discovery; the curated "chips" topic wins.
        plan = build_plan(self.conn)
        self.assertEqual([(m.source, m.target) for m in plan.merges], [("chip", "chips")])
        self.assertNotIn("chip", [d.key for d in plan.drops])

    def test_place_and_person_get_new_kind(self):
        plan = build_plan(self.conn)
        kinds = {r.key: r.new_kind for r in plan.reclassify}
        self.assertEqual(kinds.get("beijing"), "topic")
        self.assertEqual(kinds.get("musk"), "person")
        # curated rows keep their hand-set kind
        self.assertNotIn("chips", kinds)

    def test_redirect_duplicate_is_planned(self):
        plan = build_plan(self.conn)
        self.assertEqual(len(plan.event_merges), 1)
        m = plan.event_merges[0]
        self.assertEqual(m.drop_id, "e4")
        self.assertEqual(m.keep_id, "e3")
        self.assertEqual(m.links, 3)

    def test_same_headline_different_publisher_is_not_merged(self):
        self.conn.execute(
            "insert into events (id, title, url, status, source_name) values "
            "('e6', 'Chip startup Nuvacore valued at $2.2 billion', 'https://axios.com/x', 'published', 'Axios')"
        )
        plan = build_plan(self.conn)
        self.assertEqual([m.drop_id for m in plan.event_merges], ["e4"])


class TestApply(CleanupTestCase):
    def test_apply_moves_links_without_duplicates(self):
        plan = build_plan(self.conn)
        apply_plan(self.conn, plan)
        rows = self.conn.execute(
            "select event_id from event_entities where entity_id = "
            "(select id from entities where key='chips') order by event_id"
        ).fetchall()
        self.assertEqual([r[0] for r in rows], ["e1", "e2", "e3"])
        self.assertEqual(
            self.conn.execute("select count(*) from entities where key='chip'").fetchone()[0], 0
        )

    def test_apply_counts_match_expectation(self):
        plan = build_plan(self.conn)
        expected = expected_counts(self.conn, plan)
        after = apply_plan(self.conn, plan)
        self.assertEqual(after, expected)
        self.assertEqual(after["events"], 4)  # e4 collapsed into e3
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_events_survive_entity_drop(self):
        plan = build_plan(self.conn)
        apply_plan(self.conn, plan)
        # the Board-only event is still published, just no longer linked
        self.assertEqual(
            self.conn.execute("select count(*) from events where id='e5'").fetchone()[0], 1
        )

    def test_brief_follows_the_merge(self):
        plan = build_plan(self.conn)
        apply_plan(self.conn, plan)
        rows = self.conn.execute("select entity_key, event_count from briefs").fetchall()
        self.assertEqual(rows, [("chips", 3)])

    def test_duplicate_event_links_carry_over(self):
        plan = build_plan(self.conn)
        apply_plan(self.conn, plan)
        ent = self.conn.execute(
            "select count(*) from event_entities where event_id='e3' and entity_id=7"
        ).fetchone()[0]
        self.assertEqual(ent, 1)

    def test_undo_restores_everything(self):
        plan = build_plan(self.conn)
        before = self.counts()
        undo_path = self.dir / "undo.json"
        apply_plan(self.conn, plan, undo_path=undo_path)
        restore_undo(self.conn, json.loads(undo_path.read_text(encoding="utf-8")))
        self.assertEqual(self.counts(), before)
        self.assertEqual(
            self.conn.execute("select count(*) from entities where key='chip'").fetchone()[0], 1
        )
        # kind corrections and the re-keyed brief have to come back too
        kinds = dict(self.conn.execute("select key, kind from entities").fetchall())
        self.assertEqual(kinds["beijing"], "company")
        self.assertEqual(kinds["musk"], "company")
        self.assertEqual(
            [r[0] for r in self.conn.execute("select entity_key from briefs").fetchall()], ["chip"]
        )

    def test_failed_plan_rolls_back_completely(self):
        plan = build_plan(self.conn)
        # kind is NOT NULL: this raises halfway through the transaction
        plan.reclassify.append(Reclassify("beijing", "Beijing", "company", None, "broken"))
        before = self.counts()
        with self.assertRaises(Exception):
            apply_plan(self.conn, plan)
        self.assertEqual(self.counts(), before)
        self.assertEqual(
            self.conn.execute("select kind from entities where key='beijing'").fetchone()[0],
            "company",
        )

    def test_empty_plan_is_a_noop(self):
        before = self.counts()
        after = apply_plan(self.conn, Plan())
        self.assertEqual(after, before)
        self.assertEqual(self.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_expected_counts_leaves_no_trace(self):
        plan = build_plan(self.conn)
        before = self.counts()
        expected_counts(self.conn, plan)
        self.assertEqual(self.counts(), before)
        self.assertFalse(self.conn.in_transaction)


class TestNewEntityAdditions(CleanupTestCase):
    """Stage 5 adds the missing subject inside the deletion transaction.

    "Rival" and "Decagon" were in headlines but not in the database. Creating
    them in a second write would leave the archive briefly without either the
    junk row or its replacement, so additions are part of the same Plan — and
    part of the same undo.
    """

    def _plan(self, key="rival", slug="rival", name="Rival"):
        return Plan(additions=[
            NewEntity(
                key=key, slug=slug, name=name, kind="company", derived=2,
                event_ids=["e3"], reason="原文主体缺失，方案 B 补充",
            )
        ])

    def test_additions_alone_make_the_plan_non_empty(self):
        self.assertFalse(self._plan().empty)
        self.assertEqual(len(self._plan().as_dict()["additions"]), 1)

    def test_entity_and_link_are_created_with_the_agreed_grade(self):
        plan = self._plan()
        before = self.counts()
        expected = expected_counts(self.conn, plan)
        after = apply_plan(self.conn, plan)
        self.assertEqual(after, expected)
        self.assertEqual(after["entities"], before["entities"] + 1)
        self.assertEqual(after["links"], before["links"] + 1)
        row = self.conn.execute(
            "select slug, name, kind, derived from entities where key='rival'"
        ).fetchone()
        self.assertEqual(row, ("rival", "Rival", "company", 2))
        linked = self.conn.execute(
            "select event_id from event_entities where entity_id = "
            "(select id from entities where key='rival')"
        ).fetchall()
        self.assertEqual(linked, [("e3",)])

    def test_one_event_does_not_publish_the_new_entity(self):
        apply_plan(self.conn, self._plan())
        self.assertFalse(is_publishable_entity("Rival", 2, 1))
        self.assertTrue(is_publishable_entity("Rival", 2, 2))

    def test_undo_removes_the_added_entity_and_its_link(self):
        before = self.counts()
        undo_path = self.dir / "add_undo.json"
        apply_plan(self.conn, self._plan(), undo_path=undo_path)
        restore_undo(self.conn, json.loads(undo_path.read_text(encoding="utf-8")))
        self.assertEqual(self.counts(), before)
        self.assertEqual(
            self.conn.execute("select count(*) from entities where key='rival'").fetchone()[0], 0
        )

    def test_duplicate_key_aborts_without_writing(self):
        before = self.counts()
        with self.assertRaises(RuntimeError):
            apply_plan(self.conn, self._plan(key="nvidia", slug="newslug", name="Nvidia"))
        self.assertEqual(self.counts(), before)

    def test_duplicate_slug_aborts_without_writing(self):
        before = self.counts()
        with self.assertRaises(RuntimeError):
            apply_plan(self.conn, self._plan(key="newkey", slug="nvidia", name="Rival"))
        self.assertEqual(self.counts(), before)


class TestProductAndHoldAreSeparateFromDeletion(unittest.TestCase):
    """A product is reclassified, a held row is untouched, a junk row is dropped.

    These three outcomes used to be one number in the plan output, which made
    "we deleted 7 entities" and "we fixed 7 kinds" read the same.
    """

    ENTITIES = [
        (1, "chatgpt", "chatgpt", "ChatGPT", "company", 1),
        (2, "chat", "chat", "Chat", "company", 1),
        (3, "belgium", "belgium", "Belgium", "company", 1),
        (4, "board", "board", "Board", "company", 1),
    ]
    EVENTS = [
        ("e1", "ChatGPT hits a usage limit", "https://www.reuters.com/p1", "Reuters"),
        ("e2", "Chat and Work merge", "https://www.reuters.com/p2", "Reuters"),
        ("e3", "Data centres in Belgium", "https://www.reuters.com/p3", "Reuters"),
        ("e4", "Board ties complicate a merger", "https://www.reuters.com/p4", "Reuters"),
    ]
    LINKS = [("e1", 1), ("e2", 2), ("e3", 3), ("e4", 4)]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "signals.db"
        Database(self.path).engine.dispose()
        conn = sqlite3.connect(self.path)
        conn.executemany(
            "insert into entities (id, key, slug, name, kind, derived, created_at) "
            "values (?, ?, ?, ?, ?, ?, '2026-12-01 00:00:00')",
            self.ENTITIES,
        )
        conn.executemany(
            "insert into events (id, title, url, status, source_name, published, created_at) "
            "values (?, ?, ?, 'published', ?, '2026-12-01 00:00:00', '2026-12-01 00:00:00')",
            self.EVENTS,
        )
        for eid, ent in self.LINKS:
            conn.execute("insert into event_entities (event_id, entity_id) values (?, ?)", (eid, ent))
        conn.commit()
        conn.close()
        self.conn = sqlite3.connect(self.path)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def plan(self):
        return build_plan(self.conn, curated_keys=set())

    def test_product_is_reclassified_not_dropped(self):
        plan = self.plan()
        kinds = {r.key: r.new_kind for r in plan.reclassify}
        self.assertEqual(kinds.get("chatgpt"), "product")
        self.assertNotIn("chatgpt", [d.key for d in plan.drops])

    def test_held_row_is_reported_without_being_touched(self):
        plan = self.plan()
        held = {h.key: h for h in plan.held}
        self.assertIn("chat", held)
        self.assertTrue(held["chat"].reason.strip())
        self.assertEqual(held["chat"].kind, "company", "hold must not change the kind")
        self.assertNotIn("chat", [r.key for r in plan.reclassify])
        self.assertNotIn("chat", [d.key for d in plan.drops])

    def test_applying_the_plan_leaves_held_row_intact(self):
        plan = self.plan()
        apply_plan(self.conn, plan)
        row = self.conn.execute(
            "select kind, derived from entities where key='chat'"
        ).fetchone()
        self.assertEqual(tuple(row), ("company", 1))
        links = self.conn.execute(
            "select count(*) from event_entities ee join entities e on e.id=ee.entity_id "
            "where e.key='chat'"
        ).fetchone()[0]
        self.assertEqual(links, 1)

    def test_junk_row_still_dropped(self):
        plan = self.plan()
        self.assertIn("board", [d.key for d in plan.drops])

    def test_second_plan_after_apply_has_nothing_to_do(self):
        apply_plan(self.conn, self.plan())
        again = self.plan()
        self.assertEqual(again.drops, [])
        self.assertEqual(again.reclassify, [])
        self.assertEqual(again.repairs, [])


class TestArtifactsAndOverrides(unittest.TestCase):
    """Hand-recorded artifacts are dropped, and only while they stay single."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "signals.db"
        Database(self.path).engine.dispose()
        conn = sqlite3.connect(self.path)
        conn.executemany(
            "insert into entities (id, key, slug, name, kind, derived, created_at) "
            "values (?, ?, ?, ?, ?, ?, '2026-12-01 00:00:00')",
            [
                (1, "sonnenfeld", "sonnenfeld", "Sonnenfeld", "company", 1),
                (2, "denny", "denny", "Denny", "company", 1),
                (3, "barron", "barron", "Barron", "company", 1),
                (4, "denny's", "dennys", "Denny's", "company", 2),
            ],
        )
        conn.executemany(
            "insert into events (id, title, url, status, source_name, published, created_at) "
            "values (?, ?, ?, 'published', 'Reuters', '2026-12-01 00:00:00', '2026-12-01 00:00:00')",
            [
                ("e1", "Yale's Sonnenfeld warns on AI capex", "https://www.reuters.com/s1"),
                ("e2", "Denny's welcomes Jensen Huang back", "https://www.reuters.com/s2"),
                ("e3", "Barron's likes this chip stock", "https://www.reuters.com/s3"),
                ("e4", "Barron's on Nvidia again", "https://www.reuters.com/s4"),
            ],
        )
        for eid, ent in (("e1", 1), ("e2", 2), ("e3", 3), ("e4", 3), ("e2", 4)):
            conn.execute("insert into event_entities (event_id, entity_id) values (?, ?)", (eid, ent))
        conn.commit()
        conn.close()
        self.conn = sqlite3.connect(self.path)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_person_override(self):
        plan = build_plan(self.conn, curated_keys=set())
        kinds = {r.key: r.new_kind for r in plan.reclassify}
        self.assertEqual(kinds.get("sonnenfeld"), "person")

    def test_single_mention_artifact_is_dropped(self):
        plan = build_plan(self.conn, curated_keys=set())
        self.assertIn("denny", [d.key for d in plan.drops])

    def test_artifact_with_real_coverage_is_kept(self):
        # Two independent mentions: no longer an extraction accident.
        plan = build_plan(self.conn, curated_keys=set())
        self.assertNotIn("barron", [d.key for d in plan.drops])

    def test_pending_brand_survives_cleanup(self):
        # "Denny's" is a legitimate grade-2 sighting: one mention, waiting for
        # a second outlet. The reconcile runs on every build, so deleting it
        # here would make "held back until two events" impossible to reach.
        plan = build_plan(self.conn, curated_keys=set())
        self.assertNotIn("denny's", [d.key for d in plan.drops])
        self.assertNotIn("denny's", [r.key for r in plan.reclassify])


if __name__ == "__main__":
    unittest.main()
