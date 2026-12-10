"""Fetch orchestration: build adapters from config, run with delay and failure isolation."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from ..sources import (
    BaseSource, FetchResult, GDELTSource, GoogleNewsSource,
    HackerNewsSource, Item, RSSSource,
)

SOURCE_MAP = {
    "rss": RSSSource,
    "google_news": GoogleNewsSource,
    "api": None,  # resolved by `api` key
}

API_MAP = {
    "hackernews": HackerNewsSource,
    "gdelt": GDELTSource,
}


def build_source(cfg: dict, settings) -> BaseSource | None:
    kind = cfg.get("type", "rss")
    if kind == "api":
        cls = API_MAP.get(cfg.get("api", ""))
    else:
        cls = SOURCE_MAP.get(kind)
    return cls(cfg, settings) if cls else None


@dataclass
class FetchReport:
    results: list[FetchResult]

    @property
    def all_items(self) -> list[Item]:
        return [item for r in self.results for item in r.items]

    @property
    def errors(self) -> list[FetchResult]:
        return [r for r in self.results if not r.ok]

    def summary(self) -> str:
        ok = len(self.results) - len(self.errors)
        total = len(self.all_items)
        return f"{ok}/{len(self.results)} sources ok · {total} items fetched · {len(self.errors)} errors"


def fetch_all(
    settings,
    source_ids: list[str] | None = None,
    delay: float | None = None,
) -> FetchReport:
    """Fetch sources. By default only tier 1 (editorial AI-business feeds);
    tier 2 (community/satirical/wire sources) is opt-in via --ids.
    """
    delay = settings.fetch_delay if delay is None else delay
    selected = [
        cfg for cfg in settings.sources
        if (source_ids is None and int(cfg.get("tier", 1)) == 1)
        or (source_ids is not None and cfg.get("id") in source_ids)
    ]

    def run_one(cfg: dict) -> FetchResult:
        source = build_source(cfg, settings)
        if source is None:
            return FetchResult(cfg.get("id", "?"), cfg.get("name", "?"), [], "unknown source type")
        if delay:
            time.sleep(delay * hash(cfg.get("id", "")) % 5 / 5)  # stagger starts
        return source.fetch()

    results: list[FetchResult] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(run_one, cfg): cfg for cfg in selected}
        for future in as_completed(futures):
            results.append(future.result())
    # Preserve config order for deterministic output
    order = {cfg.get("id"): i for i, cfg in enumerate(selected)}
    results.sort(key=lambda r: order.get(r.source_id, 999))

    # Resolve Google News redirect links to publisher URLs. One batched RPC
    # for the whole feed; failure keeps the original URL (best-effort).
    gn_items = [
        item for r in results for item in r.items
        if item.url.startswith("https://news.google.com/rss/articles/")
    ]
    if gn_items:
        from ..sources.gnews_decode import resolve_many
        resolved = resolve_many([i.url for i in gn_items], max_items=len(gn_items))
        for item in gn_items:
            real = resolved.get(item.url)
            if real:
                # Item.id is derived from URL at construction, so re-derive it
                # after swapping to the canonical publisher URL.
                from ..sources.base import make_id
                item.url = real
                item.id = make_id(real)

    # Strip publisher/section furniture so every downstream stage — dedupe,
    # entity matching, the LLM prompt and page titles — sees a clean headline.
    from .filter import clean_title
    for r in results:
        for item in r.items:
            item.title = clean_title(item.title, item.source_name)

    return FetchReport(results)


def dedupe_report(items: list[Item]) -> tuple[list[Item], list[tuple[Item, str, str]]]:
    """`dedupe()` plus the reason and the survivor each dropped item lost to.

    Returns `(kept, dropped)` where dropped entries are
    `(item, reason, duplicate_of_id)`; reason is `duplicate_url` or
    `duplicate_title`. The kept list is identical to `dedupe()`'s, in order.
    """
    import re

    seen_ids: dict[str, str] = {}
    seen_titles: dict[str, str] = {}
    out: list[Item] = []
    dropped: list[tuple[Item, str, str]] = []
    for item in items:
        if item.id in seen_ids:
            dropped.append((item, "duplicate_url", seen_ids[item.id]))
            continue
        title_key = re.sub(r"[^a-z0-9]", "", item.title.lower())
        if title_key and title_key in seen_titles:
            dropped.append((item, "duplicate_title", seen_titles[title_key]))
            continue
        seen_ids[item.id] = item.id
        if title_key:
            seen_titles[title_key] = item.id
        out.append(item)
    return out, dropped


def dedupe(items: list[Item]) -> list[Item]:
    """Drop duplicate URLs and near-duplicate titles."""
    return dedupe_report(items)[0]
