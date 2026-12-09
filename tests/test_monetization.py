"""Monetisation readiness and page-weight gates.

Three promises are locked down here, because each one is a decision that is
easy to undo by accident:

1. `ads.txt` exists only for a real publisher ID. A file carrying the
   placeholder `ca-pub-000…` tells ad buyers the inventory is authorised when
   it is not — worse than no file at all.
2. A dispatch whose only editorial line is category boilerplate is `noindex`
   and absent from the sitemap, while a story-specific judgment stays
   indexable. The sitemap and the meta tag must never disagree.
3. The homepage leads with original analysis, and the data pages are generated
   from the archive (including financing arithmetic) rather than hard-coded.
"""
from __future__ import annotations

import dataclasses
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.config import Settings
from src.pipeline.run import run_pipeline
from src.pipeline.rewrite import CATEGORY_FRAME, is_boilerplate_note
from src.site.generator import ads_txt_line, parse_amount_musd, sitemap_priority
from src.site import SiteGenerator
from src.sources.base import Item
from src.storage import Brief, Database, Entity, Event, EventEntity

REAL_PUBLISHER = "ca-pub-1234567890123456"
REAL_JUDGMENT = "Priced at $61.5B, the round is a bet that enterprise spend has only started."


class TestAdsTxt(unittest.TestCase):
    def test_placeholder_publisher_emits_nothing(self):
        self.assertIsNone(ads_txt_line({
            "enabled": True, "publisher_id": "ca-pub-0000000000000000"}))

    def test_disabled_emits_nothing(self):
        self.assertIsNone(ads_txt_line({
            "enabled": False, "publisher_id": REAL_PUBLISHER}))

    def test_missing_publisher_emits_nothing(self):
        self.assertIsNone(ads_txt_line({"enabled": True}))

    def test_real_publisher_emits_bare_pub_id(self):
        line = ads_txt_line({"enabled": True, "publisher_id": REAL_PUBLISHER})
        self.assertEqual(
            line, "google.com, pub-1234567890123456, DIRECT, f08c47fec0942fa0\n")

    def test_string_without_ca_prefix_is_accepted(self):
        line = ads_txt_line({"enabled": True, "publisher_id": "pub-999"})
        self.assertEqual(
            line, "google.com, pub-999, DIRECT, f08c47fec0942fa0\n")

    def test_placeholder_env_does_not_shadow_configured_id(self):
        """A CI secret left at the default must not strip ads.txt from the repo."""
        from src.config import _is_placeholder_pub

        self.assertTrue(_is_placeholder_pub("ca-pub-0000000000000000"))
        self.assertTrue(_is_placeholder_pub("pub-0000000000000000"))
        self.assertFalse(_is_placeholder_pub(REAL_PUBLISHER))


class TestSitemapPriority(unittest.TestCase):
    def test_analysis_outranks_dispatches(self):
        self.assertGreater(
            float(sitemap_priority("/briefs/nvidia")),
            float(sitemap_priority("/events/abc")),
        )

    def test_data_outranks_dispatches(self):
        self.assertGreater(
            float(sitemap_priority("/data/funding/")),
            float(sitemap_priority("/events/abc")),
        )

    def test_homepage_is_top(self):
        self.assertEqual(sitemap_priority("/"), "1.0")


class TestBoilerplate(unittest.TestCase):
    def test_category_frame_is_boilerplate(self):
        for frame in CATEGORY_FRAME.values():
            self.assertTrue(is_boilerplate_note(frame))

    def test_empty_is_boilerplate(self):
        self.assertTrue(is_boilerplate_note(""))
        self.assertTrue(is_boilerplate_note(None))

    def test_real_judgment_is_not(self):
        self.assertFalse(is_boilerplate_note(REAL_JUDGMENT))


class TestAmountParsing(unittest.TestCase):
    def test_billions_and_millions(self):
        self.assertEqual(parse_amount_musd("Anthropic raises $1.5B at a $61.5B valuation"), 1500.0)
        self.assertEqual(parse_amount_musd("Startup lands $400M Series C"), 400.0)
        self.assertEqual(parse_amount_musd("A $250 million round"), 250.0)
        self.assertEqual(parse_amount_musd("Scale AI raises $12.3 billion"), 12300.0)

    def test_no_amount(self):
        self.assertIsNone(parse_amount_musd("Nvidia names a new board member"))


