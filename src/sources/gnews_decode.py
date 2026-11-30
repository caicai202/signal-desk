"""Resolve Google News RSS redirect links to the original publisher URL.

Google's CBMi tokens no longer embed the publisher URL in plain text; modern
ones need a signed exchange via batchexecute. We delegate that to the
maintained `googlenewsdecoder` package rather than reimplementing a fragile
private API. Legacy tokens are still decoded offline (zero network).

Decoding is best-effort: any failure returns the original Google URL so
ingestion and publishing never break.
"""
from __future__ import annotations

import base64
import re
from urllib.parse import urlparse

from googlenewsdecoder import GoogleDecoder


def _offline_decode(url: str) -> str:
    """Legacy CBMi tokens contain the publisher URL as plain UTF-8."""
    parsed = urlparse(url)
    if parsed.hostname not in ("news.google.com", "www.news.google.com"):
        return ""
    parts = parsed.path.split("/")
    if len(parts) < 3 or parts[-2] != "articles":
        return ""
    try:
        code = parts[-1]
        raw = base64.urlsafe_b64decode(code + "=" * ((4 - len(code) % 4) % 4))
    except Exception:
        return ""
    match = re.search(rb"https?://[^\x00-\x20\x7f]+", raw)
    if match:
        candidate = match.group(0).decode("utf-8", errors="ignore")
        if candidate.startswith("http") and "." in candidate:
            return candidate
    return ""


def is_google_news(url: str) -> bool:
    return urlparse(url).hostname in ("news.google.com", "www.news.google.com")


def resolve_many(urls: list[str], max_items: int = 40) -> dict[str, str]:
    """Return {google_url: publisher_url} for resolvable links.

    Uses one batched RPC call for all signed tokens — a single request for
    the whole feed instead of one per article, which avoids rate limits.
    """
    resolved: dict[str, str] = {}
    pending: list[str] = []
    for url in urls[:max_items]:
        direct = _offline_decode(url)
        if direct:
            resolved[url] = direct
        elif is_google_news(url):
            pending.append(url)
    if not pending:
        return resolved

    try:
        with GoogleDecoder(timeout=12) as decoder:
            results = decoder.decode_google_news_urls(pending)
        for url, result in zip(pending, results):
            if result.get("success"):
                decoded = result.get("decoded_url", "")
                if decoded and decoded.startswith("http"):
                    resolved[url] = decoded
    except Exception:
        # Network/proxy failures are expected in local dev; keep originals.
        pass
    return resolved


def resolve_one(url: str) -> str:
    """Resolve a single URL; returns original on any failure."""
    if not is_google_news(url):
        return url
    return resolve_many([url]).get(url, url)
