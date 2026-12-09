"""The homepage is an edited front page, and something has to prove it.

Four promises, each one easy to break later with a harmless-looking edit:

1. The homepage states, in structured data, who publishes it — Organization and
   WebSite joined by @id, a logo URL that resolves, and `sameAs` limited to the
   profiles configured by hand. No invented handles.
2. Title, description and h1 carry the site's actual subject rather than only
   its slogan, and match the configuration rather than drifting away from it.
3. The homepage carries a selection, not the whole archive — and every dispatch
   it no longer lists is still one hop away on /latest/, which lists them all.
4. Trimming the homepage changed nothing else: canonical, the sitemap, robots,
   the feeds and ads.txt behave exactly as before.
"""
from __future__ import annotations

import json
import html
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from src.config import Settings
from src.site import SiteGenerator
import src.site.generator as generator_module
from src.site.generator import MIN_HUB_WORDS, visible_words
from src.pipeline.rewrite import CATEGORY_FRAME
from src.storage import Brief, Database, Entity, Event, EventEntity

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from verify_linkgraph import build_graph  # noqa: E402

SEO_TITLE = "AI Industry Intelligence: Deals, Funding & Launches | Signal Desk"
SEO_DESCRIPTION = "Track the business of AI — funding, launches and the people shaping it."
SAME_AS = "https://github.com/caicai202/signal-desk"


class HomepageFixture(unittest.TestCase):
    """Two entities, sixteen dispatches, one deep dive.

    `FEATURED_INDEX` puts an image on that event, which is what the generator
    uses to pick the lead dispatch — so a subclass can put the lead anywhere in
    the first fourteen and check what the front page does around it.
    """

    FEATURED_INDEX = None
    ADSENSE = {"enabled": False, "publisher_id": "", "slots": {}}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.out = root / "out"
        self.db_path = root / "signals.db"
        self.settings = Settings(
            root=root,
            site={
                "name": "Signal Desk",
                "tagline": "The business of AI, tracked.",
                "description": "A test archive.",
                "language": "en-US",
                "seo_title": SEO_TITLE,
                "seo_description": SEO_DESCRIPTION,
                "positioning": "AI industry intelligence — deals, funding and launches",
                "logo": "/logo-512.png",
                "same_as": [SAME_AS],
            },
            navigation=[{"label": "Analysis", "path": "/briefs/"},
                        {"label": "Latest", "path": "/latest/"}],
            entities={},
            adsense=self.ADSENSE,
            monetization={"data_note": "Counted from the archive."},
            site_url="https://sift.example.com",
            db_path=self.db_path,
            out_dir=self.out,
        )
        db = Database(self.db_path)
        self.addCleanup(db.engine.dispose)
        self.db = db
        now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        with db.session() as s:
            nvidia = Entity(key="nvidia", slug="nvidia", name="Nvidia",
                            kind="company", derived=0)
            chips = Entity(key="chips", slug="chips", name="Chips",
                           kind="topic", derived=0)
            s.add_all([nvidia, chips])
            s.flush()
            events = []
            # distinct timestamps keep the order deterministic: newest first
            for i in range(14):
                ev = Event(
                    id=f"n{i}", title=f"Nvidia dispatch {i} about AI capacity",
                    url=f"https://www.reuters.com/2026/12/01/nvidia-{i}/",
                    summary="Capacity", so_what=f"Judgment number {i}.",
                    source_name="Reuters", category="business",
                    published=now - timedelta(minutes=i), status="published")
                events.append(ev)
            for i in range(2):
                ev = Event(
                    id=f"c{i}", title=f"Chip policy note {i}",
                    url=f"https://www.reuters.com/2026/12/01/chips-{i}/",
                    summary="Policy", so_what=CATEGORY_FRAME["venture"],
                    source_name="Reuters", category="tech",
                    published=now - timedelta(minutes=14 + i), status="published")
                events.append(ev)
            if self.FEATURED_INDEX is not None:
                events[self.FEATURED_INDEX].image_path = "/images/lead.jpg"
            s.add_all(events)
            s.flush()
            for ev in events:
                s.add(EventEntity(event_id=ev.id,
                                  entity_id=nvidia.id if ev.id.startswith("n") else chips.id))
            s.add(Brief(entity_key="nvidia",
                        title="Nvidia's risk has moved from demand to Washington",
                        body="Opening judgment.\n\nA heading\n\nA paragraph of analysis.",
                        event_count=14, generated_at=now, model="test"))
            s.commit()
        SiteGenerator(self.settings, db).generate()

    def read(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding="utf-8")

    def homepage(self) -> str:
        return self.read("index.html")

    def graph(self) -> list[dict]:
        block = re.search(
            r'(?s)<script type="application/ld\+json">(.*?)</script>', self.homepage())
        self.assertIsNotNone(block, "homepage must carry structured data")
        return json.loads(block.group(1))["@graph"]


