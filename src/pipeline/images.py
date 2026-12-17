"""Fetch original article images (og:image) and store them locally.

News sites publish a canonical preview image in their HTML. We take that image,
download it to the static site's own /images/ directory, and link locally — no
hotlinking, no tracker URLs, and the image survives if the original page moves.

Only the image bytes are copied. We never copy article text or reuse a publisher's
branding beyond the editorial preview image they explicitly publish for sharing.
"""
from __future__ import annotations

import hashlib
import io
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx

from ..config import Settings
from ..storage import Database, Event

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"

# Cloudflare Pages rejects an entire deployment for one file over 25 MiB
# ("Pages only supports files up to 25 MiB in size"). That is not a soft limit
# and it cannot be raised, so a single full-resolution publisher image behind
# an og:image tag is enough to keep the whole site on yesterday's build — which
# is exactly what happened on 2026-12-16 and again on 2026-12-17, with every
# step before the deploy green.
#
# Oversized images are re-encoded to a card-sized JPEG rather than dropped.
# Dropping them fixed the deploy but cost the card its picture, and at least one
# publisher (Crunchbase) serves a 27 MiB print-resolution photo in its sharing
# tag as a matter of course — every one of its stories would have shipped blank.
# The preview never needs to be larger than the card it sits in.
MAX_IMAGE_BYTES = 12 * 1024 * 1024

# A download past this is not a preview image at all (a video, an archive, a
# mislabelled scan). Refused before it is decoded, so a hostile or broken
# publisher cannot make the run spend memory on it.
MAX_DOWNLOAD_BYTES = 40 * 1024 * 1024

# 1600px on the long edge covers a 2x card and a 1200px-wide social preview;
# quality 82 is visually indistinguishable at those sizes for photographic
# content and lands a 27 MiB photo at a few hundred KB.
PREVIEW_MAX_EDGE = 1600
PREVIEW_QUALITY = 82

try:  # optional at import time so a missing Pillow degrades to "skip", not crash
    from PIL import Image, ImageOps

    _PIL = True
except ImportError:  # pragma: no cover - exercised by patching _PIL in tests
    _PIL = False


def _oversized(declared_length: str | None, body: bytes, limit: int = MAX_IMAGE_BYTES) -> bool:
    """True when an image is over `limit`.

    Two independent checks because neither is reliable alone: Content-Length is
    what a well-behaved server declares (checked first so a huge body is at
    least known to be huge), but it is optional and sometimes lies, so the
    bytes that actually arrived decide.
    """
    if declared_length and declared_length.strip().isdigit():
        if int(declared_length) > limit:
            return True
    return len(body) > limit


def _shrink(body: bytes, limit: int = MAX_IMAGE_BYTES) -> bytes | None:
    """Re-encode an over-limit image to a preview-sized JPEG.

    Returns None when the image cannot be made to fit — unreadable bytes, an
    unsupported container, or a re-encode that still exceeds `limit` — so the
    caller falls back to skipping the picture. Never raises: images are
    optional and must not fail a build.
    """
    if not _PIL:
        return None
    try:
        with Image.open(io.BytesIO(body)) as img:
            # Phone and print photos carry EXIF rotation; ignoring it publishes
            # the image on its side.
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                # JPEG has no alpha channel. Flatten onto white, or every
                # transparent logo becomes a black rectangle.
                rgba = img.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.split()[-1])
                img = flat
            else:
                img = img.convert("RGB")
            img.thumbnail((PREVIEW_MAX_EDGE, PREVIEW_MAX_EDGE), Image.LANCZOS)
            out = io.BytesIO()
            # optimize + progressive shave roughly a third off the same pixels.
            img.save(out, format="JPEG", quality=PREVIEW_QUALITY, optimize=True, progressive=True)
            shrunk = out.getvalue()
            return shrunk if len(shrunk) <= limit else None
    except Exception:  # noqa: BLE001 - a broken image is a missing image
        return None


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
            body = img.content
            # Too big to even decode — refuse without spending memory on it.
            if _oversized(img.headers.get("content-length"), body, MAX_DOWNLOAD_BYTES):
                print(f"[images] skip {len(body)}B download (not a preview): {image_url}")
                return event_id, ""
            if _oversized(img.headers.get("content-length"), body):
                # Over the storage limit but plausibly a real photo: shrink it
                # to preview size instead of dropping it. The re-encode is JPEG,
                # so the stored name follows the bytes, not the source type.
                shrunk = _shrink(body)
                if not shrunk:
                    print(f"[images] skip oversized {len(body)}B (could not shrink): {image_url}")
                    return event_id, ""
                print(f"[images] shrank {len(body)}B -> {len(shrunk)}B: {image_url}")
                body, ctype = shrunk, "image/jpeg"
            ext = "jpg" if "jpeg" in ctype else "png" if "png" in ctype else "webp" if "webp" in ctype else "jpg"
            name = f"{event_id}.{ext}"
            (out_dir / name).write_bytes(body)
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
