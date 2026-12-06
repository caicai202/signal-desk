"""One-shot CLI: fetch -> process -> generate static site.

Usage (from project root, with .venv active):
  python scripts/build.py --seed          # offline demo with sample data
  python scripts/build.py                 # live fetch from configured sources
  python scripts/build.py --ids techcrunch gn_ai_funding
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import Settings  # noqa: E402
from src.pipeline.run import run_pipeline  # noqa: E402
from src.site import SiteGenerator  # noqa: E402
from src.storage import Database  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the Signal Desk static site")
    parser.add_argument("--seed", action="store_true", help="Use offline sample data")
    parser.add_argument("--ids", nargs="*", help="Limit to specific source IDs")
    parser.add_argument("--no-publish", action="store_true", help="Only ingest, do not rewrite/publish")
    parser.add_argument("--build-only", action="store_true", help="Only regenerate site from DB")
    parser.add_argument("--no-images", action="store_true", help="Skip fetching original og:images")
    parser.add_argument("--publish-ids", nargs="*", help="Rewrite/publish only these draft event ids")
    parser.add_argument("--briefs", action="store_true", help="Generate entity deep-dive briefs")
    args = parser.parse_args()

    settings = Settings.load()
    db = Database(settings.db_path)

    if not args.build_only:
        items = None
        if args.seed:
            from seed import seed_items
            items = seed_items()
        report = run_pipeline(
            settings, db,
            source_ids=args.ids,
            items=items,
            publish=not args.no_publish,
            only_draft_ids=args.publish_ids,
        )
        print("[pipeline]", report.summary())
        if report.fetch and report.fetch.errors:
            for err in report.fetch.errors:
                print(f"  ! {err.source_name}: {err.error}")

    if not args.no_images and not args.seed:
        from src.pipeline.images import fetch_images
        found = fetch_images(settings, db)
        print(f"[images] fetched {len(found)} original preview images -> {settings.out_dir / 'images'}")

    if args.briefs and not args.seed:
        from src.pipeline.briefs import BriefGenerator
        status = BriefGenerator(settings, db).generate()
        made = sum(1 for v in status.values() if v == "generated")
        print(f"[briefs] generated {made} of {len(status)} deep dives: {status}")

    generator = SiteGenerator(settings, db)
    pages = generator.generate()
    print(f"[site] generated {pages} pages -> {settings.out_dir}")


if __name__ == "__main__":
    main()
