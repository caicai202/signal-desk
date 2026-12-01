"""Gate tests for Signal Desk. Stdlib unittest only — no extra dependencies.

Run:  .venv/Scripts/python.exe -m unittest discover -s tests -v
"""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402

from src.config import Settings  # noqa: E402
from src.pipeline.entities import (  # noqa: E402
    EntityExtractor,
    classify_kind,
    is_generic_word,
    is_publishable_entity,
)
from src.pipeline.source_quality import ARCHIVE_SOURCE_ID, is_credible  # noqa: E402
from src.sources.base import Item, make_id  # noqa: E402
from src.storage.db import Database, Entity, Event, EventEntity  # noqa: E402


def item(url, source_id="gn_test", source_name="", title="AI chip deal", summary=""):
    return Item(source_id=source_id, source_name=source_name, title=title, url=url, summary=summary)


class TestEntityGate(unittest.TestCase):
    """Thin-page prevention: the words that actually reached production."""

    JUNK = [
        "Board", "Mystery", "November", "Valued", "Malaysian",
        "Information", "Decoder", "Merger", "MarketWatch", "Chip",
        "December", "Friday", "Group", "Analysis", "Tariff",
    ]

    LEGIT = [
        "Nvidia", "Nuvacore", "Anthropic", "OpenAI", "SpaceX", "Gigabyte",
        "Sakana", "Jensen Huang", "Dario Amodei", "TSMC", "IBM",
    ]

    def test_junk_names_are_generic(self):
        for name in self.JUNK:
            with self.subTest(name=name):
                self.assertTrue(is_generic_word(name), f"{name} should be rejected")

    def test_legit_names_are_not_generic(self):
        for name in self.LEGIT:
            with self.subTest(name=name):
                self.assertFalse(is_generic_word(name), f"{name} should be allowed")

    def test_curated_entity_always_publishes(self):
        # "funding" is an ordinary word but a hand-vetted topic.
        self.assertTrue(is_publishable_entity("funding", 0, 0))
        self.assertTrue(is_generic_word("funding"))  # still generic in shape

    def test_confident_discovery_publishes_with_one_event(self):
        self.assertTrue(is_publishable_entity("Nuvacore", 1, 1))

    def test_pending_entity_needs_two_events(self):
        self.assertFalse(is_publishable_entity("Nuvacore", 2, 1))
        self.assertTrue(is_publishable_entity("Nuvacore", 2, 2))

    def test_pending_entity_still_blocked_by_word_list(self):
        self.assertFalse(is_publishable_entity("November", 2, 9))

    def test_domain_fragments_rejected(self):
        for name in ("bloomberg-com", "techcrunch-ai", "the-decoder"):
            with self.subTest(name=name):
                self.assertTrue(is_generic_word(name))


class TestLowercaseHeuristic(unittest.TestCase):
    """An unknown capitalised word that also appears lower-case is a noun."""

    def test_noun_detected(self):
        # Appears capitalised once and lower-case once -> ordinary noun.
        self.assertTrue(EntityExtractor._also_lowercase("Board", "Nvidia board approves deal, Board says"))
        self.assertTrue(EntityExtractor._also_lowercase("Valued", "valued at $2.2 billion, Valued by investors"))

    def test_capitalised_only_is_not_flagged(self):
        # Only ever seen with a capital: the word list has to catch it, not this.
        self.assertFalse(EntityExtractor._also_lowercase("Board", "Board seat at Nvidia"))

    def test_proper_noun_not_flagged(self):
        self.assertFalse(EntityExtractor._also_lowercase("Nuvacore", "Nuvacore raises $200m"))

    def test_case_insensitive_counting(self):
        # Appears twice: once capitalised, once not.
        self.assertTrue(EntityExtractor._also_lowercase("Mystery", "Mystery solved, no mystery left"))


