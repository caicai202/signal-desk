"""Product entities: config-driven classification and the publication switch.

The product kind exists so that /companies/ stops filling with software names.
It is deliberately allowed to be *correct* while product pages stay unpublished:
`entity_rules.publish_products: false` hides every entry point at once, so no
tag, co-occurrence list, listing or sitemap entry can point at a page that was
never written.
"""

import re
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import src.pipeline.entities as entities_mod  # noqa: E402
from src.config import Settings  # noqa: E402
from src.pipeline.entities import (  # noqa: E402
    classify_kind,
    entity_vocab,
    is_generic_word,
    is_publishable_entity,
)
from src.site.generator import KIND_DIRS, SiteGenerator, entity_path, renders_page  # noqa: E402
from src.storage.db import Database, Entity, Event, EventEntity  # noqa: E402

SITE_URL = "https://sift.ccwu.cc"


def build_site(root: Path, publish_products: bool) -> Path:
    """Two events on one product, rendered with the switch on or off."""
    db_path = root / "signals.db"
    out = root / ("out_on" if publish_products else "out_off")
    settings = Settings(
        root=root,
        site={"name": "Signal Desk", "tagline": "", "description": "test", "language": "en-US"},
        navigation=[{"label": "Latest", "path": "/"}],
        entities={},
        entity_rules={"publish_products": publish_products},
        adsense={"enabled": False, "publisher_id": "", "slots": {}},
        site_url=SITE_URL,
        db_path=db_path,
        out_dir=out,
    )
    db = Database(db_path)
    now = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
    with db.session() as s:
        product = Entity(key="chatgpt", slug="chatgpt", name="ChatGPT", kind="product", derived=0)
        company = Entity(key="openai", slug="openai", name="OpenAI", kind="company", derived=0)
        s.add_all([product, company])
        s.flush()
        events = [
            Event(
                id=f"e{i}",
                title=f"OpenAI ships a ChatGPT update, part {i}",
                url=f"https://www.reuters.com/2026/11/30/chatgpt-{i}/",
                summary="Product update", so_what="Distribution matters.",
                source_name="Reuters", category="tech", published=now, status="published",
            )
            for i in (1, 2)
        ]
        s.add_all(events)
        s.flush()
        for ev in events:
            s.add(EventEntity(event_id=ev.id, entity_id=product.id))
            s.add(EventEntity(event_id=ev.id, entity_id=company.id))
        s.commit()
    SiteGenerator(settings, db).generate()
    db.engine.dispose()
    return out


class TestVocabIsConfigDriven(unittest.TestCase):
    """`config/site.yaml` is the only definition of a product."""

    def test_shipped_config_is_loaded(self):
        vocab = entity_vocab(force=True)
        self.assertIn("chatgpt", vocab.products)
        self.assertIn("claude", vocab.products)
        # The queue grows as reviews find new artifacts; what must hold is that
        # it loaded and that every entry carries a reason a reviewer can act on.
        self.assertGreaterEqual(len(vocab.hold), 5)
        for key in ("chat", "current", "muse", "quick", "instinct"):
            self.assertIn(key, vocab.hold)
        for key, reason in vocab.hold.items():
            with self.subTest(key=key):
                self.assertTrue(reason.strip(), f"{key} needs a recorded reason")

    def test_editing_the_yaml_changes_classification(self):
        tmp = tempfile.TemporaryDirectory()
        original = entities_mod.SITE_YAML
        try:
            path = Path(tmp.name) / "site.yaml"
            path.write_text(
                "entities:\n"
                "  products:\n"
                "    Fooapp: {slug: fooapp}\n"
                "entity_rules:\n"
                "  categories: [foocat]\n"
                "  hold:\n"
                "    barhold: 'test hold'\n",
                encoding="utf-8",
            )
            entities_mod.SITE_YAML = path
            entities_mod.entity_vocab(force=True)
            self.assertEqual(classify_kind("Fooapp"), "product")
            self.assertEqual(classify_kind("FooCat"), "topic")
            self.assertFalse(is_publishable_entity("Barhold", 1, 9))
        finally:
            entities_mod.SITE_YAML = original
            entities_mod.entity_vocab(force=True)
            tmp.cleanup()

    def test_no_second_product_list_in_python(self):
        # A hard-coded name would drift from the YAML; this fails loudly if one
        # is reintroduced anywhere in the module.
        source = Path(entities_mod.__file__).read_text(encoding="utf-8")
        for name in ("ChatGPT", "Claude", "PowerPoint", "Azure"):
            with self.subTest(name=name):
                self.assertNotIn(name, source)


