"""The reader-facing word for one item in the archive.

C2 settled three naming decisions, and this file pins them where a reader or a
search engine would notice a drift:

  * a dispatch is the reader-facing unit; "event" is the data layer's word for
    the same thing and must not leak back into reader-facing counts;
  * "record" names one dossier page (the entity page), "archive" names the whole
    corpus — the deep dive's sources note is the place that used to muddle them;
  * the deep dive's three-part legend is Facts / Argument / Implications, while
    the navigation item stays "Analysis" and keeps pointing at /briefs/.

Two boundaries are pinned here as well, because a rename that quietly reaches
them would be a different change: a deep dive's `tracked events` count is its own
denominator (`brief.event_count`), and the excluded pages (Trends, financing,
methodology, about) deliberately keep the words they had.
"""
from __future__ import annotations

import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bs4 import BeautifulSoup

from src.config import Settings
from src.site import SiteGenerator
from src.storage import Brief, Database, Entity, Event, EventEntity

EVENT_WORD = re.compile(r"\bevents?\b", re.I)

# Pages where a reader reads a count. After the parts that legitimately keep
# "events" (a deep dive's own denominator) are removed, nothing here may say it.
COUNT_PAGES = [
    "index.html",
    "latest/index.html",
    "data/index.html",
    "data/coverage/index.html",
    "companies/index.html",
    "people/index.html",
    "topics/index.html",
    "companies/nvidia.html",
]

# The deep dive counts its own record: `brief.event_count` is the number of
# dispatches the page was synthesised from, so the phrase stays and only the
# pages above were renamed. Anything else matching is a leak.
KEEPS_ITS_OWN_WORD = {"briefs/nvidia.html", "briefs/index.html", "index.html"}
TRACKED_EVENTS = "tracked events"


def visible_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return " ".join(soup.get_text(" ").split())


