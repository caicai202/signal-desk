"""End-to-end pipeline runner."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from sqlalchemy import select

from ..config import Settings
from ..sources.base import Item
from ..storage import Database, Event, EventEntity
from .entities import EntityExtractor
from .fetch import FetchReport, dedupe_report, fetch_all
from .filter import attribute as attribute_gate
from .rewrite import is_boilerplate_note, rewrite_item
from .source_metrics import RunMetrics


@dataclass
class RunReport:
    fetch: FetchReport
    new_events: int
    published: int
    entities_linked: int
    filtered_out: int = 0
    held_back: int = 0
    metrics: RunMetrics | None = None

    def summary(self) -> str:
        return (
            f"{self.fetch.summary()} · {self.filtered_out} filtered · "
            f"{self.new_events} new events · {self.published} published · "
            f"{self.entities_linked} entity links"
            + (f" · {self.held_back} held for judgment" if self.held_back else "")
        )


def selected_drafts(snapshot: list[dict], only_ids=None) -> list[dict]:
    """The drafts this run is allowed to rewrite.

    Without `only_ids` every draft is fair game, which is what the daily job
    wants. `only_ids` exists for the opposite case: an operator holding real
    publisher stories that arrived outside a scheduled run wants to ship those
    four and leave the rest of the queue untouched — publishing is the only
    step that costs an LLM call and changes what readers see, so it should be
    the step you can aim.
    """
    if not only_ids:
        return snapshot
    wanted = set(only_ids)
    return [row for row in snapshot if row["id"] in wanted]


def run_pipeline(
    settings: Settings,
    db: Database,
    source_ids: list[str] | None = None,
    items: list[Item] | None = None,
    publish: bool = True,
    only_draft_ids=None,
    metrics: RunMetrics | None = None,
) -> RunReport:
    """Fetch (or accept provided items), process, and optionally publish."""
    report = fetch_all(settings, source_ids) if items is None else None
    raw = items if items is not None else (report.all_items if report else [])

    metrics = metrics or RunMetrics(settings.sources)
    if report is not None:
        metrics.record_fetch(report)

    kept, rejected = attribute_gate(raw)
    clean, dedupe_dropped = dedupe_report(kept)
    metrics.record_gate(rejected)
    metrics.record_dedupe(dedupe_dropped)

    inserted, already_stored = db.save_items_detailed(clean)
    metrics.record_insert(inserted, already_stored)
    new_events = len(inserted)
    inserted_ids = {item.id for item in inserted}
    extractor = EntityExtractor(settings, db)

    # Read a snapshot of draft events, then close the session before any writes.
    with db.session() as s:
        rows = s.scalars(
            select(Event).where(Event.status == "draft").order_by(Event.published.desc())
        ).all()
        snapshot = [
            {
                "id": e.id, "source_id": e.source_id, "source_name": e.source_name,
                "title": e.title, "url": e.url, "summary": e.summary,
                "editor_note": e.editor_note,
                "published": e.published, "category": e.category, "score": e.score,
            }
            for e in rows
        ]
        snapshot = selected_drafts(snapshot, only_draft_ids)

    # Pre-compute entity names on the main thread. The extractor writes to the
    # DB (ensure_entity), so calling it from worker threads causes UNIQUE races.
    mentions_by_event = {
        row["id"]: extractor.extract(
            f"{row['title']} {row['summary']}", row["source_name"] or ""
        )
        for row in snapshot
    }
    entity_names = {
        eid: [m.name for m in mentions] for eid, mentions in mentions_by_event.items()
    }

    def _rewrite(row: dict) -> tuple[str, object]:
        item = Item(
            source_id=row["source_id"], source_name=row["source_name"],
            title=row["title"], url=row["url"], summary=row["summary"],
            editor_note=row["editor_note"] or "", published=row["published"],
            category=row["category"], score=row["score"],
        )
        return row["id"], rewrite_item(item, settings, entity_names.get(row["id"], []))

    # LLM calls are the bottleneck (~7s each). Run them concurrently; SQLite
    # writes stay on the main thread below.
    rewrites: dict[str, object] = {}
    if publish and snapshot:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for event_id, rewrite in pool.map(_rewrite, snapshot):
                rewrites[event_id] = rewrite

    published = 0
    held_back = 0
    links = 0
    # Only publish an event when the editorial line is story-specific. The
    # offline composer's category frames are the low-value pattern search and
    # ad reviewers penalise, so those rows stay in the draft queue instead of
    # shipping as thin pages. A hand-written note always satisfies the gate.
    require_judgment = bool((settings.publishing or {}).get("require_judgment", False))
    for row in snapshot:
        mentions = mentions_by_event.get(row["id"], [])
        entity_ids = [getattr(m, "db_id", None) for m in mentions]
        entity_ids = [eid for eid in entity_ids if eid]
        rewrite = rewrites.get(row["id"])

        # One short write transaction per event — avoids long-lived read locks.
        with db.session() as s:
            event = s.get(Event, row["id"])
            if event:
                for eid in entity_ids:
                    exists = s.scalar(
                        select(EventEntity).where(
                            EventEntity.event_id == event.id,
                            EventEntity.entity_id == eid,
                        )
                    )
                    if not exists:
                        s.add(EventEntity(event_id=event.id, entity_id=eid))
                        links += 1
                if rewrite:
                    note = row["editor_note"] or ""
                    judgment = note or rewrite.so_what
                    event.rewritten = rewrite.body
                    event.so_what = rewrite.so_what
                    if note:
                        event.editor_note = note
                    if require_judgment and is_boilerplate_note(judgment):
                        held_back += 1
                        metrics.record_publish(
                            row["source_id"], row["source_name"], published=False
                        )
                    else:
                        event.status = "published"
                        published += 1
                        metrics.record_publish(
                            row["source_id"], row["source_name"], published=True,
                            from_inserted=row["id"] in inserted_ids,
                        )
            s.commit()

    metrics.finish()

    return RunReport(
        fetch=report if report else FetchReport([]),
        new_events=new_events,
        published=published,
        entities_linked=links,
        filtered_out=len(rejected),
        held_back=held_back,
        metrics=metrics,
    )
