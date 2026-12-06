"""Unified source interface and item schema."""
from __future__ import annotations

import hashlib
import html
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

UA = (
    "Mozilla/5.0 (compatible; SignalDeskBot/1.0; "
    "+https://signaldesk.example.com/bot)"
)


def make_id(url: str) -> str:
    return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()[:16]


def decode_entities(value: str | None) -> str:
    """Decode HTML entities exactly once and normalise non-breaking spaces.

    Feeds hand us `S&amp;P`, `&nbsp;` and `&#8217;` verbatim. Left in place the
    entity reaches the page title, the RSS <title> (where escape() turns it
    into a literal `&amp;nbsp;`), the LLM prompt and the client-side search
    index. Decoding happens HERE and only here: doing it again at render time
    would decode twice (`&amp;nbsp;` -> `&nbsp;` -> a real NBSP) and make the
    same string mean different things at different pipeline stages.

    `html.unescape` handles exactly one level, which is the contract:
    `&amp;nbsp;` becomes the literal text `&nbsp;`, NOT a space.
    """
    if not value:
        return ""
    return html.unescape(value).replace("\xa0", " ")


def clean_text(value: str | None, max_len: int = 4000) -> str:
    if not value:
        return ""
    # Order matters: real markup is removed first, so an escaped literal tag
    # (`&lt;b&gt;`) survives decoding as visible text instead of being
    # resurrected into a tag and then stripped.
    value = re.sub(r"<[^>]+>", " ", value)
    value = decode_entities(value)
    value = re.sub(r"\s+", " ", value).strip()
    return value[:max_len]


@dataclass
class Item:
    source_id: str
    source_name: str
    title: str
    url: str
    summary: str = ""
    content: str = ""
    published: datetime | None = None
    category: str = "tech"
    score: float = 0.0
    image_url: str = ""
    editor_note: str = ""  # hand-written editorial judgment, when available
    id: str = field(init=False)

    def __post_init__(self) -> None:
        self.id = make_id(self.url)
        self.title = clean_text(self.title, 300)
        self.summary = clean_text(self.summary, 1200)
        self.content = clean_text(self.content, 6000)


@dataclass
class FetchResult:
    source_id: str
    source_name: str
    items: list[Item] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error


class BaseSource:
    def __init__(self, cfg: dict, settings):
        self.cfg = cfg
        self.settings = settings
        self.source_id = cfg["id"]
        self.name = cfg.get("name", cfg["id"])
        self.category = cfg.get("category", "tech")
        self.max_items = int(
            cfg.get("max_items_per_run", 40)
        )

    def fetch(self) -> FetchResult:
        try:
            items = self._fetch()
            # `max_items_per_run` is the daily cadence: 40 per source keeps a
            # normal run cheap. A backfill needs the source to hand over
            # everything it found, so the cap can be raised for one run without
            # editing config. Unset, behaviour is unchanged.
            limit = int(os.environ.get("MAX_ITEMS_PER_RUN") or self.max_items)
            return FetchResult(self.source_id, self.name, items[:limit])
        except Exception as exc:  # noqa: BLE001 - isolate source failures
            return FetchResult(self.source_id, self.name, [], f"{type(exc).__name__}: {exc}")

    def _fetch(self) -> list[Item]:
        raise NotImplementedError

    @retry(
        retry=retry_if_exception_type((httpx.HTTPError,)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=6),
        reraise=True,
    )
    def get(self, url: str, **kwargs) -> httpx.Response:
        headers = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}
        with httpx.Client(
            timeout=self.settings.fetch_timeout,
            follow_redirects=True,
            headers=headers,
        ) as client:
            resp = client.get(url, **kwargs)
            resp.raise_for_status()
            return resp

    def _item(self, **kwargs) -> Item:
        kwargs.setdefault("source_id", self.source_id)
        kwargs.setdefault("source_name", self.name)
        kwargs.setdefault("category", self.category)
        return Item(**kwargs)
