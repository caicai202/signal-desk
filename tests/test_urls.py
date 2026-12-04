"""URL normalisation tests. Stdlib unittest only — no extra dependencies.

Run:  .venv/Scripts/python.exe -m unittest discover -s tests -v

These render a real mini-site from a real SQLite database, then crawl the
generated HTML exactly like a search engine would: canonical tags, internal
links, sitemap, feeds and assets.
"""

import re
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import Settings  # noqa: E402
from src.site.generator import SiteGenerator, entity_path, page_url, pretty_path  # noqa: E402
from src.storage.db import Brief, Database, Entity, Event, EventEntity  # noqa: E402

SITE_URL = "https://sift.ccwu.cc"

ASSETS = (".css", ".js", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".ico",
          "feed.xml", "atom.xml", "sitemap.xml", "robots.txt")


class LinkParser(HTMLParser):
    """Collect every URL-bearing attribute from a rendered page."""

    def __init__(self):
        super().__init__()
        self.links = []      # <a href>
        self.assets = []     # img/script/link stylesheet/icon/alternate
        self.canonicals = []  # <link rel=canonical>
        self.metas = []      # og:image etc

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        href = a.get("href")
        if href:
            if tag == "a":
                self.links.append(href)
            rel = (a.get("rel") or "").lower()
            if tag == "link" and "canonical" in rel:
                self.canonicals.append(href)
            if tag in ("link", "script", "img") or tag == "a":
                self.assets.append(href)
        src = a.get("src")
        if src:
            self.assets.append(src)
        if tag == "meta" and a.get("content"):
            self.metas.append(a["content"])


def parse(path: Path) -> LinkParser:
    p = LinkParser()
    p.feed(path.read_text(encoding="utf-8"))
    return p


def is_internal(url: str) -> bool:
    if url.startswith("//"):
        return False
    if url.startswith("http://") or url.startswith("https://"):
        return urlparse(url).netloc == urlparse(SITE_URL).netloc
    return url.startswith("/")


def local_path(url: str) -> str:
    if url.startswith("http"):
        return urlparse(url).path
    return url.split("#", 1)[0].split("?", 1)[0]


def file_for(out: Path, url_path: str) -> Path | None:
    """Map a public URL to the .html file Cloudflare Pages would serve."""
    p = url_path.rstrip("/")
    if p in ("", "/"):
        return out / "index.html"
    if (out / (p.lstrip("/") + ".html")).exists():
        return out / (p.lstrip("/") + ".html")
    if (out / p.lstrip("/") / "index.html").exists():
        return out / p.lstrip("/") / "index.html"
    if (out / p.lstrip("/")).exists():
        return out / p.lstrip("/")
    return None


class UrlSiteTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "signals.db"
        self.out = self.root / "out"
        self.settings = Settings(
            root=self.root,
            site={"name": "Signal Desk", "tagline": "The business of AI, tracked.",
                  "description": "A test archive.", "language": "en-US"},
            navigation=[
                {"label": "Latest", "path": "/"},
                {"label": "Analysis", "path": "/briefs/"},
                {"label": "Trends", "path": "/trending/"},
                {"label": "Companies", "path": "/companies/"},
                {"label": "Topics", "path": "/topics/"},
            ],
            entities={},
            adsense={"enabled": False, "publisher_id": "", "slots": {}},
            site_url=SITE_URL,
            db_path=self.db_path,
            out_dir=self.out,
        )
        db = Database(self.db_path)
        self.db = db
        now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
        with db.session() as s:
            ents = [
                Entity(key="nvidia", slug="nvidia", name="Nvidia", kind="company", derived=0),
                Entity(key="sam altman", slug="sam-altman", name="Sam Altman", kind="person", derived=0),
                Entity(key="chips", slug="chips", name="chips", kind="topic", derived=0),
            ]
            s.add_all(ents)
            s.flush()
            evs = [
                Event(id=f"e{i}", title=f"Nvidia AI chip export rules tighten - part {i}",
                      url=f"https://www.reuters.com/2026/11/30/nvidia-{i}/",
                      summary="Chip export policy", so_what="Exports are the constraint.",
                      source_name="Reuters", category="tech", published=now,
                      status="published")
                for i in (1, 2, 3, 4, 5)
            ]
            s.add_all(evs)
            s.flush()
            for ev in evs:
                for ent in ents:
                    s.add(EventEntity(event_id=ev.id, entity_id=ent.id))
            s.add(Brief(entity_key="nvidia", title="Nvidia deep dive",
                        body="A heading\n\nA paragraph of original analysis.",
                        event_count=5, generated_at=now, model="test"))
            s.commit()
        SiteGenerator(self.settings, db).generate()
        self.pages = sorted(self.out.rglob("*.html"))
        self.parsed = {p: parse(p) for p in self.pages}

    def tearDown(self):
        self.db.engine.dispose()
        self.tmp.cleanup()

    def all_internal_links(self):
        for path, parsed in self.parsed.items():
            for href in parsed.links:
                if is_internal(href):
                    yield path, href

    def sitemap_locs(self):
        xml = (self.out / "sitemap.xml").read_text(encoding="utf-8")
        return re.findall(r"<loc>([^<]+)</loc>", xml)


