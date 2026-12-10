"""Per-source run accounting.

The pipeline already knows every decision it makes — which item was fetched,
filtered, rejected, deduplicated, stored, published — but it threw that away and
printed one aggregate line:

    [pipeline] 18/19 sources ok · 587 items fetched · 475 filtered · 7 new ...

That line cannot answer the only question worth asking of a source: *what did it
contribute?* This module keeps the per-item decisions, attributes each one to the
feed it arrived on and the publisher it actually came from, and emits a machine
readable report per run.

Definitions are deliberately strict, and every fetched item lands in exactly one
terminal bucket:

    fetched = filtered + quality_rejected + duplicate_in_batch
              + duplicate_in_archive + inserted

  fetched              every item the feed returned for this source
  filtered             dropped because the story is not a business event
                       (noise / off-topic / digest wrapper / non-Latin /
                        no named company and weak business signal)
  quality_rejected     dropped because the PUBLISHER is not acceptable
                       (blocklist / allowlist / unresolved Google News name)
  duplicate_in_batch   same URL or same normalised title already seen in this run
  duplicate_in_archive URL already stored from an earlier run
  inserted             new event row created this run (status=draft)

`published` / `held_back` are NOT part of that sum: publishing acts on the whole
draft queue, so an event written last week can be published today. They are
reported per source separately, and `published_from_inserted` records how much of
today's publishing actually came from today's inserts.

Topics are reported from two angles, because they answer different questions:

  primary_categories    one bucket per inserted event (the first rule hit).
                        "What is this story mainly about?" — sums to `inserted`.
  mentioned_categories  every rule hit for every inserted event, each category at
                        most once per event. "Which events also touch another
                        topic?" — sums to `mentions` (> inserted whenever stories
                        are multi-topic), so it must never be read as a share of
                        inserted. `mention_coverage` is the share of inserted
                        events with at least one real match, `multi_label_share`
                        the share hitting two or more.
"""
from __future__ import annotations

import json
import os
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from ..sources.base import Item
from .taxonomy import LABELS, UNKNOWN, classify

SCHEMA = "signal-desk/run-report/v2"

FETCHED = "fetched"
FILTERED = "filtered"
QUALITY_REJECTED = "quality_rejected"
DUPLICATE_IN_BATCH = "duplicate_in_batch"
DUPLICATE_IN_ARCHIVE = "duplicate_in_archive"
INSERTED = "inserted"

TERMINAL_BUCKETS = (
    FILTERED, QUALITY_REJECTED, DUPLICATE_IN_BATCH, DUPLICATE_IN_ARCHIVE, INSERTED,
)


def publisher_domain(item: Item) -> str:
    """The outlet that actually wrote the story.

    For a resolved Google News redirect this is the publisher (e.g. `reuters.com`);
    for an unresolved one it stays `news.google.com` and the publisher *name* is
    the only signal — which is exactly the distinction the audit needed and the
    run log could not express.
    """
    try:
        domain = urlparse(item.url).netloc.lower()
    except Exception:
        return ""
    return domain[4:] if domain.startswith("www.") else domain


