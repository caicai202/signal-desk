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
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from src.config import Settings
from src.site import SiteGenerator
from src.site.generator import MIN_HUB_WORDS, visible_words
from src.pipeline.rewrite import CATEGORY_FRAME
from src.storage import Brief, Database, Entity, Event, EventEntity

SEO_TITLE = "AI Industry Intelligence: Deals, Funding & Launches | Signal Desk"
SEO_DESCRIPTION = "Track the business of AI — funding, launches and the people shaping it."
SAME_AS = "https://github.com/caicai202/signal-desk"


class HomepageFixture(unittest.TestCase):
    """Two entities, twelve dispatches, one deep dive."""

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
            adsense={"enabled": False, "publisher_id": "", "slots": {}},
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
            for i in range(10):
                ev = Event(
                    id=f"n{i}", title=f"Nvidia dispatch {i} about AI capacity",
                    url=f"https://www.reuters.com/2026/12/01/nvidia-{i}/",
                    summary="Capacity", so_what=f"Judgment number {i}.",
                    source_name="Reuters", category="business",
                    published=now, status="published")
                events.append(ev)
            for i in range(2):
                ev = Event(
                    id=f"c{i}", title=f"Chip policy note {i}",
                    url=f"https://www.reuters.com/2026/12/01/chips-{i}/",
                    summary="Policy", so_what=CATEGORY_FRAME["venture"],
                    source_name="Reuters", category="tech",
                    published=now, status="published")
                events.append(ev)
            s.add_all(events)
            s.flush()
            for ev in events:
                s.add(EventEntity(event_id=ev.id,
                                  entity_id=nvidia.id if ev.id.startswith("n") else chips.id))
            s.add(Brief(entity_key="nvidia",
                        title="Nvidia's risk has moved from demand to Washington",
                        body="Opening judgment.\n\nA heading\n\nA paragraph of analysis.",
                        event_count=10, generated_at=now, model="test"))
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
    link, which is the thing that decides discovery. So this class reads the
    built directory the way a crawler would — plain `<a href>`, no JavaScript —
    and requires at least two independent inbound paths per deep page.
    """

    LINK = re.compile(r'<a\b[^>]*?\bhref="(/[^"#?]+)"', re.I)

    def graph(self) -> dict[str, set[str]]:
        inbound: dict[str, set[str]] = {}
        for path in self.out.rglob("*.html"):
            url = "/" + str(path.relative_to(self.out)).replace("\\", "/")
            url = re.sub(r"(^/index\.html$|/index\.html$)", "/", url)
            url = re.sub(r"\.html$", "", url)
            page = path.read_text(encoding="utf-8")
            page = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", page)
            for href in self.LINK.findall(page):
                href = href.rstrip("/") or "/"
                if href != url.rstrip("/"):
                    inbound.setdefault(href, set()).add(url.rstrip("/"))
        return inbound

    def brief_urls(self) -> list[str]:
        return [
            f"/briefs/{p.stem}" for p in self.out.glob("briefs/*.html")
            if p.name != "index.html"
        ]

    def test_every_deep_page_has_two_inbound_paths(self):
        inbound = self.graph()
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
        sources = self.graph().get("/people", set())
        self.assertTrue(sources, "/people is linked from no page at all")
        self.assertNotEqual(sources, {"/people"}, "self-link is not discovery")

    def test_deep_pages_are_not_reachable_only_through_javascript(self):
        """No `<a>` count above may come from a script: the graph is built from
        static HTML only, so a JS-only link simply does not appear in it."""
        home = self.homepage()
        self.assertNotIn("<script>location", home)
        self.assertRegex(home, r'<a\b[^>]*href="/briefs/')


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


if __name__ == "__main__":
    unittest.main()