class GeneratedSiteBase(unittest.TestCase):
    """Two dispatches: one with a real judgment, one carrying only filler."""

    adsense = {"enabled": False, "publisher_id": "", "slots": {}}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.out = self.root / "out"
        self.db_path = self.root / "signals.db"
        self.settings = Settings(
            root=self.root,
            site={"name": "Signal Desk", "tagline": "The business of AI, tracked.",
                  "description": "A test archive.", "language": "en-US"},
            navigation=[{"label": "Analysis", "path": "/briefs/"},
                        {"label": "Latest", "path": "/"}],
            entities={},
            adsense=dict(self.adsense),
            monetization={"data_note": "Counted from the archive."},
            site_url="https://sift.example.com",
            db_path=self.db_path,
            out_dir=self.out,
        )
        db = Database(self.db_path)
        self.db = db
        now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        with db.session() as s:
            ent = Entity(key="nvidia", slug="nvidia", name="Nvidia",
                         kind="company", derived=0)
            s.add(ent)
            s.flush()
            judged = Event(
                id="judged", title="Nvidia lifts capex guidance for AI capacity",
                url="https://www.reuters.com/2026/12/01/nvidia-capex/",
                summary="Capex guidance", so_what=REAL_JUDGMENT,
                source_name="Reuters", category="business",
                published=now, status="published")
            filler = Event(
                id="filler", title="AI startup raises $1.5B in Series D",
                url="https://www.reuters.com/2026/12/01/ai-startup-round/",
                summary="Financing", so_what=CATEGORY_FRAME["venture"],
                source_name="Reuters", category="venture",
                published=now, status="published")
            s.add_all([judged, filler])
            s.flush()
            # The dossier floor is five dispatches, so the fixture has to clear
            # it. The extra three carry no judgment of their own and stay out of
            # the index; they exist to make the entity publishable at all.
            extra = [
                Event(
                    id=f"extra{i}", title=f"Nvidia supply note {i}",
                    url=f"https://www.reuters.com/2026/12/01/nvidia-note-{i}/",
                    summary="Supply note", so_what=CATEGORY_FRAME["venture"],
                    source_name="Reuters", category="tech",
                    published=now, status="published")
                for i in (1, 2, 3)
            ]
            s.add_all(extra)
            s.flush()
            for ev in [judged, filler, *extra]:
                s.add(EventEntity(event_id=ev.id, entity_id=ent.id))
            s.add(Brief(
                entity_key="nvidia",
                title="Nvidia's risk has moved from demand to Washington",
                body="The capex number, not the order book, is now the thing to watch.\n\nCapital\n\nParagraph two.",
                event_count=2, generated_at=now, model="test"))
            s.commit()
        SiteGenerator(self.settings, db).generate()

    def tearDown(self):
        self.db.engine.dispose()
        self.tmp.cleanup()

    def read(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding="utf-8")


class TestIndexability(GeneratedSiteBase):
    def test_filler_dispatch_is_noindex(self):
        self.assertIn('content="noindex,follow"', self.read("events/filler.html"))

    def test_judged_dispatch_is_indexable(self):
        self.assertNotIn("noindex", self.read("events/judged.html"))

    def test_sitemap_lists_no_dispatches(self):
        """Dispatches are reachable but never submitted.

        Measured on the live build: 119 dispatches of ~295 words each were
        competing with 11 analyses of ~1,060. Keeping them in the sitemap
        spends crawl budget on restatements, so the file lists only pages that
        clear MIN_HUB_WORDS. Reachability is asserted separately below, because
        an unlisted page must still be linked from its dossier.
        """
        xml = self.read("sitemap.xml")
        self.assertNotIn("/events/", xml)

    def test_unlisted_dispatch_is_still_linked(self):
        page = self.read("companies/nvidia.html")
        self.assertIn("/events/judged", page)

    def test_noindex_page_still_carries_canonical(self):
        """Reachable and canonical, just not competing in the index."""
        page = self.read("events/filler.html")
        self.assertIn('rel="canonical"', page)


