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
denominator (`brief.event_count`) and appears on that page only; a dossier's
`tracked developments` is the entity's own tally (`entity_stats`), and the
homepage quotes that same tally under that same name. The excluded pages (Trends,
financing, methodology, about) deliberately keep the words they had.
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

# Pages where a reader reads a count of the archive or of a dossier. None of
# them may say "events": that is the data layer's word. "Tracked events" is
# narrower still — it names one number on one page, the deep dive's own
# denominator, so its appearance anywhere else is a mislabel, not a style choice.
COUNT_PAGES = [
    "index.html",
    "latest/index.html",
    "data/index.html",
    "data/coverage/index.html",
    "companies/index.html",
    "people/index.html",
    "topics/index.html",
    "companies/nvidia.html",
    # the deep-dive index lists how many dispatches each dossier holds
    "briefs/index.html",
]

TRACKED_EVENTS = "tracked events"
TRACKED_DEVELOPMENTS = "tracked developments"


def visible_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return " ".join(soup.get_text(" ").split())


def rendered_text(html: str) -> str:
    """Text as a browser joins it: inline siblings run together, no separator.

    `visible_text` inserts a space between every element, which hides the case
    where two adjacent inline boxes are read as one token ("$193%"). This keeps
    the browser's behaviour instead: tags vanish, existing whitespace stays.
    """
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return " ".join(soup.get_text("").split())


def pill_values(html: str) -> list[str]:
    return re.findall(r'<span class="pill">([^<]*)</span>', html)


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
            # A second dossier so the homepage renders its trio, which repeats the
            # entity tally under the dossier's name. Its 5 differs from Nvidia's 6
            # and from either deep dive's own `event_count`.
            tsmc = Entity(key="tsmc", slug="tsmc", name="TSMC",
                          kind="company", derived=0)
            s.add_all([nvidia, huang, gpu, tsmc])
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
            for event_id in ("e2", "e3", "f0", "f1", "f2"):
                s.add(EventEntity(event_id=event_id, entity_id=tsmc.id))
            s.add(Brief(
                entity_key="nvidia",
                title="Nvidia's risk has moved from demand to Washington",
                body=("A judgment paragraph.\n\nA heading\n\n"
                      "The China exposure sits at roughly $17B in annual revenue, "
                      "which is the whole argument.\n\n"
                      "An unattributable 42% appears here."),
                event_count=3, generated_at=now, model="test"))
            s.add(Brief(
                entity_key="tsmc",
                title="TSMC's Arizona buildout is a policy hedge",
                body=("A judgment paragraph.\n\nA heading\n\n"
                      "The Arizona phases are the argument."),
                event_count=2, generated_at=now - timedelta(hours=1), model="test"))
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
        """No stripping of exceptions first: a page that keeps the deep dive's
        phrase where it does not belong must fail here, not slip through."""
        leaks = {}
        for rel in COUNT_PAGES:
            hits = EVENT_WORD.findall(self.text(rel))
            if hits:
                leaks[rel] = hits
        self.assertEqual(leaks, {}, "reader-facing pages still count events")

    def test_a_deep_dive_keeps_its_own_denominator(self):
        """`brief.event_count` is how many dispatches this page was synthesised
        from — 3 here — and the phrase belongs to that page alone."""
        self.assertIn(f"3 {TRACKED_EVENTS}", self.text("briefs/nvidia.html"))

    def test_the_briefs_index_speaks_of_two_different_bases(self):
        """The index carries two quantities. The lede describes what a deep dive
        was written from — dispatches — and the rows carry `entity_stats`, every
        dispatch filed against the entity. Neither says "events"; the deep dive
        keeps its own `tracked events` counter for its own page."""
        index = self.text("briefs/index.html")
        self.assertIn("synthesizes dozens of dispatches into a single argument", index)
        self.assertIn(f"{self.total} dispatches", index)
        self.assertNotIn("tracked events", index)
        self.assertNotIn("tracked dispatches", index)
        self.assertIn(f"3 {TRACKED_EVENTS}", self.text("briefs/nvidia.html"))

    def test_the_homepage_counts_the_dossier_not_the_deep_dive(self):
        """The teaser's number is `entity_stats` — every dispatch filed against
        the entity, 6 here — so it must carry the dossier's name and must not
        reuse the deep dive's, which would claim a different basis."""
        body = self.text("index.html")
        self.assertIn(f"{6} {TRACKED_DEVELOPMENTS}", body)
        self.assertNotIn(TRACKED_EVENTS, body)
        self.assertNotIn("Synthesized from", body,
                         "the teaser count is the dossier's, not a synthesis input")
        # the trio repeats the same tally under the same name
        self.assertIn(f"{5} developments tracked", body)

    def test_the_two_counters_are_not_the_same_number(self):
        """Pinned as an inequality on purpose: if a fixture change ever made the
        dossier tally equal the deep dive's own count, the two tests above would
        stop being able to tell the two bases apart."""
        self.assertNotEqual(6, 3)
        self.assertIn("6 tracked developments", self.text("index.html"))
        self.assertIn("3 tracked events", self.text("briefs/nvidia.html"))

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
        self.assertIn("the remaining dispatches for this entity are on the full record",
                      body)
        self.assertNotIn("the rest of the archive is on the full record", body)
        self.assertNotIn("the rest of the record is on the full record", body)
        # the link the sentence promises is the dossier page
        self.assertIn('href="/companies/nvidia"', self.page("briefs/nvidia.html"))

    def test_an_unplaced_figure_is_still_reported_as_unplaced(self):
        """The judgement is about the dispatches this dossier collects, not about
        the corpus: the page never searched the archive, so it must not say so."""
        body = self.text("briefs/nvidia.html")
        self.assertIn("could not be located in this dossier's dispatches", body)
        self.assertIn("Not located in this dossier's dispatches:", body)
        self.assertNotIn("located in the archive", body)
        self.assertNotIn("traced to the archive", body)
        self.assertIn("42%", body)
        self.assertIn("as unverified rather than attributed to a dispatch", body)

    def test_the_figure_block_still_separates_located_from_unlocated(self):
        """Same numbers, same split: one figure traced, one not. If the rename
        had touched the ledger this pair would move."""
        body = self.text("briefs/nvidia.html")
        self.assertIn("1 of 2 figures trace to a dispatch listed below", body)
        self.assertIn("1 could not be located in this dossier's dispatches", body)

    def test_no_figure_sentence_claims_a_search_wider_than_the_dossier(self):
        """The all-unlocated branch needs a deep dive with no traceable figure at
        all, which this fixture cannot produce, so the template is read directly.
        Every figure-location sentence must stay inside the dossier's dispatches."""
        src = (Path(__file__).resolve().parents[1]
               / "src/site/templates/brief.html").read_text(encoding="utf-8")
        self.assertIn("could not be located in this dossier's dispatches", src)
        self.assertIn("No figure in this deep dive could be traced to this "
                      "dossier's dispatches", src)
        self.assertIn("Not located in this dossier's dispatches:", src)
        self.assertIn("the remaining dispatches for this entity are on the", src)
        for stale in ("located in the archive",
                      "traced to the archive",
                      "the rest of the archive is on the full record"):
            self.assertNotIn(stale, src)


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