class TestHomepageStructuredData(HomepageFixture):
    def test_organization_and_website_are_in_one_graph(self):
        types = [node["@type"] for node in self.graph()]
        self.assertIn("Organization", types)
        self.assertIn("WebSite", types)

    def test_publisher_points_at_the_organization_by_id(self):
        nodes = {node["@type"]: node for node in self.graph()}
        self.assertEqual(
            nodes["WebSite"]["publisher"]["@id"],
            nodes["Organization"]["@id"],
        )

    def test_organization_has_a_resolvable_logo_url(self):
        org = {node["@type"]: node for node in self.graph()}["Organization"]
        self.assertEqual(org["logo"]["url"], "https://sift.example.com/logo-512.png")
        self.assertTrue((self.out / "logo-512.png").exists(),
                        "the logo URL must point at a file the build writes")

    def test_same_as_is_exactly_what_config_says(self):
        """No guessed handles: structured data may not claim profiles we do not own."""
        org = {node["@type"]: node for node in self.graph()}["Organization"]
        self.assertEqual(org["sameAs"], [SAME_AS])

    def test_same_as_is_omitted_when_unconfigured(self):
        from src.site.generator import _site_jsonld
        self.settings.site.pop("same_as")
        org = json.loads(_site_jsonld(self.settings))["@graph"][0]
        self.assertNotIn("sameAs", org)

    def test_webpage_name_matches_the_title(self):
        nodes = {node["@type"]: node for node in self.graph()}
        self.assertEqual(nodes["WebPage"]["name"], SEO_TITLE)


class TestHomepageCopy(HomepageFixture):
    def test_title_carries_the_subject_not_only_the_slogan(self):
        title = html.unescape(
            re.search(r"<title>(.*?)</title>", self.homepage()).group(1))
        self.assertEqual(title, SEO_TITLE)
        self.assertIn("AI Industry", title)

    def test_description_comes_from_config(self):
        desc = html.unescape(re.search(
            r'<meta name="description" content="(.*?)">', self.homepage()).group(1))
        self.assertEqual(desc, SEO_DESCRIPTION)

    def test_h1_is_the_positioning_line(self):
        h1 = re.search(r"<h1[^>]*>(.*?)</h1>", self.homepage()).group(1)
        self.assertIn("AI industry intelligence", h1)


class TestHomepageIsASelection(HomepageFixture):
    def test_homepage_lists_only_a_selection(self):
        linked = set(re.findall(r'href="(/events/[^"#]+)"', self.homepage()))
        self.assertLessEqual(len(linked), 15, "the homepage is a front page, not the archive")

    def test_homepage_points_at_the_full_chronology(self):
        self.assertIn('href="/latest/"', self.homepage())

    def test_latest_page_carries_every_dispatch(self):
        latest = self.read("latest/index.html")
        ids = set(re.findall(r'href="/events/([^"#]+)"', latest))
        with self.db.session() as s:
            published = {e.id for e in s.query(Event).filter(Event.status == "published")}
        self.assertEqual(ids, published,
                         "a dispatch missing from /latest/ has been orphaned by the trim")

    def test_latest_page_is_the_full_record(self):
        """Twelve tiny fixture titles do not clear the floor, so the page must be
        reachable and complete while staying out of the sitemap — the same rule
        the dossiers live under. The word floor is what decides submission."""
        words = visible_words(self.out / "latest" / "index.html")
        listed = "/latest/" in self.read("sitemap.xml")
        self.assertEqual(listed, words >= MIN_HUB_WORDS,
                         "sitemap inclusion must follow the word floor, not opinion")

    def test_deep_page_is_still_one_click_from_the_homepage(self):
        self.assertIn('href="/briefs/nvidia"', self.homepage())

    def test_every_deep_page_is_listed_on_the_analysis_index(self):
        index = self.read("briefs/index.html")
        self.assertIn('href="/briefs/nvidia"', index)


