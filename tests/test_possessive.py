"""Possessive names: prefer the bare form, never truncate a brand.

Production evidence (Forbes event 409f6d2d0cfa4be3): the article writes
"Rival, a startup…" and later "Rival's challenge", but no entity was created
at all. The possessive candidate was keyed `rival's` (slug `rivals`), and the
bare mention was then rejected as a fragment of that row. In the opposite
order — possessive first — the bare name disappeared for the same reason.
Both orders must produce one entity named "Rival" with slug "rival".

"Denny’s" is the counter-example the rule must not break: the brand is
written only possessively, and the apostrophe is part of the name. Stripping
every trailing "'s" would truncate it to "Denny", which is precisely the row
the D segment deletes.

Run: .venv/Scripts/python.exe -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import Settings  # noqa: E402
from src.pipeline.entities import EntityExtractor  # noqa: E402
from src.storage.db import Database  # noqa: E402


def extracted(text: str) -> list[tuple[str, str, int]]:
    """(name, slug, derived) for each mention, against an empty database."""
    tmp = tempfile.TemporaryDirectory()
    try:
        path = Path(tmp.name) / "t.db"
        db = Database(path)
        settings = Settings(
            entities={}, db_path=path,
            out_dir=Path(tmp.name) / "out", site_url="https://sift.ccwu.cc",
        )
        mentions = EntityExtractor(settings, db).extract(text)
        db.engine.dispose()
        return [(m.name, m.slug, m.derived) for m in mentions]
    finally:
        tmp.cleanup()


def names(text: str) -> list[str]:
    return [name for name, _, _ in extracted(text)]


class TestBareFormWins(unittest.TestCase):
    """The six cases agreed for the Rival rule, in one table."""

    BARE = "Rival, a startup building autonomous weapons, raised $100 million."
    POSSESSIVE = "Rival's challenge is scaling the production line."

    def test_bare_mention_is_named_and_slugged_plainly(self):
        self.assertEqual(extracted(self.BARE), [("Rival", "rival", 2)])

    def test_bare_form_wins_over_possessive_in_the_same_text(self):
        self.assertEqual(names(f"{self.BARE} {self.POSSESSIVE}"), ["Rival"])

    def test_result_does_not_depend_on_sentence_order(self):
        # The failing order: the possessive came first and swallowed the name.
        self.assertEqual(names(f"{self.POSSESSIVE} {self.BARE}"), ["Rival"])
        self.assertEqual(
            extracted(f"{self.POSSESSIVE} {self.BARE}"),
            extracted(f"{self.BARE} {self.POSSESSIVE}"),
            "the same pair of sentences must yield the same entity either way",
        )

    def test_lowercase_possessive_creates_nothing(self):
        self.assertEqual(names("The company's rival's product shipped this quarter."), [])

    def test_single_bare_token(self):
        self.assertEqual(names("Rival"), ["Rival"])


class TestBrandPossessiveSurvives(unittest.TestCase):
    """Regression guard: the fix must not strip "'s" from real brand names."""

    def test_curly_apostrophe_brand(self):
        mentions = extracted("Denny\u2019s welcomes Jensen Huang back to the table.")
        self.assertEqual(mentions, [("Denny\u2019s", "dennys", 2)])

    def test_straight_apostrophe_brand(self):
        self.assertIn(("Denny's", "dennys", 2), extracted(self._denny_straight()))

    def test_brand_is_never_truncated_to_denny(self):
        for text in (
            "Denny\u2019s welcomes Jensen Huang back to the table.",
            self._denny_straight(),
        ):
            with self.subTest(text=text):
                self.assertNotIn("Denny", names(text))

    def test_possessive_without_a_bare_form_keeps_the_apostrophe(self):
        # Documented residual: a brand written only possessively keeps its
        # name. It stays a pending sighting (derived=2) and cannot publish on
        # a single event, so the apostrophe never reaches a public URL alone.
        self.assertEqual(extracted("Rival's product shipped."), [("Rival's", "rivals", 2)])

    @staticmethod
    def _denny_straight() -> str:
        return "Denny's restaurant chain expands across Texas."


class TestBareFormPredicate(unittest.TestCase):
    def test_predicate(self):
        cases = [
            ("Rival", "Rival, a startup, raised $100 million", True),
            ("Rival", "Rival's challenge is scaling", False),
            ("Rival", "Rival\u2019s challenge is scaling", False),
            ("Rival", "Rival. Rival's challenge", True),
            ("Rival", "the rival market", False),
        ]
        for token, text, expected in cases:
            with self.subTest(token=token, text=text):
                self.assertIs(EntityExtractor._bare_form_occurs(token, text), expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