def build_single_dossier_site(body: str, summaries: list[str]):
    """Build a one-dossier site whose deep dive lands on one figure branch.

    Five dispatches is the threshold at which a company opens a dossier and gets
    a deep dive, so a branch can be rendered without adding another dossier to
    the shared fixture above. Returns (tmpdir, outdir, raw brief HTML).
    """
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    out = root / "out"
    settings = Settings(
        root=root,
        site={
            "name": "Signal Desk",
            "tagline": "The business of AI, tracked.",
            "description": "A test archive.",
            "language": "en-US",
            "seo_title": "AI Industry Intelligence | Signal Desk",
            "seo_description": "Track the business of AI.",
            "positioning": "AI industry intelligence",
            "logo": "",
        },
        navigation=[{"label": "Analysis", "path": "/briefs/"}],
        entities={},
        adsense={"enabled": False, "publisher_id": "", "slots": {}},
        monetization={"data_note": "Counted from the archive."},
        site_url="https://sift.example.com",
        db_path=root / "signals.db",
        out_dir=out,
    )
    db = Database(settings.db_path)
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    with db.session() as s:
        ent = Entity(key="arm", slug="arm", name="Arm", kind="company", derived=0)
        s.add(ent)
        s.flush()
        events = [Event(id=f"a{i}", title=f"Arm dispatch {i}",
                        url=f"https://www.reuters.com/2026/12/01/a{i}/",
                        summary=summary, so_what="A note.",
                        source_name="Reuters", category="tech",
                        published=now - timedelta(minutes=i), status="published")
                  for i, summary in enumerate(summaries)]
        s.add_all(events)
        s.flush()
        for ev in events:
            s.add(EventEntity(event_id=ev.id, entity_id=ent.id))
        s.add(Brief(entity_key="arm", title="Arm's royalty case", body=body,
                    event_count=len(events), generated_at=now, model="test"))
        s.commit()
    SiteGenerator(settings, db).generate()
    db.engine.dispose()
    return tmp, out


