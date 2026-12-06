"""Structured API adapters: Hacker News and GDELT."""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import httpx

from .base import BaseSource, Item, UA


class HackerNewsSource(BaseSource):
    """Fetch top stories above a score threshold via Firebase public API."""

    BASE = "https://hacker-news.firebaseio.com/v0"

    def _fetch(self) -> list[Item]:
        top_ids = self.get(f"{self.BASE}/topstories.json").json()[:100]
        threshold = float(self.cfg.get("min_score", 80))

        def get_story(sid: int) -> dict | None:
            try:
                resp = httpx.get(
                    f"{self.BASE}/item/{sid}.json",
                    timeout=self.settings.fetch_timeout,
                    headers={"User-Agent": UA},
                )
                resp.raise_for_status()
                return resp.json()
            except Exception:  # noqa: BLE001 - skip individual failures
                return None

        stories: list[dict] = []
        with ThreadPoolExecutor(max_workers=12) as pool:
            futures = [pool.submit(get_story, sid) for sid in top_ids]
            for future in as_completed(futures):
                story = future.result()
                if story:
                    stories.append(story)

        stories.sort(key=lambda x: x.get("score", 0), reverse=True)
        items: list[Item] = []
        for story in stories:
            if story.get("deleted") or story.get("type") != "story":
                continue
            score = float(story.get("score", 0))
            if score < threshold:
                continue
            title = story.get("title", "")
            if "ask hn" in title.lower():
                continue
            items.append(
                self._item(
                    title=title,
                    url=story.get("url") or f"https://news.ycombinator.com/item?id={story.get('id')}",
                    summary="",
                    score=score,
                    published=datetime.fromtimestamp(story.get("time", 0), tz=timezone.utc),
                )
            )
            if len(items) >= self.max_items:
                break
        return items


def gdelt_queries(value: str | None, default: str) -> list[str]:
    """Split a `||`-separated query list, falling back to the configured one.

    Pure because it is the only testable part of the backfill: the request
    itself needs the network, but "did the operator's list reach the API" is
    exactly what a wrong separator would silently break.
    """
    parts = [q.strip() for q in (value or "").split("||") if q.strip()]
    return parts or [default]


class GDELTSource(BaseSource):
    """GDELT 2.0 DOC API — global newswire, English only.

    The window is a parameter, not a constant. A daily run only needs two days,
    but a backfill needs weeks, and the archive it produces is what makes a
    dossier page thick enough to be worth indexing: measured on 2026-12-06 the
    average company had three dispatches, because ingestion had only ever
    looked two days back. `GDELT_TIMESPAN` (e.g. `30d`) and `GDELT_MAXRECORDS`
    exist for that one-off job; unset, the source behaves exactly as before.
    """

    BASE = "https://api.gdeltproject.org/api/v2/doc/doc"

    def _fetch(self) -> list[Item]:
        params = {
            "query": self.cfg.get("query", "AI sourcelang:english"),
            "mode": "artlist",
            "format": "json",
            "maxrecords": os.environ.get("GDELT_MAXRECORDS") or str(self.max_items),
            # GDELT caps this at three months; anything longer is clipped there.
            "timespan": os.environ.get("GDELT_TIMESPAN") or self.cfg.get("timespan", "2d"),
            "sort": "datedesc",
        }
        # A backfill cannot page: the DOC API returns the newest `maxrecords`
        # matching rows and takes no offset, so a wider `timespan` only re-reads
        # what the daily run already has (measured 2026-12-06: 250 of 250
        # duplicate). GDELT_QUERY takes several queries separated by `||`, each
        # run as its own request — one query per subject is how you look back
        # over months without writing a pager that does not exist.
        queries = gdelt_queries(os.environ.get("GDELT_QUERY"), params["query"])
        items: list[Item] = []
        for query in queries:
            data = self.get(self.BASE, params={**params, "query": query}).json()
            articles = data.get("articles", [])
            # The only way to tell "the world wrote little" from "the query was
            # wrong" is the raw count per query. A backfill that returns nothing
            # used to look identical to a backfill that found nothing new.
            print(f"[gdelt] {query!r} -> {len(articles)} articles")
            for article in articles:
                url = article.get("url", "")
                if not url:
                    continue
                published = None
                raw_date = article.get("seendate", "")
                if raw_date:
                    try:
                        published = datetime.strptime(raw_date, "%Y%m%d%H%M%S").replace(
                            tzinfo=timezone.utc
                        )
                    except ValueError:
                        pass
                items.append(
                    self._item(
                        title=article.get("title", ""),
                        url=url,
                        summary=article.get("language", ""),
                        source_name=publisher_for(article, url),
                        published=published,
                    )
                )
        return items


# Acronyms that title-casing would ruin. Kept tiny on purpose: the fallback is
# already honest, and a wrong expansion ("Wsj") is worse than the domain.
_ACRONYMS = {"cnbc", "bbc", "npr", "wsj", "nyt", "ft", "ap", "afp", "bbc", "cbs", "cnn", "abc", "nbc"}


def publisher_for(article: dict, url: str) -> str:
    """The publisher's name, for the byline — never the country.

    GDELT's `sourcecountry` is the *country of the outlet*: used as a byline it
    read as "China" above four TSMC stories that Indian and Taiwanese sites
    published, and "United States" above a Forbes market piece (2026-12-06).
    A state-agency-looking byline damages trust more than a plain domain does,
    so the domain wins whenever GDELT supplies one.
    """
    domain = (article.get("domain") or "").strip()
    if not domain:
        # No domain in the payload: fall back to the URL host, then to GDELT.
        parsed = url.split("//")[-1].split("/")[0]
        domain = parsed if "." in parsed else ""
    if not domain:
        return article.get("sourcecountry") or "GDELT"
    host = domain.lower().removeprefix("www.").split(":")[0]
    label = host.split(".")[-2] if host.count(".") >= 1 else host
    if label in _ACRONYMS:
        return label.upper()
    return label.replace("-", " ").title()