class TestSourceGate(unittest.TestCase):
    """Publisher quality. The archive probe must not bypass the allowlist."""

    def test_blocked_domain_rejected_even_for_archive_probe(self):
        it = item(
            "https://www.kalkinemedia.com/nuix-takeover",
            source_id=ARCHIVE_SOURCE_ID, source_name="Kalkine Media",
        )
        self.assertFalse(is_credible(it))

    def test_blocked_domain_rejected_for_google_news_item(self):
        it = item("https://247wallst.com/tech/foo", source_id="gn_ai", source_name="24/7 Wall St.")
        self.assertFalse(is_credible(it))

    def test_allowlisted_domain_accepted_for_archive_probe(self):
        it = item("https://www.reuters.com/tech/foo", source_id=ARCHIVE_SOURCE_ID, source_name="Reuters")
        self.assertTrue(is_credible(it))

    def test_unresolved_google_link_uses_publisher_name(self):
        url = "https://news.google.com/rss/articles/CBMiabc123"
        self.assertTrue(is_credible(item(url, source_name="Bloomberg")))
        self.assertFalse(is_credible(item(url, source_name="WBFF")))

    def test_direct_feed_bypasses_allowlist(self):
        it = item("https://news.ycombinator.com/item?id=1", source_id="hackernews", source_name="Hacker News")
        self.assertTrue(is_credible(it))

    def test_archive_probe_is_not_a_direct_feed(self):
        it = item("https://unknownblog.example/post", source_id=ARCHIVE_SOURCE_ID, source_name="Unknown Blog")
        self.assertFalse(is_credible(it))

    def test_vendor_newsroom_needs_ai_signal(self):
        consumer = item(
            "https://www.apple.com/newsroom/2026/11/apple-unveils-red-collection/",
            source_id="gn_vendor", source_name="Apple",
            title="Apple unveils (RED) collection for World AIDS Day",
        )
        self.assertFalse(is_credible(consumer))
        ai = item(
            "https://www.apple.com/newsroom/2026/11/apple-intelligence-languages/",
            source_id="gn_vendor", source_name="Apple",
            title="Apple Intelligence expands to more languages",
        )
        self.assertTrue(is_credible(ai))


class TestKindClassification(unittest.TestCase):
    """Geography and policy terms are not companies."""

    def test_geography_is_topic(self):
        for name in ("Beijing", "Israel", "Malaysia", "Singapore"):
            with self.subTest(name=name):
                self.assertEqual(classify_kind(name), "topic")

    def test_policy_is_topic(self):
        self.assertEqual(classify_kind("AI Act"), "topic")
        self.assertEqual(classify_kind("Export Controls"), "topic")

    def test_company_stays_company(self):
        for name in ("Nuvacore", "Anthropic", "Gigabyte"):
            with self.subTest(name=name):
                self.assertEqual(classify_kind(name), "company")


