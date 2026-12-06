"""Push the sitemap's URLs to IndexNow (Bing, Yandex, Seznam).

Why this exists: every other indexing channel needs an account, and this
repository has none the build can reach. IndexNow needs a key file the site
already serves, so a daily run can tell three engines which pages changed
without anybody logging in. Google has no equivalent endpoint and still finds
the sitemap on its own.

Usage:
    python scripts/indexnow.py               # submit every URL in out/sitemap.xml
    python scripts/indexnow.py --dry-run     # print what would be sent
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import Settings  # noqa: E402

ENDPOINT = "https://api.indexnow.org/indexnow"


def sitemap_urls(out_dir: Path) -> list[str]:
    xml = (out_dir / "sitemap.xml").read_text(encoding="utf-8")
    return re.findall(r"<loc>(.*?)</loc>", xml)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--out", default=str(ROOT / "out"))
    args = parser.parse_args()

    settings = Settings.load()
    key = (settings.site.get("indexnow_key") or "").strip()
    if not key:
        print("[indexnow] no site.indexnow_key in config/site.yaml; nothing to do")
        return 0

    host = settings.site_url.split("://", 1)[-1].rstrip("/")
    urls = sitemap_urls(Path(args.out))
    if not urls:
        print("[indexnow] sitemap lists no URLs; nothing to do")
        return 0
    payload = {
        "host": host,
        "key": key,
        "keyLocation": f"https://{host}/{key}.txt",
        "urlList": urls,
    }
    if args.dry_run:
        print(f"[indexnow] would submit {len(urls)} URLs to {ENDPOINT} for {host}")
        for u in urls[:5]:
            print("  ", u)
        return 0

    try:
        resp = httpx.post(ENDPOINT, json=payload, timeout=30)
    except httpx.HTTPError as exc:
        # A failed ping costs nothing: the sitemap is still there and the
        # engines still crawl it. Record and exit clean rather than fail the run.
        print(f"[indexnow] request failed: {type(exc).__name__}: {exc}")
        return 0
    # 200 = accepted, 202 = accepted but key still being validated.
    print(f"[indexnow] {len(urls)} URLs -> HTTP {resp.status_code} {resp.text[:160]!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())