class TestDeepPageDiscovery(HomepageFixture):
    """A deep page that exists is not the same as a deep page a crawler finds.

    `test_latest_page_carries_every_dispatch` proves no event vanished from the
    rendered site. It says nothing about whether /briefs/<slug> has an inbound
    link, which is the thing that decides discovery.

    This reads the built directory through `scripts/verify_linkgraph.py` — the
    same resolver the release audit runs — rather than a second, simplified
    graph of its own. Two implementations would drift, and the one under test
    would be the one that never ships.
    """

    ORIGINS = frozenset({("https", "sift.example.com", 443)})

    def inbound(self) -> dict[str, set[str]]:
        _, graph = build_graph(self.out, self.ORIGINS)
        return graph

    def brief_urls(self) -> list[str]:
        return [
            f"/briefs/{p.stem}" for p in self.out.glob("briefs/*.html")
            if p.name != "index.html"
        ]

    def test_every_deep_page_has_two_inbound_paths(self):
        inbound = self.inbound()
        briefs = self.brief_urls()
        self.assertTrue(briefs, "fixture should have produced a deep page")
        for url in briefs:
            sources = inbound.get(url, set())
            self.assertGreaterEqual(
                len(sources), 2,
                f"{url} is reachable only from {sorted(sources) or 'nowhere'}",
            )

    def test_the_analysis_index_links_every_deep_page(self):
        index = self.read("briefs/index.html")
        for path in self.out.glob("briefs/*.html"):
            if path.name == "index.html":
                continue
            self.assertIn(f'href="/briefs/{path.stem}"', index)

    def test_entity_directories_link_each_other(self):
        """The /people/ index was an orphan: its dossiers were linked from
        events, the index itself from nowhere and not from the sitemap, so a
        crawler could index every person and never the page that lists them."""
        if not (self.out / "people" / "index.html").exists():
            self.skipTest("fixture has no person directory")
        self.assertIn('href="/people/"', self.read("companies/index.html"))
        sources = self.inbound().get("/people/", set())
        self.assertTrue(sources, "/people is linked from no page at all")
        self.assertNotEqual(sources, {"/people/"}, "self-link is not discovery")

    def test_deep_pages_are_not_reachable_only_through_javascript(self):
        """No `<a>` count above may come from a script: the graph is built from
        static HTML only, so a JS-only link simply does not appear in it."""
        home = self.homepage()
        self.assertNotIn("<script>location", home)
        self.assertRegex(home, r'<a\b[^>]*href="/briefs/')


class TestInFeedAdSlotMixin:
    """An ad that follows the sixth *visible* story, wherever the lead sits.

    The template counted `loop.index == 6`, which includes the lead dispatch's
    skipped iteration. That put the ad one story early whenever the lead was in
    the first six — and when the lead *was* the sixth item, that iteration was
    skipped entirely and the ad never rendered.
    """

    ADSENSE = {"enabled": True, "publisher_id": "ca-pub-1234567890123456",
               "slots": {"in_feed": "1111111111", "sidebar": "2222222222"}}

    def feed_segment(self) -> str:
        home = self.homepage()
        start = home.index('id="feed"')
        end = home.index('id="noResults"')
        return home[start:end]

    def test_the_ad_renders_exactly_once(self):
        self.assertEqual(self.feed_segment().count('class="ad"'), 1)

    def test_the_ad_follows_the_sixth_visible_story(self):
        segment = self.feed_segment()
        before_ad = segment.split('class="ad"')[0]
        self.assertEqual(
            len(re.findall(r'<article class="story', before_ad)), 6,
            "the in-feed slot must sit after six rendered stories, not after six loop iterations",
        )


class TestInFeedAdWithLeadFirst(TestInFeedAdSlotMixin, HomepageFixture):
    FEATURED_INDEX = 0


class TestInFeedAdWithLeadSixth(TestInFeedAdSlotMixin, HomepageFixture):
    # the exact case the old counter silently dropped
    FEATURED_INDEX = 5


class TestInFeedAdWithLeadLast(TestInFeedAdSlotMixin, HomepageFixture):
    FEATURED_INDEX = 13


class TestTrimChangedNothingElse(HomepageFixture):
    def test_canonical_is_unchanged(self):
        self.assertIn('rel="canonical" href="https://sift.example.com/"', self.homepage())

    def test_sitemap_still_ships_no_dispatches(self):
        xml = self.read("sitemap.xml")
        self.assertNotIn("/events/", xml)
        self.assertIn("/briefs/nvidia", xml)

    def test_feeds_still_written(self):
        for rel in ("feed.xml", "atom.xml"):
            self.assertTrue((self.out / rel).exists(), f"missing {rel}")

    def test_no_ads_txt_while_monetisation_is_off(self):
        self.assertFalse((self.out / "ads.txt").exists())

    def test_no_ad_script_on_the_homepage(self):
        self.assertNotIn("adsbygoogle.js", self.homepage())


