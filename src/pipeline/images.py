"""Fetch original article images (og:image) and store them locally.

News sites publish a canonical preview image in their HTML. We take that image,
download it to the static site's own /images/ directory, and link locally — no
hotlinking, no tracker URLs, and the image survives if the original page moves.

Only the image bytes are copied. We never copy article text or reuse a publisher's
branding beyond the editorial preview image they explicitly publish for sharing.
"""
from __future__ import annotations

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx

from ..config import Settings
from ..storage import Database, Event

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"

OG_PATTERNS = (
    re.compile(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', re.I),
    re.compile(r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)', re.I),
)


def _og_image(html: str) -> str:
    for pattern in OG_PATTERNS:
        match = pattern.search(html[:250_000])
        if match:
            return match.group(1).strip()
    return ""


def _fetch_one(event_id: str, url: str, out_dir: Path) -> tuple[str, str]:
    """Return (event_id, local image path) — empty path means no image found."""
    try:
        with httpx.Client(timeout=12, follow_redirects=True, headers={"User-Agent": UA}) as client:
            page = client.get(url)
            if page.status_code != 200:
                return event_id, ""
            image_url = _og_image(page.text)
            if not image_url:
                return event_id, ""
            img = client.get(image_url)
            ctype = img.headers.get("content-type", "")
            if img.status_code != 200 or not ctype.startswith("image/") or len(img.content) < 4000:
                return event_id, ""
            ext = "jpg" if "jpeg" in ctype else "png" if "png" in ctype else "webp" if "webp" in ctype else "jpg"
            name = f"{event_id}.{ext}"
            (out_dir / name).write_bytes(img.content)
            return event_id, f"/images/{name}"
    except Exception:  # noqa: BLE001 - images are optional; never fail the build
        return event_id, ""


def fetch_images(settings: Settings, db: Database, workers: int = 8, limit: int = 60) -> dict:
    """Download preview images for published events. Returns {event_id: local_path}.

    Images live in data/images (persistent) — the site generator wipes out/ on
    every build, so storing them there would lose them before publish.
    """
    out_dir = settings.db_path.parent / "images"
    out_dir.mkdir(parents=True, exist_ok=True)
    with db.session() as s:
        events = s.query(Event).filter(
            Event.status == "published",
            Event.image_path == "",  # already-fetched images are permanent
        ).order_by(Event.published.desc()).limit(limit).all()
        pairs = [(e.id, e.url) for e in events]

    found: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_fetch_one, eid, url, out_dir) for eid, url in pairs]
        for future in as_completed(futures):
            eid, path = future.result()
            if path:
                found[eid] = path

    if found:
        with db.session() as s:
            for eid, path in found.items():
                event = s.get(Event, eid)
                if event:
                    event.image_path = path
            s.commit()
    return found