@dataclass
class SourceFlow:
    source_id: str
    source_name: str = ""
    tier: int = 0
    category: str = ""
    fetch_status: str = "skipped"     # ok | error | skipped
    error_type: str = ""
    fetched: int = 0
    filtered: int = 0
    quality_rejected: int = 0
    duplicate_in_batch: int = 0
    duplicate_in_archive: int = 0
    inserted: int = 0
    published: int = 0
    held_back: int = 0
    published_from_inserted: int = 0
    reject_reasons: Counter = field(default_factory=Counter)
    publishers: Counter = field(default_factory=Counter)
    inserted_publishers: Counter = field(default_factory=Counter)
    primary_categories: Counter = field(default_factory=Counter)
    mentioned_categories: Counter = field(default_factory=Counter)
    matched_items: int = 0        # inserted items with at least one real match
    multi_label_items: int = 0    # inserted items matching two or more categories


    @property
    def balanced(self) -> bool:
        return self.fetched == sum(getattr(self, b) for b in TERMINAL_BUCKETS)

    def to_dict(self) -> dict:
        return OrderedDict(
            source_id=self.source_id,
            source_name=self.source_name,
            tier=self.tier,
            category=self.category,
            fetch_status=self.fetch_status,
            error_type=self.error_type,
            fetched=self.fetched,
            filtered=self.filtered,
            quality_rejected=self.quality_rejected,
            duplicate_in_batch=self.duplicate_in_batch,
            duplicate_in_archive=self.duplicate_in_archive,
            inserted=self.inserted,
            published=self.published,
            held_back=self.held_back,
            published_from_inserted=self.published_from_inserted,
            balanced=self.balanced,
            reject_reasons=dict(self.reject_reasons),
            publishers=dict(self.publishers.most_common()),
            inserted_publishers=dict(self.inserted_publishers.most_common()),
            primary_categories=dict(self.primary_categories.most_common()),
            mentioned_categories=dict(self.mentioned_categories.most_common()),
            matched_items=self.matched_items,
            multi_label_items=self.multi_label_items,
        )


