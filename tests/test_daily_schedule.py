"""The scheduling contract of .github/workflows/daily.yml.

Two things in that file are load-bearing and untested by every other test in
this suite, because no other test reads the workflow at all:

* the GitHub scheduler is unreliable here — measured drift 5h44m..18h21m, always
  late, plus one slot that never fired at all on 12-09 — so freshness comes from
  two windows plus a freshness gate, not from GitHub being punctual;
* that gate is only correct if its threshold sits *between* the gap of the two
  windows and a whole day. Too small and the second window doubles every deploy;
  too large and a slow day starves the site.

Both are one-line edits away from breaking, and neither failure is loud: the
workflow still goes green, it just stops building or builds twice.
"""

import unittest
from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "daily.yml"


def workflow():
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    # PyYAML implements YAML 1.1, where a bare `on:` key parses as True.
    return {("on" if key is True else key): value for key, value in data.items()}


def crons(doc):
    """Cron strings from the schedule list, which YAML shapes as [{cron: ...}]."""
    return [entry["cron"] for entry in doc["on"]["schedule"]]


def slot_minutes(expr):
    """Minutes past midnight UTC for a 5-field cron expression."""
    fields = expr.split()
    assert len(fields) == 5, f"not a 5-field cron: {expr!r}"
    return int(fields[1]) * 60 + int(fields[0])


def min_gap_hours(doc):
    """Shortest spacing between two consecutive windows, wrapping past midnight.

    21:30 and 02:00 are 4.5h apart, not 19.5h: the pair straddles midnight, so
    a plain sorted difference measures the wrong side of the day.
    """
    slots = sorted(slot_minutes(expr) for expr in crons(doc))
    gaps = [b - a for a, b in zip(slots, slots[1:])]
    gaps.append(1440 - slots[-1] + slots[0])
    return min(gaps) / 60


def gate_step(doc):
    for step in doc["jobs"]["preflight"]["steps"]:
        if step.get("id") == "gate":
            return step
    raise AssertionError("preflight has no step with id 'gate'")


class TestScheduleWindows(unittest.TestCase):
    def test_has_two_distinct_valid_windows(self):
        exprs = crons(workflow())
        self.assertGreaterEqual(len(exprs), 2, "a single window has no fallback")
        self.assertEqual(len(set(exprs)), len(exprs), "duplicate windows: one is dead")
        for expr in exprs:
            slot_minutes(expr)  # raises unless the field count and hour parse

    def test_slots_are_not_adjacent_in_effect(self):
        """The windows must be two chances, not one: they cannot coincide."""
        slots = [slot_minutes(expr) for expr in crons(workflow())]
        self.assertEqual(len(set(slots)), len(slots),
                         "two windows at the same minute shadow each other")

    def test_gap_between_windows(self):
        gap_h = min_gap_hours(workflow())
        self.assertGreaterEqual(gap_h, 2,
                                "windows this close cannot cover 5h+ of drift")
        self.assertLessEqual(gap_h, 12,
                             "a fallback more than half a day out is not a fallback")


class TestFreshnessGate(unittest.TestCase):
    def threshold_hours(self):
        value = gate_step(workflow())["env"]["MIN_HOURS"]
        return int(str(value))

    def test_threshold_sits_between_the_gap_and_a_day(self):
        gap_h = min_gap_hours(workflow())
        threshold = self.threshold_hours()
        self.assertGreater(threshold, gap_h,
                           "the second window would double every on-time deploy")
        self.assertLess(threshold, 24,
                        "a full day of drift would starve the site")

    def test_gate_only_gates_scheduled_runs(self):
        step = gate_step(workflow())
        self.assertIn("schedule", str(step.get("if", "")),
                      "a dispatch must always run, gate skipped or not")

    def test_gate_reads_success_on_master_only(self):
        run = gate_step(workflow())["run"]
        self.assertIn("status=success", run,
                      "a failed deploy must not count as fresh")
        self.assertIn("branch=master", run,
                      "a feature-branch dispatch proves nothing about production")

    def test_gate_has_a_token(self):
        env = gate_step(workflow())["env"]
        self.assertIn("GH_TOKEN", env)
        doc = workflow()
        self.assertEqual(doc["permissions"].get("actions"), "read",
                         "the gate cannot list runs without actions: read")


class TestBuildJobWiring(unittest.TestCase):
    def test_build_waits_on_preflight(self):
        build = workflow()["jobs"]["build"]
        self.assertEqual(build.get("needs"), "preflight")
        self.assertIn("needs.preflight.outputs.should_run", str(build.get("if", "")))

    def test_preflight_output_defaults_to_true(self):
        """A skipped gate step yields an empty output, which must mean 'build'.

        Otherwise every manual dispatch — the one path a human uses to fix a
        broken day — would silently do nothing.
        """
        outputs = workflow()["jobs"]["preflight"]["outputs"]
        self.assertIn("|| 'true'", outputs["should_run"])

    def test_concurrency_queues_instead_of_cancelling(self):
        concurrency = workflow()["concurrency"]
        self.assertEqual(concurrency["group"], "daily-build")
        self.assertIs(concurrency["cancel-in-progress"], False,
                      "cancelling would kill a window mid-deploy")


if __name__ == "__main__":
    unittest.main()
