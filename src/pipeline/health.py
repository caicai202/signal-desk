"""What a run produced, as opposed to whether it finished.

A green Actions run only means the job exited zero: a run that fetched nothing,
published nothing, and answered every LLM call with silence is still green, and
the site is still stale. This module turns the numbers a run already has into a
short list of things a human should look at, so "the pipeline is fine" is a
claim with evidence behind it instead of an assumption from a check mark.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Signal:
    level: str          # "warn" (look at this) or "note" (worth knowing)
    message: str


def evaluate(
    *,
    fetch_total: int = 0,
    failed_sources: list[str] | None = None,
    new_events: int = 0,
    published: int = 0,
    held_back: int = 0,
    briefs: dict[str, str] | None = None,
    pages: int = 0,
) -> list[Signal]:
    """Judge one run. Pure: no I/O, no clock, no network."""
    failed_sources = failed_sources or []
    briefs = briefs or {}
    signals: list[Signal] = []

    if failed_sources:
        shown = ", ".join(failed_sources[:5])
        more = "" if len(failed_sources) <= 5 else f" (+{len(failed_sources) - 5} more)"
        # One or two dead feeds is weather. Most of them dead is a broken run
        # that still exited zero, and it has to say so.
        share = len(failed_sources) / fetch_total if fetch_total else 0
        level = "warn" if share >= 0.25 else "note"
        signals.append(Signal(level, f"{len(failed_sources)}/{fetch_total or '?'} sources failed: {shown}{more}"))

    if new_events == 0:
        signals.append(Signal(
            "warn",
            "no new events this run — the archive did not grow. Expected now and then; "
            "two days running means the source mix has gone stale, not that the news stopped.",
        ))
    elif published == 0:
        signals.append(Signal(
            "warn",
            f"{new_events} events fetched but none published — the rewrite stage returned "
            "nothing. Most likely the LLM endpoint was unreachable or rate-limited.",
        ))
    elif held_back and held_back / max(new_events, 1) >= 0.5:
        signals.append(Signal(
            "warn",
            f"{held_back} of {new_events} new events were held back by the judgment gate "
            "— the rewrite stage is producing filler rather than story-specific lines.",
        ))

    generated = [k for k, v in briefs.items() if v == "generated"]
    failed = [k for k, v in briefs.items() if v == "failed"]
    stray = {k.split(":")[0]: v for k, v in briefs.items() if k.endswith(":figures")}
    if failed:
        signals.append(Signal("warn", f"deep dives failed to generate: {', '.join(failed)}"))
    if stray:
        shown = "; ".join(f"{k}: {v}" for k, v in list(stray.items())[:3])
        signals.append(Signal(
            "warn",
            f"figures in a new deep dive that appear nowhere in its sources — {shown}. "
            "Could be arithmetic on two cited numbers, or invented. Read the page.",
        ))
    if briefs and not generated and not failed:
        stale = [k for k, v in briefs.items() if v == "current"]
        signals.append(Signal("note", f"all {len(stale)} deep dives current — nothing to rebuild"))

    if pages and pages < 50:
        signals.append(Signal("warn", f"only {pages} pages generated — the archive may not have loaded"))

    return signals


def format_line(signals: list[Signal]) -> str:
    """One greppable log line per signal, in the pipeline's own vocabulary."""
    if not signals:
        return "[health] ok — sources alive, events published, dossiers current"
    return "\n".join(f"[health] {s.level}: {s.message}" for s in signals)
