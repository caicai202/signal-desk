"""Quality gates on the deep dives themselves.

Three failure modes were observed on real output and are locked down here:

1. The opening sentence talks about the essay ("the most important thing to
   understand about X is that…") instead of about the company. It is unwrapped
   in code because asking the model not to do it does not work.
2. A draft can come back under the word floor, which makes it a summary with
   headings rather than an argument.
3. A company and its CEO can be written up from the same dispatches, producing
   two pages that differ only in the name — duplicate content with extra steps.
"""
from __future__ import annotations

import unittest

from types import SimpleNamespace

from src.pipeline.briefs import (
    DUPLICATE_OVERLAP, MIN_EVENTS, MIN_WORDS, REGEN_THRESHOLD, TITLE_LOCK_HINT,
    companion_for, count_headings, is_current, is_duplicate_angle, jaccard,
    looks_like_heading, needs_rebuild, normalize_dates, strip_meta_framing,
    word_count,
)


class TestMetaFraming(unittest.TestCase):
    def test_unwraps_the_model_favourite(self):
        body = ("The most important thing to understand about Musk's SpaceX is that "
                "its valuation is now hostage to retail loyalty.\n\nCapital\n\nMore text.")
        fixed = strip_meta_framing(body)
        self.assertTrue(fixed.startswith("Its valuation is now hostage"), fixed)
        self.assertNotIn("most important thing", fixed.lower())

    def test_handles_single_and_key_variants(self):
        for opener in (
            "The single most important thing to understand about Anthropic right now is that ",
            "The key thing to understand is that ",
            "What matters most about OpenAI is that ",
        ):
            fixed = strip_meta_framing(opener + "the round is a bet on enterprise spend.")
            self.assertNotIn("understand", fixed.lower(), fixed)
            self.assertTrue(fixed.startswith("The round"), fixed)

    def test_leaves_a_real_opening_alone(self):
        body = "Nvidia's problem this week is not that anyone stopped buying chips."
        self.assertEqual(strip_meta_framing(body), body)

    def test_does_not_touch_later_paragraphs(self):
        body = ("A plain opening.\n\nSecond\n\n"
                "The most important thing to understand is that this is body copy.")
        self.assertEqual(strip_meta_framing(body), body)

    def test_preserves_paragraph_structure(self):
        body = "The most important thing to understand is that margins fell.\n\nCapital\n\nDetail."
        self.assertEqual(strip_meta_framing(body).count("\n\n"), 2)

    def test_empty_is_safe(self):
        self.assertEqual(strip_meta_framing(""), "")


class TestWordCount(unittest.TestCase):
    def test_counts_words_not_markup(self):
        self.assertEqual(word_count("one two three"), 3)
        # Hyphenated compounds are one word, which is the conservative reading:
        # the floor should under-count rather than let a short draft pass.
        self.assertEqual(word_count("state-of-the-art chip, three's"), 3)
        self.assertEqual(word_count(""), 0)


class TestDuplicateAngle(unittest.TestCase):
    def test_identical_sets_are_duplicates(self):
        ids = {f"e{i}" for i in range(5)}
        self.assertEqual(is_duplicate_angle(ids, [("nvidia", set(ids), "t")]), "nvidia")

    def test_disjoint_sets_are_not(self):
        self.assertIsNone(is_duplicate_angle({"a", "b"}, [("nvidia", {"c", "d"}, "t")]))

    def test_partial_share_below_threshold_is_allowed(self):
        # 2 shared of 8 union = 0.25, comfortably a different story.
        self.assertIsNone(
            is_duplicate_angle({"a", "b", "c"}, [("nvidia", {"a", "b", "d", "e", "f"}, "t")]))

    def test_threshold_is_the_documented_number(self):
        self.assertEqual(DUPLICATE_OVERLAP, 0.7)

    def test_rich_dossier_wins_because_it_is_checked_first(self):
        company = {f"e{i}" for i in range(6)}
        person = {f"e{i}" for i in range(5)}       # near-subset, Jaccard 5/6
        accepted: list[tuple[str, set, str]] = []
        self.assertIsNone(is_duplicate_angle(company, accepted))
        accepted.append(("nvidia", company, "Nvidia's risk moved to governance"))
        self.assertEqual(is_duplicate_angle(person, accepted), "nvidia")

    def test_jaccard_is_symmetric(self):
        a, b = {"x", "y"}, {"y", "z", "w"}
        self.assertEqual(jaccard(a, b), jaccard(b, a))
        self.assertEqual(jaccard(set(), b), 0.0)


class TestCompanionHint(unittest.TestCase):
    """Same story, not same evidence: demand a different angle, keep the page."""

    def test_partial_overlap_returns_the_companion(self):
        accepted = [("nvidia", {"a", "b", "c", "d"}, "Nvidia's risk moved to governance")]
        # Jaccard 2/6 = 0.33 — above PARTIAL, below DUPLICATE.
        self.assertEqual(
            companion_for({"c", "d", "e", "f"}, accepted),
            ("nvidia", "Nvidia's risk moved to governance"),
        )

    def test_no_overlap_returns_nothing(self):
        accepted = [("nvidia", {"a", "b"}, "x")]
        self.assertIsNone(companion_for({"y", "z"}, accepted))

    def test_full_overlap_is_a_duplicate_not_a_companion(self):
        accepted = [("nvidia", {"a", "b"}, "x")]
        self.assertIsNone(companion_for({"a", "b"}, accepted))

    def test_closest_companion_wins(self):
        # Candidate shares 4 of 10 with "far" (0.4) and 5 of 10 with "near" (0.5).
        accepted = [("a", {"1", "2", "3", "4"}, "far"), ("b", {"1", "2", "3", "4", "5"}, "near")]
        picked = companion_for({"1", "2", "3", "4", "5", "6", "7", "8", "9", "10"}, accepted)
        self.assertEqual(picked[0], "b")