class TestDeepPageFirst(GeneratedSiteBase):
    def test_analysis_leads_the_homepage(self):
        home = self.read("index.html")
        self.assertIn("Featured intelligence", home)
        self.assertLess(
            home.index("Featured intelligence"), home.index("The lead dispatch"),
            "the analysis block must precede the dispatch lead",
        )

    def test_homepage_links_the_brief(self):
        self.assertIn("/briefs/nvidia", self.read("index.html"))

    def test_dispatch_points_at_the_brief(self):
        self.assertIn("/briefs/nvidia", self.read("events/judged.html"))


class TestDataPages(GeneratedSiteBase):
    def test_pages_exist(self):
        for rel in ("data/index.html", "data/funding/index.html", "data/coverage/index.html"):
            self.assertTrue((self.out / rel).exists(), f"missing {rel}")

    def test_funding_page_uses_archive_numbers(self):
        page = self.read("data/funding/index.html")
        self.assertIn("$1.5B", page)          # total across the parsed round
        self.assertIn("Dec 26", page)          # month label bucket

    def test_sitemap_includes_data_pages(self):
        xml = self.read("sitemap.xml")
        for path in ("/data/", "/data/funding/", "/data/coverage/"):
            self.assertIn(path, xml)

    def test_data_pages_are_linked_from_the_homepage(self):
        home = self.read("index.html")
        self.assertIn("/data/funding/", home)
        self.assertIn("/data/coverage/", home)


class TestAdsTxtEmission(GeneratedSiteBase):
    adsense = {"enabled": True, "publisher_id": REAL_PUBLISHER,
               "slots": {"after_article": 111, "sidebar": 222, "in_feed": 333}}

    def test_ads_txt_written_for_real_publisher(self):
        text = self.read("ads.txt")
        self.assertIn("google.com, pub-1234567890123456, DIRECT", text)

    def test_ad_slots_render_when_configured(self):
        self.assertIn("adsbygoogle", self.read("events/judged.html"))


class TestPlaceholderAdsTxt(GeneratedSiteBase):
    def test_no_ads_txt_file_while_monetisation_is_off(self):
        self.assertFalse((self.out / "ads.txt").exists())

    def test_no_ad_script_on_pages(self):
        self.assertNotIn("adsbygoogle.js", self.read("index.html"))


class TestPublishGate(unittest.TestCase):
    """The pipeline must not publish a dispatch whose only line is filler."""

    def _run(self, require_judgment: bool):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        settings = Settings(
            root=root,
            site={"name": "Signal Desk"},
            entities={},
            adsense={"enabled": False, "publisher_id": "", "slots": {}},
            publishing={"require_judgment": require_judgment},
            site_url="https://sift.example.com",
            db_path=root / "signals.db",
            out_dir=root / "out",
            llm_provider="none",          # forces the offline composer
        )
        db = Database(settings.db_path)
        self.addCleanup(db.engine.dispose)
        items = [Item(
            source_id="reuters", source_name="Reuters",
            title="Nvidia raises $1.5B for AI chip capacity",
            url="https://www.reuters.com/2026/12/01/nvidia-raise/",
            summary="Nvidia said it raised new capital for AI chip capacity.",
        )]
        report = run_pipeline(settings, db, items=items)
        with db.session() as s:
            rows = list(s.query(Event).all())
        return report, rows

    def test_boilerplate_only_is_held_back(self):
        report, rows = self._run(require_judgment=True)
        self.assertEqual(report.published, 0)
        self.assertEqual(report.held_back, 1)
        self.assertEqual({r.status for r in rows}, {"draft"})

    def test_gate_can_be_switched_off(self):
        report, rows = self._run(require_judgment=False)
        self.assertEqual(report.published, 1)
        self.assertEqual({r.status for r in rows}, {"published"})

    def test_held_back_event_reaches_the_message(self):
        report, _ = self._run(require_judgment=True)
        self.assertIn("held for judgment", report.summary())


if __name__ == "__main__":
    unittest.main()
