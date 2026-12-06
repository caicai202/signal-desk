"""Targeted GDELT queries.

The DOC API returns the newest `maxrecords` rows and takes no offset, so a
wider window re-reads what the daily run already has. Asking one question per
subject is the only way to look back over months, which means the operator's
query list has to survive parsing exactly.
"""
import unittest

from src.sources.api import gdelt_queries

DEFAULT = "AI sourcelang:english"


class GDeltQueriesTest(unittest.TestCase):
    def test_missing_or_blank_falls_back(self):
        self.assertEqual(gdelt_queries(None, DEFAULT), [DEFAULT])
        self.assertEqual(gdelt_queries("", DEFAULT), [DEFAULT])
        self.assertEqual(gdelt_queries("   ", DEFAULT), [DEFAULT])

    def test_pipe_separator_splits_and_trims(self):
        self.assertEqual(
            gdelt_queries("Baseten || Snowflake ||  Starlink ", DEFAULT),
            ["Baseten", "Snowflake", "Starlink"],
        )

    def test_empty_segments_are_dropped(self):
        self.assertEqual(gdelt_queries("Baseten || || Snowflake", DEFAULT), ["Baseten", "Snowflake"])

    def test_a_lone_query_is_not_split_on_spaces(self):
        # GDELT queries contain spaces and operators; only `||` may split them.
        self.assertEqual(
            gdelt_queries('"Baseten" sourcelang:english', DEFAULT),
            ['"Baseten" sourcelang:english'],
        )


if __name__ == "__main__":
    unittest.main()