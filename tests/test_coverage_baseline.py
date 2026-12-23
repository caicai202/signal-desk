"""The coverage comparison must not invent a prior window.

`_coverage_context` compares the last 30 days against the 30 before. For the
archive's first two months the prior window was never collected, so every
company's prior count is zero *by absence*. Printing that as "0 → 324 (+324)"
turns the archive's own launch ramp into a growth chart, and it makes the
cooling list meaningless: it requires a non-zero prior count, so on a young
archive "Nothing has dropped off yet" is guaranteed rather than observed.

These tests lock the three properties that make the page honest:

1. below the baseline the comparison is withheld — `delta` is None, not 0;
2. the page then shows volume only, with the archive's start date stated;
3. once the prior window is mostly collected, the comparison comes back.

The last test renders the real templates, because the guarantee the reader
actually sees is "no `0 → ` anywhere on the page" — a property of the output,
not of the helper.
"""
from __future__ import annotations

import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.config import Settings
from src.site import SiteGenerator
from src.site.generator import MIN_BASELINE_DAYS, _coverage_context
from src.storage import Database, Entity, Event, EventEntity


def _entity(eid: int, name: str) -> Entity:
    ent = Entity(key=name.lower(), slug=name.lower(), name=name,
                 kind="company", derived=0)
    ent.id = eid
    return ent


def _meta_description(html: str) -> str:
    """The rendered `<meta name="description">`, i.e. what a search result shows.

    Read from the generated HTML rather than the template: a conditional that
    works in the template can still emit the wrong branch once the context is
    filled in.
    """
    match = re.search(r'<meta name="description" content="([^"]*)"', html)
    assert match is not None, "no meta description in the rendered page"
    return match.group(1)


def _event(eid: str, published: datetime) -> Event:
    return Event(id=eid, title="Nvidia lifts capex guidance",
                 url="https://www.reuters.com/x/", summary="Capex",
                 so_what="Guidance moved.", source_name="Reuters",
                 category="tech", published=published, status="published")


class TestCoverageBaseline(unittest.TestCase):
    def setUp(self):
        # `_coverage_context` takes naive UTC (the generator's convention); the
        # published timestamps may be aware, since it normalises them itself.
        self.now = datetime(2026, 12, 21, 12, 0)
        self.ents = [_entity(1, "Nvidia"), _entity(2, "OpenAI")]

    def _ctx(self, ages):
        """`ages` maps entity id -> list of days-ago for its dispatches."""
        events, by_ent = [], {}
        for ent in self.ents:
            owned = []
            for i, age in enumerate(ages.get(ent.id, [])):
                ev = _event(f"e{ent.id}-{i}", self.now - timedelta(days=age))
                events.append(ev)
                owned.append(ev)
            by_ent[ent.id] = owned
        return _coverage_context(events, self.ents, by_ent, self.now)

    def test_young_archive_withholds_the_comparison(self):
        """Everything published inside the last 30 days: prior window is 0 days.

        This is the live condition: the archive starts 2026-11-20 and the build
        is 2026-12-21, so the prior window was never collected.
        """
        ctx = self._ctx({1: [1, 3, 10], 2: [2, 5]})
        self.assertFalse(ctx["baseline_ok"])
        self.assertEqual(ctx["prev_covered"], 0)
        for row in ctx["rows"]:
            self.assertIsNone(row["delta"])
        self.assertEqual(ctx["rising"], [])
        self.assertEqual(ctx["cooling"], [])

    def test_volume_is_still_reported_when_the_comparison_is_not(self):
        ctx = self._ctx({1: [1, 3, 10], 2: [2, 5]})
        self.assertEqual(ctx["headline"][0]["entity"].name, "Nvidia")
        self.assertEqual(ctx["headline"][0]["recent"], 3)
        self.assertTrue(ctx["archive_start_label"])

    def test_partial_baseline_below_floor_is_withheld(self):
        """A few days of prior coverage is not a baseline."""
        ctx = self._ctx({1: [1, 35, 40], 2: [2, 45]})
        self.assertFalse(ctx["baseline_ok"])
        self.assertLess(ctx["prev_covered"], MIN_BASELINE_DAYS)

    def test_mature_archive_restores_the_comparison(self):
        # One record 80 days back, so the whole 30–60 day prior window is
        # collected; the rest sit deliberately inside each window.
        ctx = self._ctx({1: [1, 2, 45, 50, 80], 2: [3, 55, 58]})
        self.assertTrue(ctx["baseline_ok"])
        self.assertEqual(ctx["prev_covered"], 30)
        nvidia = next(r for r in ctx["rows"] if r["entity"].name == "Nvidia")
        self.assertEqual(nvidia["previous"], 2)
        self.assertEqual(nvidia["delta"], 0)
        openai = next(r for r in ctx["rows"] if r["entity"].name == "OpenAI")
        self.assertEqual(openai["previous"], 2)
        self.assertEqual(openai["delta"], -1)


