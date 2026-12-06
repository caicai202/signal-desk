"""Per-run item caps.

`max_items_per_run` in config is the daily cadence. A backfill needs the whole
result set, and on 2026-12-06 that mattered: the archive averaged three
dispatches per company because ingestion had never looked back more than two
days, which is why dossier pages kept failing the sitemap word floor.
"""
import os
import unittest
from unittest import mock

from src.sources.base import BaseSource, Item


class _Fixed(BaseSource):
    def _fetch(self):
        return [Item(source_id="t", source_name="T", title=f"n{i}", url=f"https://e.com/{i}")
                for i in range(10)]


class TestItemCap(unittest.TestCase):
    def settings(self):
        return mock.Mock(fetch_timeout=5)

    def test_config_cap_applies(self):
        src = _Fixed({"id": "t", "max_items_per_run": 3}, self.settings())
        self.assertEqual(len(src.fetch().items), 3)

    def test_env_override_widens_the_window(self):
        src = _Fixed({"id": "t", "max_items_per_run": 3}, self.settings())
        with mock.patch.dict(os.environ, {"MAX_ITEMS_PER_RUN": "10"}):
            self.assertEqual(len(src.fetch().items), 10)

    def test_blank_env_falls_back_to_config(self):
        """An exported-but-empty variable must not mean 'zero items'."""
        src = _Fixed({"id": "t", "max_items_per_run": 4}, self.settings())
        with mock.patch.dict(os.environ, {"MAX_ITEMS_PER_RUN": ""}):
            self.assertEqual(len(src.fetch().items), 4)


if __name__ == "__main__":
    unittest.main()