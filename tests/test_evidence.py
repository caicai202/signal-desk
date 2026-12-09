"""Evidence checks: can a number on a deep-dive page be traced to a dispatch?

The dossier prompt tells the model to use only figures from the events it was
given. Nothing enforced that, and a plausible-sounding invented number is the
single easiest way for a page like this to lose a reader's trust. The figure
scan does not block publication — arithmetic on two cited numbers lands in the
same bucket as an invention — but it puts both in the run report.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.pipeline.briefs import untraced_figures  # noqa: E402
from src.pipeline.health import evaluate, format_line  # noqa: E402


class TestFigureTrace(unittest.TestCase):
    def test_figure_present_in_source_is_traced(self):
        corpus = "- 2026-12-03 · Bloomberg: Nvidia raises guidance to $48 billion"
        body = "Nvidia guided to $48 billion for the quarter."
        self.assertEqual(untraced_figures(body, corpus), [])

    def test_figure_absent_from_source_is_reported(self):
        corpus = "- 2026-12-03 · Bloomberg: Nvidia raises guidance to $48 billion"
        body = "The round closed at $2.1 billion, a 30% premium."
        stray = untraced_figures(body, corpus)
        self.assertIn("$2.1 billion", stray)
        self.assertIn("30%", stray)

    def test_number_written_differently_still_traces(self):
        # "2.1bn" in the dispatch, "$2.1 billion" in the prose, same number.
        corpus = "- 2026-12-01 · Reuters: Baseten raises 2.1bn at a 15x multiple"
        body = "Baseten raised $2.1 billion at roughly a 15x multiple."
        self.assertEqual(untraced_figures(body, corpus), [])

    def test_dates_and_counts_are_not_flagged(self):
        corpus = "- 2026-12-03 · TechCrunch: Eight events"
        body = "On December 3, 2026, the archive carried 8 events."
        self.assertEqual(untraced_figures(body, corpus), [])


class TestRunHealth(unittest.TestCase):
    def test_clean_run_has_no_warnings(self):
        signals = evaluate(
            fetch_total=27, failed_sources=[], new_events=6, published=6,
            held_back=0, briefs={"nvidia": "current"}, pages=390,
        )
        self.assertFalse([s for s in signals if s.level == "warn"])

    def test_zero_events_is_a_warning(self):
        signals = evaluate(fetch_total=27, new_events=0, published=0, pages=390)
        self.assertTrue(any("no new events" in s.message for s in signals))

    def test_fetch_without_publish_points_at_the_llm(self):
        signals = evaluate(fetch_total=27, new_events=9, published=0, pages=390)
        self.assertTrue(any("none published" in s.message and s.level == "warn" for s in signals))

    def test_judgment_gate_eating_most_items_is_a_warning(self):
        signals = evaluate(fetch_total=27, new_events=10, published=4, held_back=6, pages=390)
        self.assertTrue(any("held back" in s.message for s in signals))

    def test_untraced_figures_surface_in_health(self):
        signals = evaluate(
            fetch_total=27, new_events=3, published=3, pages=390,
            briefs={"nvidia": "generated", "nvidia:figures": "$2.1 billion"},
        )
        self.assertTrue(any("nvidia: $2.1 billion" in s.message for s in signals))

    def test_format_line_is_greppable(self):
        self.assertTrue(format_line([]).startswith("[health] ok"))
        line = format_line(evaluate(fetch_total=27, new_events=0, pages=390))
        self.assertIn("[health] warn:", line)


if __name__ == "__main__":
    unittest.main()