class TestPublishedDossierIsFrozen(unittest.TestCase):
    """A dossier's headline is its identity; three new dispatches are not a
    reason to renegotiate it every morning."""

    def _brief(self, event_count):
        body = ("Where the money went\n\n" + " ".join(["chip"] * (MIN_WORDS + 50))
                + "\n\nWhat to watch\n\n" + " ".join(["chip"] * 5)
                + "\n\nThe credibility question\n\n" + " ".join(["chip"] * 5))
        return SimpleNamespace(body=body, event_count=event_count, title="Old headline")

    def test_a_few_new_dispatches_do_not_rewrite_the_page(self):
        self.assertTrue(is_current(self._brief(103), 106))

    def test_the_bar_is_high_enough_to_be_monthly(self):
        self.assertTrue(REGEN_THRESHOLD >= 12, REGEN_THRESHOLD)

    def test_enough_new_evidence_reopens_it(self):
        self.assertFalse(is_current(self._brief(103), 103 + REGEN_THRESHOLD))

    def test_a_broken_body_is_rebuilt_regardless_of_growth(self):
        broken = SimpleNamespace(body="one line", event_count=103, title="Old")
        self.assertFalse(is_current(broken, 104))

    def test_a_missing_dossier_is_never_current(self):
        self.assertFalse(is_current(None, 10))

    def test_title_lock_quotes_the_published_headline(self):
        text = TITLE_LOCK_HINT.format(previous_title="Nvidia's moat is now Washington's whim")
        self.assertIn("Nvidia's moat is now Washington's whim", text)
        self.assertIn("word for word", text)


class TestNeedsRebuild(unittest.TestCase):
    """Pre-gate dossiers must not survive just because few events arrived."""

    def _brief(self, body):
        return SimpleNamespace(body=body)

    def test_long_clean_body_is_kept(self):
        body = ("Where the money went\n\n" + " ".join(["chip"] * (MIN_WORDS + 50))
                + "\n\nWhat to watch\n\n" + " ".join(["chip"] * 5)
                + "\n\nThe credibility question\n\n" + " ".join(["chip"] * 5))
        self.assertFalse(needs_rebuild(self._brief(body)))

    def test_flat_body_is_rebuilt_even_when_long(self):
        body = " ".join(["chip"] * (MIN_WORDS + 50))
        self.assertTrue(needs_rebuild(self._brief(body)))

    def test_short_body_is_rebuilt(self):
        body = " ".join(["chip"] * (MIN_WORDS - 10))
        self.assertTrue(needs_rebuild(self._brief(body)))

    def test_meta_opener_is_rebuilt_even_when_long(self):
        body = ("The most important thing to understand about Nvidia is that demand "
                "is not the issue. " + " ".join(["chip"] * (MIN_WORDS + 50))
                + "\n\nWhat to watch\n\n" + " ".join(["chip"] * 5)
                + "\n\nThe credibility question\n\n" + " ".join(["chip"] * 5))
        self.assertTrue(needs_rebuild(self._brief(body)))

    def test_empty_body_is_rebuilt(self):
        self.assertTrue(needs_rebuild(self._brief("")))


class TestHeadings(unittest.TestCase):
    """Structure the template can render: a head is a short line, no full stop."""

    def test_short_line_without_period_is_a_heading(self):
        self.assertTrue(looks_like_heading("Where the money went"))

    def test_sentence_is_not_a_heading(self):
        self.assertFalse(looks_like_heading("Nvidia lost China and kept spending anyway."))

    def test_markdown_heading_and_bullet(self):
        self.assertTrue(looks_like_heading("## What to watch"))
        self.assertFalse(looks_like_heading("- Nvidia's China revenue"))

    def test_count_headings_ignores_prose(self):
        body = (
            "Nvidia lost its second market in a single quarter. It kept spending.\n\n"
            "Where the money went\n\n"
            "The segment that carried 2025 is now a rounding error.\n\n"
            "What to watch\n\n"
            "A filing in January would settle it.\n\n"
            "## The credibility question\n\n"
            "Senators asked it twice."
        )
        self.assertEqual(count_headings(body), 3)

    def test_flat_body_has_no_headings(self):
        body = "\n\n".join(["This is a full sentence of prose."] * 6)
        self.assertEqual(count_headings(body), 0)


class TestNormalizeDates(unittest.TestCase):
    """One date form in the prose, enforced in code rather than by the model."""

    def test_iso_becomes_prose(self):
        self.assertEqual(
            normalize_dates("On 2026-12-03 it shipped Ergo."),
            "On December 3, 2026 it shipped Ergo.",
        )

    def test_prose_dates_are_left_alone(self):
        text = "On December 3, 2026 it shipped Ergo."
        self.assertEqual(normalize_dates(text), text)

    def test_impossible_month_is_untouched(self):
        self.assertEqual(normalize_dates("ref 2026-19-03"), "ref 2026-19-03")

    def test_no_double_space_or_stray_zero(self):
        self.assertEqual(normalize_dates("2026-01-09"), "January 9, 2026")


if __name__ == "__main__":
    unittest.main()