class TestPrettyPath(UrlSiteTestCase):
    def test_pretty_path_mappings(self):
        self.assertEqual(pretty_path("index.html"), "/")
        self.assertEqual(pretty_path("companies/index.html"), "/companies/")
        self.assertEqual(pretty_path("events/abc.html"), "/events/abc")
        self.assertEqual(pretty_path("briefs/nvidia.html"), "/briefs/nvidia")

    def test_page_url_and_entity_path(self):
        self.assertEqual(page_url("events", "e1"), "/events/e1")
        self.assertEqual(page_url(), "/")
        ent = type("E", (), {"kind": "person", "slug": "sam-altman"})()
        self.assertEqual(entity_path(ent), "/people/sam-altman")


class TestGeneratedFiles(UrlSiteTestCase):
    def test_files_keep_html_extension(self):
        self.assertTrue((self.out / "index.html").exists())
        self.assertTrue((self.out / "events" / "e1.html").exists())
        self.assertTrue((self.out / "companies" / "nvidia.html").exists())
        self.assertTrue((self.out / "people" / "sam-altman.html").exists())
        self.assertTrue((self.out / "topics" / "chips.html").exists())
        self.assertTrue((self.out / "briefs" / "nvidia.html").exists())
        self.assertFalse((self.out / "events" / "e1").exists())


class TestInternalLinks(UrlSiteTestCase):
    def test_no_internal_page_link_ends_with_html(self):
        bad = [(str(p.relative_to(self.out)), href)
               for p, href in self.all_internal_links()
               if local_path(href).endswith(".html")]
        self.assertEqual(bad, [], f"internal links still point at .html: {bad[:5]}")

    def test_every_internal_link_resolves_to_a_file(self):
        broken = []
        for p, href in self.all_internal_links():
            if file_for(self.out, local_path(href)) is None:
                broken.append((str(p.relative_to(self.out)), href))
        self.assertEqual(broken, [], f"broken internal links: {broken[:5]}")

    def test_asset_extensions_are_intact(self):
        for required in ("/feed.xml", "/atom.xml", "/favicon.svg", "/sitemap.xml"):
            self.assertTrue(any(local_path(h) == required
                                for parsed in self.parsed.values()
                                for h in parsed.assets),
                            f"asset reference missing: {required}")
        for name in ("feed.xml", "atom.xml", "favicon.svg", "sitemap.xml",
                     "robots.txt", "404.html"):
            self.assertTrue((self.out / name).exists(), f"asset file missing: {name}")


class TestCanonical(UrlSiteTestCase):
    def test_canonical_matches_the_public_url(self):
        for path, parsed in self.parsed.items():
            if path.name == "404.html":
                continue
            rel = str(path.relative_to(self.out)).replace("\\", "/")
            expected = SITE_URL + pretty_path(rel)
            self.assertEqual(parsed.canonicals, [expected], f"canonical wrong on {rel}")

    def test_canonicals_are_unique(self):
        seen = [c for parsed in self.parsed.values() for c in parsed.canonicals]
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(len(seen), len(self.pages) - 1)  # 404 has none

    def test_404_has_no_canonical(self):
        self.assertEqual(self.parsed[self.out / "404.html"].canonicals, [])


class TestSitemapAndFeeds(UrlSiteTestCase):
    def test_sitemap_urls_are_extensionless_unique_and_alive(self):
        locs = self.sitemap_locs()
        self.assertTrue(locs)
        self.assertEqual(len(locs), len(set(locs)))
        for loc in locs:
            self.assertTrue(loc.startswith(SITE_URL), loc)
            path = urlparse(loc).path
            self.assertFalse(path.endswith(".html"), loc)
            self.assertIsNotNone(file_for(self.out, path), f"sitemap dead URL: {loc}")

    def test_feeds_have_no_html_links(self):
        for name in ("feed.xml", "atom.xml"):
            text = (self.out / name).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"/events/[a-z0-9]+\.html")
            self.assertIn(f"{SITE_URL}/events/e1", text)

    def test_jsonld_uses_pretty_urls(self):
        for name, expected in (("events/e1.html", f"{SITE_URL}/events/e1"),
                               ("briefs/nvidia.html", f"{SITE_URL}/briefs/nvidia")):
            text = (self.out / name).read_text(encoding="utf-8")
            self.assertIn(f'"mainEntityOfPage": "{expected}"', text)
            self.assertNotRegex(text, r'"mainEntityOfPage": "[^"]+\.html"')

    def test_robots_points_at_sitemap_asset(self):
        text = (self.out / "robots.txt").read_text(encoding="utf-8")
        self.assertIn(f"Sitemap: {SITE_URL}/sitemap.xml", text)


if __name__ == "__main__":
    unittest.main()
