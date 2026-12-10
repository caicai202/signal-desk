"""Per-source accounting has to be true, or it is worse than no accounting.

These tests pin the definitions the run report promises:

  fetched = filtered + quality_rejected + duplicate_in_batch
            + duplicate_in_archive + inserted

and the properties an operator relies on: a failed source still reports what it
fetched, one broken source never blanks the others, attribution never changes
which items survive the gates, and the report carries both the entry point and
the actual publisher.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.pipeline import filter as filter_mod  # noqa: E402
from src.pipeline.fetch import FetchReport, dedupe_report  # noqa: E402
from src.pipeline.source_metrics import (  # noqa: E402
    SCHEMA, RunMetrics, publisher_domain,
)
from src.pipeline.taxonomy import UNKNOWN, classify  # noqa: E402
from src.sources.base import FetchResult, Item  # noqa: E402

GOOD_URL = "https://www.cnbc.com/2026/12/09/nvidia-chip-deal.html"
OTHER_URL = "https://www.cnbc.com/2026/12/09/nvidia-chip-deal-2.html"
FARM_URL = "https://247wallst.com/tech/2026/12/09/nvidia-stock.html"


def item(url, source_id="cnbc_tech", source_name="CNBC Technology",
         title="Nvidia signs chip supply deal worth $2 billion",
         summary="The company said revenue will rise on data center demand."):
    return Item(source_id=source_id, source_name=source_name, title=title,
                url=url, summary=summary)


def result(source_id, items, name=None, error=""):
    return FetchResult(source_id, name or source_id, items, error)


class TestFlowAccounting(unittest.TestCase):
    def metrics(self, sources=None):
        sources = sources if sources is not None else [
            {"id": "cnbc_tech", "name": "CNBC Technology", "tier": 1, "category": "business"},
            {"id": "gn_chips", "name": "Semiconductors", "tier": 1, "category": "tech"},
        ]
        return RunMetrics(sources, run_id="test-run", trigger="unit")

    def test_every_fetched_item_lands_in_exactly_one_bucket(self):
        m = self.metrics()
        kept = item(GOOD_URL)
        farm = item(FARM_URL, source_id="gn_chips", source_name="Semiconductors")
        noise = item("https://www.cnbc.com/x", title="Show HN: my weekend project")
        dup = Item(source_id=kept.source_id, source_name=kept.source_name,
                   title=kept.title, url=kept.url, summary="")
        report = FetchReport([result("cnbc_tech", [kept, noise, dup]),
                              result("gn_chips", [farm])])
        m.record_fetch(report)

        survivors, rejected = filter_mod.attribute(report.all_items)
        m.record_gate(rejected)
        kept_after_dedupe, dropped = dedupe_report(survivors)
        m.record_dedupe(dropped)
        m.record_insert(kept_after_dedupe[:1], [])
        m.finish()

        t = m.totals()
        self.assertEqual(t["fetched"], 4)
        self.assertEqual(
            t["fetched"],
            t["filtered"] + t["quality_rejected"] + t["duplicate_in_batch"]
            + t["duplicate_in_archive"] + t["inserted"],
        )
        self.assertEqual(t["filtered"], 1)          # the Show HN title
        self.assertEqual(t["quality_rejected"], 1)  # 247wallst is blocklisted
        self.assertEqual(t["duplicate_in_batch"], 1)  # same URL twice
        self.assertEqual(t["inserted"], 1)
        self.assertEqual(m.warnings, [])
        for flow in m.flows.values():
            self.assertTrue(flow.balanced)

    def test_title_duplicates_are_counted_as_duplicates_not_rejections(self):
        m = self.metrics()
        a = item(GOOD_URL)
        # Same headline, different outlet/URL: the in-batch title rule catches it.
        b = item("https://www.reuters.com/tech/nvidia-deal",
                 source_id="gn_chips", source_name="Semiconductors")
        report = FetchReport([result("cnbc_tech", [a]),
                              result("gn_chips", [b])])
        m.record_fetch(report)
        survivors, rejected = filter_mod.attribute(report.all_items)
        m.record_gate(rejected)
        kept, dropped = dedupe_report(survivors)
        m.record_dedupe(dropped)
        m.record_insert(kept, [])
        m.finish()

        self.assertEqual(len(kept), 1)
        self.assertEqual(m.totals()["duplicate_in_batch"], 1)
        self.assertEqual(m.flows["gn_chips"].duplicate_in_batch, 1)

    def test_archive_duplicate_is_its_own_bucket(self):
        m = self.metrics()
        old = item(GOOD_URL)
        m.record_fetch(FetchReport([result("cnbc_tech", [old])]))
        m.record_gate([])
        m.record_dedupe([])
        m.record_insert([], [old])  # already in the archive from a previous run
        m.finish()
        self.assertEqual(m.flows["cnbc_tech"].duplicate_in_archive, 1)
        self.assertEqual(m.flows["cnbc_tech"].inserted, 0)
        self.assertTrue(m.flows["cnbc_tech"].balanced)

    def test_failed_source_keeps_its_row_and_its_error(self):
        m = self.metrics()
        m.record_fetch(FetchReport([
            result("cnbc_tech", [item(GOOD_URL)]),
            result("gn_chips", [], name="Semiconductors",
                   error="HTTPStatusError: Client error '429 Too Many Requests'"),
        ]))
        m.record_gate([])
        m.record_dedupe([])
        m.record_insert([item(GOOD_URL)], [])
        m.finish()

        flow = m.flows["gn_chips"]
        self.assertEqual(flow.fetch_status, "error")
        self.assertEqual(flow.error_type, "HTTPStatusError_429")
        self.assertEqual(flow.fetched, 0)
        self.assertEqual(m.flows["cnbc_tech"].inserted, 1)
        self.assertEqual(m.totals()["sources_failed"], 1)

    def test_a_source_absent_from_an_errors_does_not_lose_earlier_counts(self):
        m = self.metrics()
        first = item(GOOD_URL)
        m.record_fetch(FetchReport([result("cnbc_tech", [first])]))
        # A second call with nothing for cnbc_tech (e.g. a partial retry) must
        # not reset what was already accounted for.
        m.record_fetch(FetchReport([result("gn_chips", [])]))
        self.assertEqual(m.flows["cnbc_tech"].fetched, 1)

    def test_published_and_held_back_are_separate_from_the_funnel(self):
        m = self.metrics()
        it = item(GOOD_URL)
        m.record_fetch(FetchReport([result("cnbc_tech", [it])]))
        m.record_insert([it], [])
        m.record_publish("cnbc_tech", "CNBC Technology", published=False)
        m.record_publish("cnbc_tech", "CNBC Technology", published=True, from_inserted=True)
        m.finish()
        flow = m.flows["cnbc_tech"]
        self.assertEqual(flow.published, 1)
        self.assertEqual(flow.held_back, 1)
        self.assertEqual(flow.published_from_inserted, 1)
        # Two publish decisions on one insert: publishing is its own axis.
        self.assertTrue(flow.balanced)
        self.assertEqual(m.totals()["published"], 1)

    def test_publishing_an_older_draft_is_attributed_to_its_source(self):
        m = self.metrics()
        m.record_publish("gn_earnings", "Big tech earnings", published=True)
        m.finish()
        flow = m.flows["gn_earnings"]
        self.assertEqual(flow.published, 1)
        self.assertEqual(flow.fetch_status, "skipped")
        self.assertEqual(flow.published_from_inserted, 0)


class TestAttributionDoesNotChangeTheGate(unittest.TestCase):
    def test_kept_set_matches_filter_items(self):
        items = [
            item(GOOD_URL),
            item(FARM_URL, source_id="gn_chips"),
            item("https://www.cnbc.com/y", title="Show HN: weekend project"),
            item("https://www.cnbc.com/z", title="Best AI stocks to buy now"),
            item("https://news.google.com/rss/articles/abc", source_id="gn_chips",
                 source_name="Unknown Outlet", title="Nvidia chip news"),
        ]
        kept, rejected = filter_mod.attribute(items)
        legacy_kept, legacy_dropped = filter_mod.filter_items(items)
        self.assertEqual([i.id for i in kept], [i.id for i in legacy_kept])
        self.assertEqual(len(rejected), legacy_dropped)
        stages = {stage for _item, stage, _reason in rejected}
        self.assertIn("quality_rejected", stages)
        self.assertIn("filtered", stages)

    def test_reject_reasons_are_named(self):
        cases = {
            "Show HN: weekend project": "noise",
            "Best AI stocks to buy now": "off_topic",
            "The Download: chips and more": "digest_wrapper",
        }
        for title, reason in cases.items():
            with self.subTest(title=title):
                why = filter_mod.reject_reason(item("https://www.cnbc.com/q", title=title))
                self.assertIsNotNone(why)
                self.assertEqual(why[1], reason)

    def test_editorial_gates_still_hold(self):
        """The report must not become a back door around the publisher gate."""
        farm = item(FARM_URL, source_id="gn_chips", source_name="Semiconductors")
        self.assertIsNotNone(filter_mod.reject_reason(farm))
        self.assertEqual(filter_mod.reject_reason(farm)[1], "blocklisted_domain")


class TestReportShape(unittest.TestCase):
    def build(self):
        m = RunMetrics(
            [{"id": "cnbc_tech", "name": "CNBC Technology", "tier": 1, "category": "business"}],
            run_id="test-run", trigger="unit",
        )
        it = item(GOOD_URL)
        m.record_fetch(FetchReport([result("cnbc_tech", [it])]))
        kept, rejected = filter_mod.attribute([it])
        m.record_gate(rejected)
        m.record_insert(kept, [])
        m.record_publish("cnbc_tech", "CNBC Technology", published=True, from_inserted=True)
        m.finish()
        return m

    def test_schema_and_required_fields(self):
        data = self.build().to_dict()
        self.assertEqual(data["schema"], SCHEMA)
        for key in ("run_id", "started_at", "finished_at", "duration_seconds",
                    "totals", "categories", "sources", "warnings"):
            self.assertIn(key, data)
        source = data["sources"][0]
        for key in ("source_id", "publishers", "fetched", "filtered",
                    "quality_rejected", "duplicate_in_batch", "duplicate_in_archive",
                    "inserted", "published", "held_back", "error_type", "balanced"):
            self.assertIn(key, source)

    def test_entry_point_and_publisher_are_both_recorded(self):
        data = self.build().to_dict()
        source = data["sources"][0]
        self.assertEqual(source["source_id"], "cnbc_tech")   # which feed
        self.assertEqual(source["publishers"], {"cnbc.com": 1})  # which outlet

    def test_unresolved_google_news_publisher_is_named_not_guessed(self):
        m = RunMetrics([{"id": "gn_chips", "name": "Semiconductors", "tier": 1}],
                       run_id="r", trigger="unit")
        unresolved = Item(
            source_id="gn_chips", source_name="Semiconductors",
            title="Nvidia chip news", url="https://news.google.com/rss/articles/xyz",
        )
        m.record_fetch(FetchReport([result("gn_chips", [unresolved],
                                           name="Semiconductors")]))
        m.finish()
        self.assertEqual(publisher_domain(unresolved), "news.google.com")
        self.assertEqual(dict(m.to_dict()["unresolved_publishers"]),
                         {"Semiconductors": 1})

    def test_report_contains_no_environment_values(self):
        with mock.patch.dict("os.environ", {"CLOUD_ACCESS_KEY": "super-secret-key",
                                            "LLM_API_KEY": "sk-should-not-leak"}):
            blob = json.dumps(self.build().to_dict())
        self.assertNotIn("super-secret-key", blob)
        self.assertNotIn("sk-should-not-leak", blob)

    def test_write_creates_a_json_file(self):
        m = self.build()
        with tempfile.TemporaryDirectory() as tmp:
            path = m.write(Path(tmp) / "run_reports")
            self.assertTrue(path.is_file())
            self.assertEqual(path.name, "test-run.json")
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["run_id"], "test-run")

    def test_category_totals_use_content_not_source_tag(self):
        data = self.build().to_dict()
        self.assertIn("chips", data["categories"])
        # The source config says "business"; the story is about chips.
        self.assertEqual(data["sources"][0]["category"], "business")
        self.assertEqual(data["sources"][0]["categories"], {"chips": 1})

    def test_table_has_a_row_per_source_and_a_total(self):
        table = self.build().table()
        self.assertIn("cnbc_tech", table)
        self.assertIn("TOTAL", table)


class TestTaxonomy(unittest.TestCase):
    def test_chip_export_story_is_chips(self):
        primary, matches = classify("US curbs Nvidia chip exports to China")
        self.assertEqual(primary, "chips")
        self.assertIn("regulation", matches)

    def test_data_center_story(self):
        self.assertEqual(classify("Amazon leases 1GW of data center capacity")[0],
                         "data_center")

    def test_inference_story(self):
        self.assertEqual(classify("Baseten raises $3B to expand model serving")[0],
                         "ai_infra")

    def test_unmatched_is_unknown_not_guessed(self):
        primary, matches = classify("Startups are picking names that can work")
        self.assertEqual(primary, UNKNOWN)
        self.assertEqual(matches, [])

    def test_unknown_share_is_reported(self):
        m = RunMetrics([{"id": "x", "name": "X", "tier": 1}], run_id="r", trigger="unit")
        vague = item("https://www.cnbc.com/v", title="Startups are picking names",
                     summary="A trend piece.")
        m.record_fetch(FetchReport([result("x", [vague])]))
        m.record_insert([vague], [])
        m.finish()
        self.assertEqual(m.to_dict()["unknown_category_share"], 1.0)


class TestFailurePaths(unittest.TestCase):
    def test_insert_failure_is_not_reported_as_success(self):
        """A database error must raise, never leave 'inserted' looking healthy."""
        from src.config import Settings
        from src.pipeline.run import run_pipeline

        class BrokenDb:
            def save_items_detailed(self, items):
                raise RuntimeError("database is locked")

        settings = Settings.load()
        metrics = RunMetrics([{"id": "cnbc_tech", "name": "CNBC", "tier": 1}],
                             run_id="r", trigger="unit")
        with self.assertRaises(RuntimeError):
            run_pipeline(settings, BrokenDb(), items=[item(GOOD_URL)], publish=False,
                         metrics=metrics)
        self.assertEqual(metrics.totals()["inserted"], 0)
        self.assertIsNone(metrics.finished_at)

    def test_empty_feed_counts_as_zero_not_as_an_error(self):
        m = RunMetrics([{"id": "gn_chips", "name": "Semiconductors", "tier": 1}],
                       run_id="r", trigger="unit")
        m.record_fetch(FetchReport([result("gn_chips", [], name="Semiconductors")]))
        m.record_gate([])
        m.record_dedupe([])
        m.record_insert([], [])
        m.finish()
        flow = m.flows["gn_chips"]
        self.assertEqual(flow.fetch_status, "ok")
        self.assertEqual(flow.fetched, 0)
        self.assertTrue(flow.balanced)


if __name__ == "__main__":
    unittest.main()