class TestForeignKeyEnforcement(unittest.TestCase):
    """The listener used to be registered after create_all(), leaving FK off."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test.db"
        self.db = Database(self.db_path)

    def tearDown(self):
        self.db.engine.dispose()
        self.tmp.cleanup()

    def test_pragma_is_on_for_pooled_connection(self):
        with self.db.engine.connect() as conn:
            self.assertEqual(conn.exec_driver_sql("PRAGMA foreign_keys").scalar(), 1)

    def test_pragma_is_on_for_every_session(self):
        for _ in range(3):
            with self.db.session() as s:
                self.assertEqual(s.execute(text("PRAGMA foreign_keys")).scalar(), 1)

    def test_assert_foreign_keys_does_not_raise(self):
        self.db.assert_foreign_keys()

    def test_delete_entity_cascades_to_links(self):
        url = "https://www.reuters.com/tech/cascade-test"
        with self.db.session() as s:
            s.add(Event(id=make_id(url), title="Cascade test", url=url, status="published"))
            s.commit()
        ent = self.db.ensure_entity("Nuvacore", "nuvacore", "company", derived=1)
        self.db.link(make_id(url), [ent.id])
        with self.db.session() as s:
            self.assertEqual(s.query(EventEntity).count(), 1)
            s.execute(text("DELETE FROM entities WHERE id = :i"), {"i": ent.id})
            s.commit()
            self.assertEqual(s.query(EventEntity).count(), 0, "ON DELETE CASCADE did not run")

    def test_pending_entity_is_promoted_not_demoted(self):
        e1 = self.db.ensure_entity("Nuvacore", "nuvacore", "company", derived=2)
        self.assertEqual(e1.derived, 2)
        e2 = self.db.ensure_entity("Nuvacore", "nuvacore", "company", derived=1)
        self.assertEqual(e2.derived, 1, "confident discovery should promote a pending row")
        e3 = self.db.ensure_entity("Nuvacore", "nuvacore", "company", derived=2)
        self.assertEqual(e3.derived, 1, "a pending sighting must not demote a confident row")


class TestDiscoveryRules(unittest.TestCase):
    """The rules that removed the 30 pollution candidates without a blacklist.

    Four of them are structural (entity decoding, contraction stems, publisher
    tails, cross-sentence joins), one re-files category words as topics, and
    the rest is vocabulary — because the audit showed that capitalisation
    cannot separate "Now" from "Nuvacore".
    """

    # Every word below reached production as a company entity on 2026-12-01.
    AUDIT_WORDS = [
        "Administration", "Ball", "Complicating", "Democrats", "Dropped",
        "Empire", "Founders", "Interest", "Irish", "Need", "Now", "Per",
        "Probably", "Room", "Sheet", "Stealth", "Unclear", "Unicorns",
        "Unpacking", "Winner",
    ]

    # Names that must survive every rule above.
    PROTECTED = ["Nuvacore", "Megaspeed", "Coatue", "Arm", "Embo", "Nuix", "Starlink"]

    def _mentions(self, text, source_name="", seed=()):
        tmp = tempfile.TemporaryDirectory()
        try:
            path = Path(tmp.name) / "t.db"
            db = Database(path)
            try:
                if seed:
                    with db.session() as s:
                        for name in seed:
                            s.add(Entity(key=name.lower(), slug=name.lower(),
                                         name=name, kind="company", derived=1))
                        s.commit()
                settings = Settings(
                    entities={}, db_path=path,
                    out_dir=Path(tmp.name) / "out", site_url="https://sift.ccwu.cc",
                )
                return EntityExtractor(settings, db).extract(text, source_name)
            finally:
                db.engine.dispose()
        finally:
            tmp.cleanup()

    def _names(self, text, source_name="", seed=()):
        return [m.name for m in self._mentions(text, source_name, seed)]

    def test_audit_words_are_blocked(self):
        for word in self.AUDIT_WORDS:
            with self.subTest(word=word):
                self.assertTrue(is_generic_word(word))

    def test_now_and_founders_regression(self):
        # The two that had already accumulated a second mention in the archive.
        self.assertNotIn("Now", self._names("Now that Jensen Huang has been reinstated"))
        self.assertNotIn(
            "Founders",
            self._names("Satya Nadella Says Jensen Huang Is a Unique Talent, but Founders Are 'Not Gods'"),
        )

    def test_contraction_stem_is_not_a_name(self):
        names = self._names("Startups Are Picking Names That Work Even If The Model Doesn't")
        self.assertNotIn("Doesn", names)

    def test_publisher_possessive_tail_is_stripped(self):
        from src.pipeline.filter import clean_title

        cleaned = clean_title(
            "Broadcom Steals Spotlight From Nvidia as Morgan Stanley's Favorite - Barron's",
            "Barron's",
        )
        self.assertNotIn("Barron", cleaned)
        self.assertNotIn("Barron", self._names(cleaned, "Barron's"))

    def test_brand_possessive_keeps_the_whole_name(self):
        mentions = self._mentions("Denny's welcomes Jensen Huang back to the table")
        names = [m.name for m in mentions]
        self.assertIn("Denny's", names)
        self.assertNotIn("Denny", names, "a possessive brand must not be truncated")
        denny = next(m for m in mentions if m.name == "Denny's")
        self.assertEqual(denny.derived, 2, "a possessive brand is a pending sighting")

    def test_cross_sentence_join_is_impossible(self):
        text = "OpenAI merges Chat and Work. OpenAI says the rollout starts now."
        self.assertNotIn("Work OpenAI", self._names(text))

    def test_decoded_ampersand_leaves_no_fragment(self):
        it = item("https://www.cnbc.com/s-p", title="S&amp;P warns Nvidia credit rating")
        names = self._names(f"{it.title} {it.summary}")
        self.assertNotIn("S&amp", names)
        self.assertIn("Nvidia", names)

    def test_publisher_name_is_never_the_subject(self):
        names = self._names("Gaja Capital leads Series B round in Ripik.ai", "FlipItMoney")
        self.assertNotIn("FlipItMoney", names)
        self.assertIn("Gaja Capital", names)

    def test_stored_junk_does_not_reinforce_itself(self):
        # The row exists (derived=1) and the new text uses the word in lower
        # case: the known-entity path must now apply the same evidence test.
        names = self._names(
            "Now that Jensen Huang has been reinstated, Nvidia says now is the time",
            seed=("Now",),
        )
        self.assertNotIn("Now", names)

    def test_stored_real_name_still_matches(self):
        for name, text in (
            ("Nuvacore", "Nuvacore raises more than $200 million at a $2.2 billion valuation"),
            ("Coatue", "A $200 million Series A led by Coatue"),
            ("Megaspeed", "A Megaspeed executive denied the report"),
            ("Arm", "backing from Arm for an AI chip startup"),
        ):
            with self.subTest(name=name):
                self.assertIn(name, self._names(text, seed=(name,)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