class RunMetrics:
    """Accumulates one run's per-source flow. No I/O, no globals."""

    def __init__(self, source_configs=None, run_id: str | None = None,
                 trigger: str | None = None, started_at: datetime | None = None):
        self.started_at = started_at or datetime.now(timezone.utc)
        self.finished_at: datetime | None = None
        self.run_id = run_id or _default_run_id(self.started_at)
        self.trigger = trigger or _default_trigger()
        self.flows: "OrderedDict[str, SourceFlow]" = OrderedDict()
        for cfg in source_configs or []:
            sid = cfg.get("id")
            if not sid:
                continue
            self.flows[sid] = SourceFlow(
                source_id=sid,
                source_name=cfg.get("name", ""),
                tier=int(cfg.get("tier", 1) or 1),
                category=cfg.get("category", ""),
            )
        self.unresolved_publishers: Counter = Counter()
        self.warnings: list[str] = []

    # -- retrieval -----------------------------------------------------------
    def _flow(self, source_id: str, source_name: str = "") -> SourceFlow:
        flow = self.flows.get(source_id)
        if flow is None:
            flow = SourceFlow(source_id=source_id, source_name=source_name)
            self.flows[source_id] = flow
        elif source_name and not flow.source_name:
            flow.source_name = source_name
        return flow

    def _attribute(self, item: Item, bucket: str) -> SourceFlow:
        flow = self._flow(item.source_id, item.source_name)
        setattr(flow, bucket, getattr(flow, bucket) + 1)
        return flow

    # -- stages --------------------------------------------------------------
    def record_fetch(self, fetch_report) -> None:
        """Record what every source returned, including the ones that failed."""
        for result in fetch_report.results:
            flow = self._flow(result.source_id, result.source_name)
            flow.fetched = len(result.items)
            flow.fetch_status = "ok" if result.ok else "error"
            flow.error_type = _error_type(result.error)
            for item in result.items:
                domain = publisher_domain(item)
                if domain:
                    flow.publishers[domain] += 1
                if domain in ("news.google.com", "google.com"):
                    self.unresolved_publishers[(item.source_name or "?")] += 1

    def record_gate(self, rejected) -> None:
        """Attribute `filter.attribute()` rejections to their source."""
        for item, stage, reason in rejected:
            flow = self._attribute(item, FILTERED if stage == "filtered" else QUALITY_REJECTED)
            flow.reject_reasons[f"{stage}:{reason}"] += 1

    def record_dedupe(self, dropped) -> None:
        for item, _reason, _winner in dropped:
            self._attribute(item, DUPLICATE_IN_BATCH)

    def record_insert(self, inserted: list[Item], existing: list[Item]) -> None:
        for item in existing:
            self._attribute(item, DUPLICATE_IN_ARCHIVE)
        for item in inserted:
            flow = self._attribute(item, INSERTED)
            domain = publisher_domain(item)
            if domain:
                flow.inserted_publishers[domain] += 1
            primary, matches = classify(item.title, item.summary)
            flow.primary_categories[primary] += 1
            # `matches` is already de-duplicated per item (one slug per rule), so
            # a story mentioning chips twice still counts once as chips here.
            for slug in matches:
                flow.mentioned_categories[slug] += 1
            if matches:
                flow.matched_items += 1
            if len(matches) > 1:
                flow.multi_label_items += 1

    def record_publish(self, source_id: str, source_name: str, published: bool,
                       from_inserted: bool = False) -> None:
        flow = self._flow(source_id, source_name)
        if published:
            flow.published += 1
            if from_inserted:
                flow.published_from_inserted += 1
        else:
            flow.held_back += 1

    def finish(self) -> None:
        self.finished_at = datetime.now(timezone.utc)
        for flow in self.flows.values():
            if not flow.balanced:
                self.warnings.append(
                    f"{flow.source_id}: fetched {flow.fetched} != "
                    f"filtered {flow.filtered} + quality_rejected {flow.quality_rejected} + "
                    f"dup_batch {flow.duplicate_in_batch} + dup_archive "
                    f"{flow.duplicate_in_archive} + inserted {flow.inserted}"
                )

    # -- output --------------------------------------------------------------
    def totals(self) -> dict:
        def s(attr: str) -> int:
            return sum(getattr(f, attr) for f in self.flows.values())

        return {
            "sources": len(self.flows),
            "sources_ok": sum(1 for f in self.flows.values() if f.fetch_status == "ok"),
            "sources_failed": sum(1 for f in self.flows.values() if f.fetch_status == "error"),
            FETCHED: s(FETCHED),
            FILTERED: s(FILTERED),
            QUALITY_REJECTED: s(QUALITY_REJECTED),
            DUPLICATE_IN_BATCH: s(DUPLICATE_IN_BATCH),
            DUPLICATE_IN_ARCHIVE: s(DUPLICATE_IN_ARCHIVE),
            INSERTED: s(INSERTED),
            "published": s("published"),
            "held_back": s("held_back"),
        }

    def _category_block(self, attr: str, basis: str) -> dict:
        counts = Counter()
        for flow in self.flows.values():
            counts.update(getattr(flow, attr))
        total = sum(counts.values())
        return OrderedDict(
            (slug, {"label": LABELS.get(slug, slug), basis: n,
                    "share": round(n / total, 4) if total else 0.0})
            for slug, n in counts.most_common()
        )

    def primary_category_totals(self) -> dict:
        """One bucket per inserted event: "what is this story mainly about?".

        `share` is a share of the inserted events, so the column sums to 1.
        """
        return self._category_block("primary_categories", "inserted")

    def mentioned_category_totals(self) -> dict:
        """Every topic an inserted event touches; one count per event per topic.

        `share` is a share of all mentions, not of inserted events, and the total
        can exceed `inserted` — that is the point: it shows stories that also
        bear on another topic (a chip-export story is also a regulation story).
        """
        return self._category_block("mentioned_categories", "mentions")

    def mention_stats(self) -> dict:
        inserted = sum(sum(f.primary_categories.values()) for f in self.flows.values())
        matched = sum(f.matched_items for f in self.flows.values())
        multi = sum(f.multi_label_items for f in self.flows.values())
        mentions = sum(sum(f.mentioned_categories.values()) for f in self.flows.values())
        return OrderedDict(
            inserted=inserted,
            mentions=mentions,
            matched_items=matched,
            multi_label_items=multi,
            mention_coverage=round(matched / inserted, 4) if inserted else 0.0,
            multi_label_share=round(multi / inserted, 4) if inserted else 0.0,
            mentions_per_event=round(mentions / inserted, 3) if inserted else 0.0,
        )

    def to_dict(self) -> dict:
        finished = self.finished_at or datetime.now(timezone.utc)
        return OrderedDict(
            schema=SCHEMA,
            run_id=self.run_id,
            trigger=self.trigger,
            started_at=self.started_at.isoformat(),
            finished_at=finished.isoformat(),
            duration_seconds=round((finished - self.started_at).total_seconds(), 1),
            totals=self.totals(),
            primary_categories=self.primary_category_totals(),
            mentioned_categories=self.mentioned_category_totals(),
            mention_stats=self.mention_stats(),
            unknown_category_share=self._unknown_share(),
            unresolved_publishers=dict(self.unresolved_publishers.most_common()),
            warnings=self.warnings,
            sources=[f.to_dict() for f in self.flows.values()],
        )

    def _unknown_share(self) -> float:
        total = sum(sum(f.primary_categories.values()) for f in self.flows.values())
        if not total:
            return 0.0
        unknown = sum(f.primary_categories.get(UNKNOWN, 0) for f in self.flows.values())
        return round(unknown / total, 4)

    def write(self, directory: Path) -> Path:
        """Write `data/run_reports/<run_id>.json`. Best effort, never fatal."""
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.run_id}.json"
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1),
                        encoding="utf-8")
        return path

    def table(self) -> str:
        """Fixed-width table, safe to print into an Actions log.

        Printed *and* written: the JSON file lives on an ephemeral runner, so the
        log is the durable copy in CI.
        """
        head = (f"{'source':22s} {'fetch':6s} {'got':>5s} {'filt':>5s} {'qual':>5s} "
                f"{'dupb':>5s} {'dupa':>5s} {'new':>4s} {'pub':>4s} {'hold':>5s}")
        lines = [head, "-" * len(head)]
        for f in self.flows.values():
            if f.fetch_status == "ok":
                status = "ok"
            elif f.fetch_status == "error":
                status = f.error_type or "error"
            else:
                status = "skip"   # configured but not selected for this run
            lines.append(
                f"{f.source_id:22s} {status[:6]:6s} {f.fetched:5d} {f.filtered:5d} "
                f"{f.quality_rejected:5d} {f.duplicate_in_batch:5d} "
                f"{f.duplicate_in_archive:5d} {f.inserted:4d} {f.published:4d} "
                f"{f.held_back:5d}"
            )
        t = self.totals()
        lines.append("-" * len(head))
        lines.append(
            f"{'TOTAL':22s} {'':6s} {t[FETCHED]:5d} {t[FILTERED]:5d} "
            f"{t[QUALITY_REJECTED]:5d} {t[DUPLICATE_IN_BATCH]:5d} "
            f"{t[DUPLICATE_IN_ARCHIVE]:5d} {t[INSERTED]:4d} {t['published']:4d} "
            f"{t['held_back']:5d}"
        )
        lines.append(self.topic_line())
        return "\n".join(lines)

    def topic_line(self) -> str:
        """One compact line: top topics by primary, then by mention.

        The log is the durable copy of the report in CI, so the two taxonomy views
        have to be legible there too — otherwise "chips dominates" is the only
        thing a reader can conclude.
        """
        primary = list(self.primary_category_totals().items())[:4]
        mentioned = list(self.mentioned_category_totals().items())[:4]
        stats = self.mention_stats()

        def fmt(block):
            return ", ".join(f"{slug} {d.get('inserted', d.get('mentions', 0))}"
                             for slug, d in block) or "-"

        return (f"{'topics':22s} primary {fmt(primary)} | mentioned {fmt(mentioned)} "
                f"| matched {stats['matched_items']}/{stats['inserted']} "
                f"multi {stats['multi_label_items']} mentions {stats['mentions']}")


def _error_type(error: str | None) -> str:
    """`HTTPStatusError: Client error '429 ...'` -> `HTTPStatusError_429`."""
    if not error:
        return ""
    head = str(error).split(":", 1)[0].strip()
    import re

    code = re.search(r"\b(\d{3})\b", str(error))
    return f"{head}_{code.group(1)}" if code else head


def _default_run_id(moment: datetime) -> str:
    """GitHub run id when available — it is the join key to the job log."""
    env = os.environ.get("GITHUB_RUN_ID", "").strip()
    return env or moment.strftime("%Y%m%dT%H%M%SZ")


def _default_trigger() -> str:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return "local"
    return "scheduled" if os.environ.get("GITHUB_EVENT_NAME") == "schedule" else "manual"
