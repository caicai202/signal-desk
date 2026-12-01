"""Regression tests for the three entity leaks observed on 2026-12-01.

Production evidence (exported DB, GitHub run 46586039886):

  Install      Bloomberg headline "Israel to Install 200,000 Nvidia Chips..."
               -> an ordinary verb, capitalised only because the headline is
                  in title case, so the lower-case heuristic cannot see it.
  York         "- The New York Times" publisher tail. The candidate regex
               matched "The New York", STOPWORDS stripped "The"/"New", and the
               remaining "York" was published as a company. York is a real
               place name, so the fix is the truncation rule, not a ban.
  Acquisition  a hand-written gazetteer topic with an ordinary-noun name
               (derived=0), so every gate let it through unconditionally.

Run: .venv/Scripts/python.exe -m unittest discover -s tests -v
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import Settings  # noqa: E402
from src.pipeline.entities import (  # noqa: E402
    EntityExtractor,
    classify_kind,
    is_generic_word,
    is_publishable_entity,
)
from src.site.generator import SiteGenerator  # noqa: E402
from src.storage.cleanup import build_plan  # noqa: E402
from src.storage.db import Database, Entity, Event, EventEntity  # noqa: E402

GAZETTEER = {
    "companies": {
        "Nvidia": {"slug": "nvidia", "kind": "company"},
        "Anthropic": {"slug": "anthropic", "kind": "company"},
        "Tesla": {"slug": "tesla", "kind": "company"},
        "SpaceX": {"slug": "spacex", "kind": "company"},
        "OpenAI": {"slug": "openai", "kind": "company"},
    },
    "people": {"Jensen Huang": {"slug": "jensen-huang", "kind": "person"}},
    "topics": {
        "chips": {"slug": "chips", "kind": "topic"},
        "funding": {"slug": "funding", "kind": "topic"},
        "data center": {"slug": "data-center", "kind": "topic"},
    },
}


def extracted_names(text: str) -> list[str]:
    """Run the real extractor against an isolated, empty database."""
    tmp = tempfile.TemporaryDirectory()
    try:
        path = Path(tmp.name) / "t.db"
        db = Database(path)
        settings = Settings(
            entities=GAZETTEER, db_path=path,
            out_dir=Path(tmp.name) / "out", site_url="https://sift.ccwu.cc",
        )
        names = [m.name for m in EntityExtractor(settings, db).extract(text)]
        db.engine.dispose()
        return names
    finally:
        tmp.cleanup()


class TestThreeLeakCases(unittest.TestCase):
    def test_install_is_a_title_case_verb_not_a_company(self):
        self.assertTrue(is_generic_word("Install"))
        self.assertFalse(is_publishable_entity("Install", 1, 2))
        self.assertFalse(is_publishable_entity("Install", 2, 2))
        names = extracted_names(
            "Israel to Install 200,000 Nvidia Chips in Data Centers by 2030 - Bloomberg"
        )
        self.assertNotIn("Install", names)
        self.assertIn("Nvidia", names, "a real company in the same headline must survive")

    def test_york_truncation_fixed_without_blacklisting_the_name(self):
        # York itself must NOT be globally blocked: it is a real place name.
        self.assertFalse(is_generic_word("York"))
        self.assertTrue(is_publishable_entity("York", 1, 2))
        names = extracted_names(
            "Nvidia Tightens Chip Controls With Chief Compliance Officer "
            "and Tracking Software - The New York Times"
        )
        self.assertNotIn("York", names)
        self.assertIn(
            "York", extracted_names("York-based startup closes a round"),
            "an independently occurring York is still a legal name",
        )
        self.assertNotIn(
            "York",
            extracted_names(
                "Clariant Agrees to $4.7 Billion Acquisition of New-York Listed Ashland"
            ),
        )

    def test_acquisition_is_an_ordinary_noun(self):
        self.assertTrue(is_generic_word("Acquisition"))
        self.assertFalse(is_publishable_entity("Acquisition", 2, 3))
        for title in (
            "Clariant Agrees to $4.7 Billion Acquisition of New-York Listed Ashland",
            "Decagon Tests Investor Interest at $6 Billion Valuation, "
            "Acquisition Interest - The Information",
            "Acquisition of a chip startup announced today",
        ):
            with self.subTest(title=title[:44]):
                self.assertNotIn("Acquisition", extracted_names(title))


class TestNoFalsePositives(unittest.TestCase):
    def test_real_companies_still_publish(self):
        for name in (
            "Nvidia", "Anthropic", "OpenAI", "SpaceX", "Tesla", "Nuvacore",
            "Sakana", "Gigabyte", "Arm", "Azure", "ChatGPT", "Nuix",
            "Clariant", "Ashland", "Decagon",
        ):
            with self.subTest(name=name):
                self.assertFalse(is_generic_word(name))
                self.assertTrue(is_publishable_entity(name, 1, 1))

    def test_real_people_and_places_still_publish(self):
        for name in ("Jensen Huang", "Dario Amodei", "Musk"):
            with self.subTest(name=name):
                self.assertTrue(is_publishable_entity(name, 1, 1))
        for place in ("Beijing", "Israel", "Singapore", "Japan", "Malaysia"):
            with self.subTest(place=place):
                self.assertEqual(classify_kind(place), "topic")
                self.assertTrue(is_publishable_entity(place, 1, 3))

    def test_curated_topics_still_publish(self):
        for name in ("funding", "chips", "data center", "AI Act", "AI regulation"):
            with self.subTest(name=name):
                self.assertTrue(is_publishable_entity(name, 0, 0))

    def test_removed_gazetteer_entry_becomes_an_orphan(self):
        self.assertTrue(is_publishable_entity("acquisition", 0, 3))
        self.assertFalse(is_publishable_entity("acquisition", 0, 3, curated=False))


class TestOrphanRows(unittest.TestCase):
    @staticmethod
    def _db_with_york(path: Path, titles: list[str]) -> None:
        db = Database(path)
        now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
        with db.session() as s:
            ent = Entity(key="york", slug="york", name="York",
                         kind="company", derived=1)
            s.add(ent)
            s.flush()
            for i, title in enumerate(titles):
                s.add(Event(
                    id=f"e{i}", title=title, url=f"https://example.test/{i}",
                    summary="", so_what="", source_name="Test",
                    category="tech", published=now, status="published",
                ))
                s.flush()
                s.add(EventEntity(event_id=f"e{i}", entity_id=ent.id))
            s.commit()
        db.engine.dispose()

    def test_truncation_artifact_is_dropped(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            path = Path(tmp.name) / "t.db"
            self._db_with_york(path, [
                "Nvidia Tightens Controls - The New York Times",
                "Clariant Agrees to Deal of New-York Listed Ashland",
            ])
            conn = sqlite3.connect(path)
            try:
                self.assertIn("york", {d.key for d in build_plan(conn).drops})
            finally:
                conn.close()
        finally:
            tmp.cleanup()

    def test_independent_york_mention_keeps_the_row(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            path = Path(tmp.name) / "t.db"
            self._db_with_york(path, [
                "York-based startup raises a round",
                "Nvidia Tightens Controls - The New York Times",
            ])
            conn = sqlite3.connect(path)
            try:
                self.assertNotIn("york", {d.key for d in build_plan(conn).drops})
            finally:
                conn.close()
        finally:
            tmp.cleanup()

    def test_orphan_curated_row_is_dropped_but_live_rows_kept(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            path = Path(tmp.name) / "t.db"
            db = Database(path)
            db.ensure_entity("acquisition", "acquisition", "topic", derived=0)
            db.ensure_entity("chips", "chips", "topic", derived=0)
            db.engine.dispose()
            conn = sqlite3.connect(path)
            try:
                plan = build_plan(conn, curated_keys={"chips"})
                dropped = {d.key for d in plan.drops}
                self.assertIn("acquisition", dropped)
                self.assertNotIn("chips", dropped)
            finally:
                conn.close()
        finally:
            tmp.cleanup()

    def test_generator_does_not_render_an_orphan_dossier(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            path, out = root / "signals.db", root / "out"
            settings = Settings(
                root=root,
                site={"name": "Signal Desk", "tagline": "t",
                      "description": "d", "language": "en-US"},
                navigation=[{"label": "Latest", "path": "/"}],
                entities=GAZETTEER,
                adsense={"enabled": False, "publisher_id": "", "slots": {}},
                site_url="https://sift.ccwu.cc", db_path=path, out_dir=out,
            )
            db = Database(path)
            now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
            with db.session() as s:
                ents = [
                    Entity(key="acquisition", slug="acquisition",
                           name="acquisition", kind="topic", derived=0),
                    Entity(key="nvidia", slug="nvidia", name="Nvidia",
                           kind="company", derived=0),
                ]
                s.add_all(ents)
                s.flush()
                evs = [
                    Event(id=f"e{i}", title=f"Nvidia chip deal part {i}",
                          url=f"https://www.reuters.com/{i}/", summary="s",
                          so_what="w", source_name="Reuters", category="tech",
                          published=now, status="published")
                    for i in (1, 2)
                ]
                s.add_all(evs)
                s.flush()
                for ev in evs:
                    for ent in ents:
                        s.add(EventEntity(event_id=ev.id, entity_id=ent.id))
                s.commit()
            SiteGenerator(settings, db).generate()
            self.assertFalse((out / "topics" / "acquisition.html").exists())
            self.assertTrue((out / "companies" / "nvidia.html").exists())
            db.engine.dispose()
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)