class TestCoveragePageRendersNoFakeArrow(unittest.TestCase):
    """The rendered page is the contract, not the helper."""

    def _build(self, published_ages):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        settings = Settings(
            root=root,
            site={"name": "Signal Desk", "tagline": "The business of AI, tracked.",
                  "description": "A test archive.", "language": "en-US"},
            navigation=[{"label": "Data", "path": "/data/"}],
            entities={},
            adsense={"enabled": False, "publisher_id": "", "slots": {}},
            monetization={"data_note": "Counted from the archive."},
            site_url="https://sift.example.com",
            db_path=root / "signals.db",
            out_dir=root / "out",
        )
        db = Database(settings.db_path)
        # Windows keeps the sqlite file open until the engine is disposed, and
        # a locked file makes the temporary directory fail to clean itself up.
        self.addCleanup(db.engine.dispose)
        now = datetime.now(timezone.utc)
        with db.session() as s:
            ent = Entity(key="nvidia", slug="nvidia", name="Nvidia",
                         kind="company", derived=0)
            s.add(ent)
            s.flush()
            events = []
            for i, age in enumerate(published_ages):
                ev = Event(
                    id=f"ev{i}", title=f"Nvidia lifts capex guidance {i}",
                    url=f"https://www.reuters.com/2026/12/0{i + 1}/nvidia/",
                    summary="Capex guidance", so_what="Guidance moved.",
                    source_name="Reuters", category="tech",
                    published=now - timedelta(days=age), status="published")
                events.append(ev)
            s.add_all(events)
            s.flush()
            for ev in events:
                s.add(EventEntity(event_id=ev.id, entity_id=ent.id))
            s.commit()
        SiteGenerator(settings, db).generate()
        return {
            "coverage": (root / "out" / "data" / "coverage" / "index.html").read_text(encoding="utf-8"),
            "hub": (root / "out" / "data" / "index.html").read_text(encoding="utf-8"),
            "home": (root / "out" / "index.html").read_text(encoding="utf-8"),
        }

    def test_no_zero_arrow_on_a_young_archive(self):
        pages = self._build([1, 3, 9])
        for name, html in pages.items():
            self.assertNotIn("0 → ", html, f"{name} still prints a zero-baseline arrow")
        self.assertIn("Busiest in the last 30 days", pages["coverage"])
        self.assertIn("Who is getting covered", pages["coverage"])
        self.assertNotIn("Who is gaining attention", pages["coverage"])
        self.assertIn("Not measurable yet", pages["coverage"])
        self.assertIn("n/a", pages["coverage"])
        self.assertIn("days collected", pages["coverage"])

    def test_description_does_not_promise_a_comparison_below_the_baseline(self):
        """The snippet in a search result must match what the page shows.

        With no prior window the page prints volume only, so the description
        may not advertise "against the previous 30".
        """
        desc = _meta_description(self._build([1, 3, 9])["coverage"])
        self.assertNotIn("against the previous 30", desc)
        self.assertIn("Volume only", desc)

    def test_mature_archive_still_shows_the_comparison(self):
        # Two in the last 30 days, one in the 30 before that, and a dispatch deep
        # enough in the archive (75 days) to cover the whole prior window: a real
        # increase, so the arrow has something true to point at.
        pages = self._build([1, 2, 75, 80])
        self.assertIn(" → ", pages["coverage"])
        self.assertIn("Accelerating", pages["coverage"])
        self.assertIn("Who is gaining attention", pages["coverage"])

    def test_description_states_the_comparison_once_the_baseline_exists(self):
        desc = _meta_description(self._build([1, 2, 75, 80])["coverage"])
        self.assertIn("against the previous 30", desc)
        self.assertNotIn("Volume only", desc)


if __name__ == "__main__":
    unittest.main()