class TestTitleFallbackIsShared(HomepageFixture):
    """If `seo_title` is unset, the page title and WebPage.name must not drift."""

    def test_jsonld_falls_back_to_the_same_title_as_the_page(self):
        from src.site.generator import _default_title, _site_jsonld
        self.settings.site.pop("seo_title")
        nodes = {n["@type"]: n for n in json.loads(_site_jsonld(self.settings))["@graph"]}
        self.assertEqual(nodes["WebPage"]["name"], _default_title(self.settings))
        self.assertEqual(_default_title(self.settings),
                         "Signal Desk — The business of AI, tracked.")


class TestEmptyArchive(unittest.TestCase):
    """An archive with nothing published still has to render /latest/ sanely."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.out = root / "out"
        self.db = Database(root / "signals.db")
        self.addCleanup(self.db.engine.dispose)
        self.settings = Settings(
            root=root,
            site={"name": "Signal Desk", "tagline": "The business of AI, tracked.",
                  "description": "A test archive.", "language": "en-US",
                  "seo_title": SEO_TITLE, "logo": "/logo-512.png"},
            navigation=[{"label": "Latest", "path": "/latest/"}],
            entities={}, adsense={"enabled": False, "publisher_id": "", "slots": {}},
            monetization={}, site_url="https://sift.example.com",
            db_path=root / "signals.db", out_dir=self.out,
        )
        SiteGenerator(self.settings, self.db).generate()

    def test_latest_page_is_still_written(self):
        self.assertTrue((self.out / "latest" / "index.html").exists())

    def test_latest_page_shows_an_empty_state(self):
        page = (self.out / "latest" / "index.html").read_text(encoding="utf-8")
        self.assertIn("No dispatches have been published yet.", page)
        self.assertNotIn('<article class="story">', page)


class TestBrandLogoIntegrity(unittest.TestCase):
    """Organization.logo must resolve on the deployed site, not just locally.

    The first version of the logo assertion checked that a file existed after a
    local build. That passes on a machine which happens to have the asset and
    fails in CI, where checkout only has what git tracks — which is exactly what
    happened: `brand/logo-512.png` was gitignored, so the deployed markup would
    have pointed at a 404. These two tests pin both halves of the fix.
    """

    def build(self, root: Path, logo: str, brand_dir: Path) -> Path:
        db = Database(root / "signals.db")
        settings = Settings(
            root=root,
            site={"name": "Signal Desk", "tagline": "The business of AI, tracked.",
                  "description": "A test archive.", "language": "en-US",
                  "logo": logo},
            navigation=[], entities={},
            adsense={"enabled": False, "publisher_id": "", "slots": {}},
            monetization={}, site_url="https://sift.example.com",
            db_path=root / "signals.db", out_dir=root / "out",
        )
        try:
            with mock.patch("src.site.generator.BRAND_DIR", brand_dir):
                SiteGenerator(settings, db).generate()
        finally:
            # Windows keeps the file locked until the engine lets go, and the
            # temp directory is removed by the caller.
            db.engine.dispose()
        return root / "out"

    def test_build_fails_when_the_configured_logo_is_missing(self):
        """Silently skipping the copy ships markup that claims a logo we do not serve."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty = root / "brand"
            empty.mkdir()
            with self.assertRaises(RuntimeError) as caught:
                self.build(root, "/logo-512.png", empty)
            self.assertIn("logo-512.png", str(caught.exception))

    def test_the_written_file_matches_the_url_in_structured_data(self):
        real_brand = Path(generator_module.__file__).resolve().parents[2] / "brand"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brand = root / "brand"
            brand.mkdir()
            shutil.copy2(real_brand / "logo-512.png", brand / "brand-mark.png")
            out = self.build(root, "/brand-mark.png", brand)
            self.assertTrue((out / "brand-mark.png").is_file(),
                            "the configured file name is what has to be written")
            self.assertFalse((out / "logo-512.png").exists(),
                             "a hard-coded output name would 404 against this config")
            page = (out / "index.html").read_text(encoding="utf-8")
            block = re.search(
                r'(?s)<script type="application/ld\+json">(.*?)</script>', page).group(1)
            org = {n["@type"]: n for n in json.loads(block)["@graph"]}["Organization"]
            self.assertEqual(org["logo"]["url"], "https://sift.example.com/brand-mark.png")


if __name__ == "__main__":
    unittest.main()
