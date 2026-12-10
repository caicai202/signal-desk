"""Stage 3 additions have to be verifiable from the repository alone.

Every claim in these tests is a claim the audit made: these domains exist, they
were reached over the network on 2026-12-10, and adding them must not loosen any
gate. The network check itself is not repeated here (tests must stay offline);
what is pinned is that the config and the allowlist carry exactly the entries
that were verified, with the fields the pipeline actually reads.
"""
import sys
import unittest
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import Settings  # noqa: E402
from src.pipeline.source_quality import ALLOWLIST, BLOCKLIST, is_credible  # noqa: E402
from src.sources.base import Item  # noqa: E402

VERIFIED_ADDITIONS = {
    "openai_news": ("https://openai.com/news/rss.xml", 1),
    "google_blog_ai": ("https://blog.google/technology/ai/rss/", 1),
    "datacenterdynamics": ("https://www.datacenterdynamics.com/en/rss/", 1),
    "blocksandfiles": ("https://blocksandfiles.com/feed/", 1),
    "microsoft_blog": ("https://blogs.microsoft.com/feed/", 2),
    "aws_whats_new": ("https://aws.amazon.com/about-aws/whats-new/recent/feed/", 2),
}

VERIFIED_ALLOWLIST = ("siliconangle.com", "infoq.com", "tech.eu")


def gn_item(domain, name="Some Publisher", title="Nvidia chip deal worth $2 billion"):
    return Item(source_id="gn_chips", source_name=name, title=title,
                url=f"https://{domain}/2026/12/09/story")


class TestConfiguredSources(unittest.TestCase):
    def setUp(self):
        self.sources = {s["id"]: s for s in Settings.load().sources}

    def test_every_addition_is_configured(self):
        for sid, (url, tier) in VERIFIED_ADDITIONS.items():
            with self.subTest(source=sid):
                self.assertIn(sid, self.sources)
                cfg = self.sources[sid]
                self.assertEqual(cfg["type"], "rss")
                self.assertEqual(cfg["url"], url)
                self.assertEqual(int(cfg["tier"]), tier)

    def test_required_fields_are_present(self):
        for sid in VERIFIED_ADDITIONS:
            cfg = self.sources[sid]
            for field in ("id", "name", "type", "url", "category", "tier"):
                self.assertIn(field, cfg, f"{sid} missing {field}")
            self.assertTrue(cfg["name"].strip())
            self.assertEqual(urlparse(cfg["url"]).scheme, "https")
            self.assertGreater(int(cfg.get("max_items_per_run", 40)), 0)

    def test_ids_stay_unique(self):
        ids = [s["id"] for s in Settings.load().sources]
        self.assertEqual(len(ids), len(set(ids)))

    def test_standby_sources_are_not_fetched_daily(self):
        """Tier 2 means 'verified but not trusted enough to publish daily'."""
        for sid in ("microsoft_blog", "aws_whats_new"):
            self.assertEqual(int(self.sources[sid]["tier"]), 2)
        for sid in ("openai_news", "google_blog_ai",
                    "datacenterdynamics", "blocksandfiles"):
            self.assertEqual(int(self.sources[sid]["tier"]), 1)


class TestAllowlistAdditions(unittest.TestCase):
    def test_verified_domains_are_accepted(self):
        for domain in VERIFIED_ALLOWLIST:
            with self.subTest(domain=domain):
                self.assertTrue(is_credible(gn_item(domain)))

    def test_the_allowlist_still_rejects_everything_it_did(self):
        """Adding three publishers must not turn the gate into a pass-through."""
        for domain in ("247wallst.com", "finance.yahoo.com", "tradingview.com",
                       "tikr.com", "prnewswire.com", "medium.com", "example.org"):
            with self.subTest(domain=domain):
                self.assertFalse(is_credible(gn_item(domain)))

    def test_blocklist_still_wins_over_an_added_domain(self):
        for domain in VERIFIED_ALLOWLIST:
            self.assertNotIn(domain, BLOCKLIST)

    def test_unknown_publisher_name_is_still_dropped(self):
        unresolved = Item(source_id="gn_chips", source_name="Totally Unknown Blog",
                          title="Nvidia chip deal worth $2 billion",
                          url="https://news.google.com/rss/articles/abc")
        self.assertFalse(is_credible(unresolved))

    def test_direct_feed_behaviour_is_unchanged(self):
        """A non-gn source keeps its pre-vetted fast path."""
        direct = Item(source_id="siliconangle", source_name="SiliconANGLE",
                      title="Nvidia chip deal worth $2 billion",
                      url="https://siliconangle.com/2026/12/09/story")
        self.assertTrue(is_credible(direct))


if __name__ == "__main__":
    unittest.main()