class TestKindClassification(unittest.TestCase):
    def test_products_are_products(self):
        for name in ("ChatGPT", "Claude", "Azure", "Excel", "Siri", "PowerPoint"):
            with self.subTest(name=name):
                self.assertEqual(classify_kind(name), "product")

    def test_category_words_are_topics(self):
        for name in ("Biotech", "Fintech", "Robotics", "Nudify"):
            with self.subTest(name=name):
                self.assertEqual(classify_kind(name), "topic")

    def test_places_are_topics(self):
        for name in ("Belgium", "Iran", "Texas", "Virginia", "Sydney", "Yale"):
            with self.subTest(name=name):
                self.assertEqual(classify_kind(name), "topic")

    def test_company_is_still_company(self):
        for name in ("Nuvacore", "Coatue", "Megaspeed", "Arm"):
            with self.subTest(name=name):
                self.assertEqual(classify_kind(name), "company")


class TestHold(unittest.TestCase):
    def test_held_entities_do_not_publish(self):
        for name in ("Chat", "Current", "Muse", "Quick", "Instinct"):
            with self.subTest(name=name):
                self.assertFalse(is_publishable_entity(name, 1, 5))

    def test_hold_does_not_touch_kind_or_vocabulary(self):
        # The hold is a publication decision, not a reclassification.
        self.assertEqual(classify_kind("Instinct"), "company")
        self.assertEqual(classify_kind("Chat"), "company")
        self.assertFalse(is_generic_word("Instinct"))


class TestPaths(unittest.TestCase):
    def test_product_dossier_path(self):
        ent = type("E", (), {"kind": "product", "slug": "chatgpt"})()
        self.assertEqual(entity_path(ent), "/products/chatgpt")

    def test_unknown_kind_falls_back_to_topics(self):
        ent = type("E", (), {"kind": "widget", "slug": "x"})()
        self.assertEqual(entity_path(ent), "/topics/x")

    def test_every_kind_has_a_directory(self):
        for kind in ("company", "person", "topic", "product"):
            with self.subTest(kind=kind):
                self.assertIn(kind, KIND_DIRS)


class TestRenderPredicate(unittest.TestCase):
    def test_single_event_never_has_a_page(self):
        for kind in ("company", "topic", "person", "product"):
            with self.subTest(kind=kind):
                self.assertFalse(renders_page(kind, 1, True))

    def test_product_needs_the_switch(self):
        self.assertFalse(renders_page("product", 3, False))
        self.assertTrue(renders_page("product", 3, True))

    def test_other_kinds_ignore_the_switch(self):
        self.assertTrue(renders_page("company", 2, False))
        self.assertTrue(renders_page("topic", 2, False))


class TestProductPublication(unittest.TestCase):
    """The switch must hide or reveal every entry point together."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.off = build_site(self.root / "off", publish_products=False)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_product_page_when_disabled(self):
        self.assertFalse((self.off / "products" / "chatgpt.html").exists())
        self.assertFalse((self.off / "products" / "index.html").exists())

    def test_sitemap_has_no_product_urls(self):
        xml = (self.off / "sitemap.xml").read_text(encoding="utf-8")
        self.assertNotIn("/products/", xml)

    def test_event_page_has_no_dead_product_link(self):
        html = (self.off / "events" / "e1.html").read_text(encoding="utf-8")
        self.assertNotIn("/products/", html)
        # The company it belongs to is still linked
        self.assertIn("/companies/openai", html)

    def test_company_listing_unaffected(self):
        html = (self.off / "companies" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("/products/", html)
        self.assertIn("OpenAI", html)

    def test_enabled_switch_publishes_everywhere(self):
        root = self.root / "on"
        out = build_site(root, publish_products=True)
        self.assertTrue((out / "products" / "chatgpt.html").exists())
        self.assertTrue((out / "products" / "index.html").exists())
        sitemap = (out / "sitemap.xml").read_text(encoding="utf-8")
        # Whether a dossier reaches the sitemap now depends on its rendered
        # length (MIN_HUB_WORDS), not on the publication switch: the switch
        # decides that the page exists at all. This fixture's product page is
        # far shorter than the floor, so it is correctly held back — the page
        # still exists and is still linked from its dispatch (asserted below).
        self.assertNotIn("/products/chatgpt", sitemap)
        event_html = (out / "events" / "e1.html").read_text(encoding="utf-8")
        self.assertIn("/products/chatgpt", event_html)
        # Every internal link emitted must resolve to a file we wrote.
        for page in out.rglob("*.html"):
            for href in re.findall(r'href="(/[^"#?]*)"', page.read_text(encoding="utf-8")):
                if not href.endswith("/") and "." in Path(href).name:
                    continue
                target = out / href.strip("/")
                candidates = [target / "index.html", target.with_suffix(".html")]
                self.assertTrue(
                    any(c.exists() for c in candidates),
                    f"dead link {href} on {page.relative_to(out)}",
                )


if __name__ == "__main__":
    unittest.main()