class NamingFixture(unittest.TestCase):
    """One built site, shared: the copy is the subject, not the data."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name)
        cls.out = root / "out"
        cls.site_description = "A test archive."
        cls.settings = Settings(
            root=root,
            site={
                "name": "Signal Desk",
                "tagline": "The business of AI, tracked.",
                "description": cls.site_description,
                "language": "en-US",
                "seo_title": "AI Industry Intelligence | Signal Desk",
                "seo_description": "Track the business of AI.",
                "positioning": "AI industry intelligence",
                "logo": "",
            },
            navigation=[{"label": "Analysis", "path": "/briefs/"},
                        {"label": "Latest", "path": "/latest/"}],
            entities={},
            adsense={"enabled": False, "publisher_id": "", "slots": {}},
            monetization={"data_note": "Counted from the archive."},
            site_url="https://sift.example.com",
            db_path=root / "signals.db",
            out_dir=cls.out,
        )
        db = Database(cls.settings.db_path)
        cls._db = db
        now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        with db.session() as s:
            nvidia = Entity(key="nvidia", slug="nvidia", name="Nvidia",
                            kind="company", derived=0)
            huang = Entity(key="jensen-huang", slug="jensen-huang", name="Jensen Huang",
                           kind="person", derived=0)
            gpu = Entity(key="gpu", slug="gpu", name="GPU", kind="topic", derived=0)
            s.add_all([nvidia, huang, gpu])
            s.flush()
            events = [
                Event(id="e1", title="Nvidia chips face new export controls",
                      url="https://www.reuters.com/2026/12/01/e1/",
                      summary=("The Commerce Department tightened rules on advanced GPUs; "
                               "Nvidia's China run rate sits near $17B."),
                      so_what="Nvidia's China run rate of roughly $17B stays contingent.",
                      source_name="Reuters", category="tech",
                      published=now, status="published"),
                Event(id="e2", title="TSMC expands its Arizona buildout",
                      url="https://www.reuters.com/2026/12/01/e2/",
                      summary="The foundry added another phase of construction.",
                      so_what="Another phase of Arizona capacity.",
                      source_name="Reuters", category="business",
                      published=now - timedelta(minutes=1), status="published"),
                Event(id="e3", title="A quiet week at the office",
                      url="https://www.reuters.com/2026/12/01/e3/",
                      summary="Nothing specific happened.",
                      so_what="Nothing specific.",
                      source_name="Reuters", category="tech",
                      published=now - timedelta(minutes=2), status="published"),
            ]
            for i in range(3):
                events.append(Event(
                    id=f"f{i}", title=f"Nvidia chips capacity note {i}",
                    url=f"https://www.reuters.com/2026/12/01/f{i}/",
                    summary="Capacity planning for advanced GPUs.",
                    so_what="A note.",
                    source_name="Reuters", category="tech",
                    published=now - timedelta(minutes=3 + i), status="published"))
            s.add_all(events)
            s.flush()
            for ev in events:
                s.add(EventEntity(event_id=ev.id, entity_id=nvidia.id))
            s.add(EventEntity(event_id="e1", entity_id=huang.id))
            s.add(EventEntity(event_id="e1", entity_id=gpu.id))
            s.add(Brief(
                entity_key="nvidia",
                title="Nvidia's risk has moved from demand to Washington",
                body=("A judgment paragraph.\n\nA heading\n\n"
                      "The China exposure sits at roughly $17B in annual revenue, "
                      "which is the whole argument.\n\n"
                      "An unattributable 42% appears here."),
                event_count=3, generated_at=now, model="test"))
            s.commit()
        SiteGenerator(cls.settings, db).generate()
        cls.total = 6

    @classmethod
    def tearDownClass(cls):
        cls._db.engine.dispose()
        cls._tmp.cleanup()

    def page(self, rel: str) -> str:
        path = self.out / rel
        self.assertTrue(path.exists(), f"{rel} was not built")
        return path.read_text(encoding="utf-8")

    def text(self, rel: str) -> str:
        return visible_text(self.page(rel))

    def description(self, rel: str) -> str:
        m = re.search(r'<meta name="description" content="(.*?)">', self.page(rel), re.S)
        self.assertIsNotNone(m, rel)
        return m.group(1)


class TestReaderFacingUnit(NamingFixture):
    def test_reader_facing_counts_say_dispatch(self):
        leaks = {}
        for rel in COUNT_PAGES:
            body = self.text(rel).replace(TRACKED_EVENTS, "")
            hits = EVENT_WORD.findall(body)
            if hits:
                leaks[rel] = hits
        self.assertEqual(leaks, {}, "reader-facing pages still count events")

    def test_a_deep_dive_keeps_its_own_denominator(self):
        """`brief.event_count` is the deep dive's own record size, not the site
        total, so the phrase is kept on purpose — here and in the homepage teaser
        that quotes the same number. Renaming it would claim a different basis."""
        self.assertIn(f"{3} {TRACKED_EVENTS}", self.text("briefs/nvidia.html"))
        self.assertIn(TRACKED_EVENTS, self.text("index.html"))
        self.assertIn(TRACKED_EVENTS, self.text("briefs/index.html"))

    def test_the_same_number_is_named_the_same_way_on_a_dossier(self):
        body = self.text("companies/nvidia.html")
        self.assertIn("Tracked developments", body)
        self.assertNotIn("Tracked events", body)
        # the description quotes the same number under the same name
        self.assertIn(f"{self.total} tracked developments",
                      self.description("companies/nvidia.html"))

    def test_counts_on_different_pages_agree(self):
        home = re.search(r"(\d+) dispatches in the archive", self.text("index.html"))
        hub = re.search(r"counted from the (\d+) dispatches in this archive",
                        self.text("data/index.html"))
        self.assertIsNotNone(home)
        self.assertIsNotNone(hub)
        self.assertEqual(home.group(1), hub.group(1))
        self.assertEqual(int(home.group(1)), self.total)


class TestArchiveAndRecord(NamingFixture):
    def test_archive_names_the_corpus_and_record_names_the_dossier(self):
        body = self.text("briefs/nvidia.html")
        self.assertIn("the rest of the archive is on the full record", body)
        self.assertNotIn("the rest of the record is on the full record", body)
        # the link the sentence promises is the dossier page
        self.assertIn('href="/companies/nvidia"', self.page("briefs/nvidia.html"))

    def test_an_unplaced_figure_is_still_reported_as_unplaced(self):
        """The wording moved from `record` to `archive`; the judgement behind it
        must not have moved with it."""
        body = self.text("briefs/nvidia.html")
        self.assertIn("could not be located in the archive", body)
        self.assertIn("Not located in the archive:", body)
        self.assertIn("42%", body)
        self.assertIn("as unverified rather than attributed to a dispatch", body)

    def test_the_figure_block_still_separates_located_from_unlocated(self):
        """Same numbers, same split: one figure traced, one not. If the rename
        had touched the ledger this pair would move."""
        body = self.text("briefs/nvidia.html")
        self.assertIn("1 of 2 figures trace to a dispatch listed below", body)
        self.assertIn("1 could not be located in the archive", body)


class TestDeepDiveLegend(NamingFixture):
    def test_the_legend_no_longer_says_analysis_and_neither_does_the_kicker(self):
        html = self.page("briefs/nvidia.html")
        self.assertNotIn("<b>Analysis</b>", html)
        self.assertIn("<b>Argument</b>", html)
        self.assertNotIn("AI-assisted analysis", html)
        self.assertIn("AI-assisted", html)

    def test_the_navigation_item_is_still_analysis_and_still_points_at_briefs(self):
        html = self.page("briefs/nvidia.html")
        self.assertIn('<a href="/briefs/">Analysis</a>', html)


class TestDirectoryDescriptions(NamingFixture):
    def test_each_directory_states_what_it_holds(self):
        descriptions = {rel: self.description(rel) for rel in
                        ("companies/index.html", "people/index.html", "topics/index.html")}
        for rel, text in descriptions.items():
            self.assertNotEqual(text, self.site_description,
                                f"{rel} fell back to the site description")
        self.assertEqual(len(set(descriptions.values())), 3,
                         f"directory descriptions still duplicate: {descriptions}")

    def test_nobody_is_promised_a_dossier(self):
        """A person is listed here only once a dossier exists, but the sentence
        must not read as a promise that everyone followed gets one."""
        text = self.description("people/index.html")
        self.assertNotIn("each with a dossier", text)
        self.assertIn("A dossier opens once there are enough dispatches", text)

    def test_a_directory_without_its_own_sentence_keeps_the_site_description(self):
        products = self.out / "products" / "index.html"
        if not products.exists():
            self.skipTest("product dossiers are disabled in this fixture")
        self.assertEqual(self.description("products/index.html"), self.site_description)


class TestDeliberatelyUnchanged(NamingFixture):
    def test_trends_still_counts_events(self):
        """Q2: the Trends page is a separate, charted view of event volume; it was
        excluded from this batch and must not have been swept along."""
        self.assertIn("events", self.text("trending/index.html"))

    def test_financing_keeps_its_own_phrase(self):
        self.assertIn("financing events", self.description("data/funding/index.html"))

    def test_methodology_still_uses_the_data_layer_word_and_defines_both(self):
        body = self.text("methodology/index.html")
        self.assertIn("A dispatch is one item in the archive", body)
        self.assertIn("use the term “event” for that same unit", body)
        self.assertIn("Reader-facing page counts use “dispatch” instead", body)
        self.assertIn("Events are collected from a fixed list", body)

    def test_the_about_page_still_talks_about_events_being_grouped(self):
        """Q3: only the lede changed; the body sentence was not swept."""
        body = self.text("about/index.html")
        self.assertIn("searchable archive of business dispatches", body)
        self.assertIn("Events are grouped into dossiers", body)


if __name__ == "__main__":
    unittest.main()
