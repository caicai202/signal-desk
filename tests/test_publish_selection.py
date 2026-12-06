"""Aim the publish step.

Every run rewrites all drafts by default, which is right for the daily job but
wrong when four real publisher stories are waiting next to fourteen scraped
rows that the judgment gate may reject anyway. Rewriting is the expensive step
and publishing is the visible one, so both need to be targetable.
"""
import unittest

from src.pipeline.run import selected_drafts

ROWS = [{"id": "a"}, {"id": "b"}, {"id": "c"}]


class TestSelectedDrafts(unittest.TestCase):
    def test_no_filter_takes_every_draft(self):
        self.assertEqual(len(selected_drafts(ROWS)), 3)
        self.assertEqual(len(selected_drafts(ROWS, None)), 3)
        self.assertEqual(len(selected_drafts(ROWS, [])), 3)

    def test_filter_keeps_only_the_named_ids(self):
        self.assertEqual([r["id"] for r in selected_drafts(ROWS, ["c", "a"])], ["a", "c"])

    def test_unknown_id_selects_nothing(self):
        self.assertEqual(selected_drafts(ROWS, ["zzz"]), [])


if __name__ == "__main__":
    unittest.main()