class TestFigureBlockBranches(unittest.TestCase):
    """The two branches no shared fixture reaches, rendered by the real template.

    The shared fixture has one dossier with a single unlocated figure, so the
    plural and the all-unlocated paths were only ever checked against the
    template source. Each case here gets its own throwaway site.
    """

    def _brief(self, body: str, summaries: list[str]):
        tmp, out, = build_single_dossier_site(body, summaries)[:2]
        self.addCleanup(tmp.cleanup)
        page = out / "briefs" / "arm.html"
        self.assertTrue(page.exists(), "the dossier did not render")
        raw = page.read_text(encoding="utf-8")
        return raw, visible_text(raw), rendered_text(raw)

    def _assert_pills_are_separated(self, raw: str, spoken: str):
        """Each stray figure must stay its own token once the tags are gone."""
        pills = pill_values(raw)
        self.assertGreaterEqual(len(pills), 2, "this branch needs two strays")
        for left, right in zip(pills, pills[1:]):
            self.assertNotIn(left + right, spoken,
                             "pill values ran together in the visible text")
        self.assertIn(", ".join(pills), spoken,
                      "the unlocated list needs an explicit separator")

    def test_two_unlocated_figures_are_counted_in_the_plural(self):
        """One traced plus two strays: the block must say "2 ... are listed"."""
        raw, text, spoken = self._brief(
            "A judgment paragraph.\n\nA heading\n\n"
            "The $70B royalty target is the whole argument.\n\n"
            "A stray 55% and a stray 66% appear here.",
            ["Arm raised its royalty target to $70B.",
             "No number in this dispatch.", "No number here.",
             "Nothing numeric.", "Also nothing numeric."])
        self.assertIn("1 of 3 figures trace to a dispatch listed below", text)
        self.assertIn(
            "2 could not be located in this dossier's dispatches and are listed", text)
        self.assertNotIn("located in the archive", text)
        self.assertNotIn("traced to the archive", text)
        # evidence state: both strays sit in the unlocated list, none in the table
        self.assertIn("Not located in this dossier's dispatches:", text)
        self.assertEqual(raw.count('<span class="pill">'), 2, "one pill per stray")
        self.assertIn('<span class="pill">55%</span>', raw)
        self.assertIn('<span class="pill">66%</span>', raw)
        self._assert_pills_are_separated(raw, spoken)
        rows = re.search(r"<table class=\"data-table\">(.*?)</table>", raw, re.S)
        self.assertIsNotNone(rows)
        # the ledger normalises the unit, so the traced figure reads "$70"
        self.assertIn("$70", rows.group(1))
        self.assertNotIn("55%", rows.group(1))
        self.assertNotIn("66%", rows.group(1))

    def test_no_located_figure_uses_the_singular_verdict(self):
        """Nothing traced: the block drops the table and states the verdict."""
        raw, text, spoken = self._brief(
            "A judgment paragraph.\n\nA heading\n\n"
            "The whole case leans on 48% and 61% with no dispatch behind them.",
            ["No number in this dispatch.", "Nothing numeric.", "No number here.",
             "Still nothing numeric.", "Nothing at all."])
        self.assertIn(
            "No figure in this deep dive could be traced to this dossier's dispatches.", text)
        self.assertIn("Not located in this dossier's dispatches:", text)
        self.assertNotIn("located in the archive", text)
        self.assertNotIn("traced to the archive", text)
        self.assertNotIn("figures trace to a dispatch listed below", text)
        self.assertNotIn('<th>Figure</th>', raw, "no table when nothing was located")
        self.assertEqual(raw.count('<span class="pill">'), 2, "both strays are listed")
        self.assertIn('<span class="pill">48%</span>', raw)
        self.assertIn('<span class="pill">61%</span>', raw)
        self._assert_pills_are_separated(raw, spoken)


if __name__ == "__main__":
    unittest.main()
