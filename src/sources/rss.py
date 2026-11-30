"""RSS and Google News adapters."""
from __future__ import annotations

from datetime import datetime, timezone
from urllib.parse import quote

import feedparser

from .base import BaseSource, Item


def _parse_date(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                return datetime(*parsed[:6], tzinfo=timezone.utc)
            except (TypeError, ValueError):
                pass
    return datetime.now(timezone.utc)


class RSSSource(BaseSource):
    def _fetch(self) -> list[Item]:
        resp = self.get(self.cfg["url"])
        feed = feedparser.parse(resp.content)
        items: list[Item] = []
        for entry in feed.entries:
            url = entry.get("link", "")
            if not url:
                continue
            summary = entry.get("summary", "") or entry.get("description", "")
            items.append(
                self._item(
                    title=entry.get("title", ""),
                    url=url,
                    summary=summary,
                    content=entry.get("content", [{}])[0].get("value", "")
                    if entry.get("content")
                    else "",
                    published=_parse_date(entry),
                )
            )
        return items


class GoogleNewsSource(BaseSource):
    """Google News RSS search — broad coverage, no API key required."""

    BASE = "https://news.google.com/rss/search"

    def _fetch(self) -> list[Item]:
        query = self.cfg.get("query", "")
        params = {
            "q": query + (" OR " if query else "") + "when:2d",
            "hl": "en-US",
            "gl": "US",
            "ceid": "US:en",
        }
        url = self.BASE + "?" + "&".join(
            f"{k}={quote(str(v))}" for k, v in params.items()
        )
        resp = self.get(url)
        feed = feedparser.parse(resp.content)
        items: list[Item] = []
        for entry in feed.entries:
            link = entry.get("link", "")
            if not link:
                continue
            source = entry.get("source", {})
            source_title = source.get("title", "Google News") if isinstance(source, dict) else "Google News"
            items.append(
                self._item(
                    title=entry.get("title", ""),
                    url=link,
                    summary=entry.get("summary", ""),
                    source_name=source_title,
                    published=_parse_date(entry),
                )
            )
        return items
