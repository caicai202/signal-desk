"""Drop cached preview images that are too large to deploy.

Cloudflare Pages rejects a whole upload when any single file is over 25 MiB
("Pages only supports files up to 25 MiB in size"), and the archive of preview
images is cached between runs. So one oversized image does not fail once — it
fails every run from then on, with every step before the deploy green. That is
how 2026-12-16 and 2026-12-17 both died and how the site stayed on the 12-15
build: there was nothing to self-heal from.

src/pipeline/images.py now refuses over-size downloads, which stops new ones.
This script is for the ones already in the archive. It deletes the file, clears
the event's image_path so the page renders without a preview instead of with a
broken <img>, and prints what it did. Deleted bytes are re-derivable by design —
they are third-party preview images, never editorial content.

Run through daily.yml right after the archive is restored, or by hand:

    python scripts/prune_oversized_images.py data/signals.db            # apply
    python scripts/prune_oversized_images.py data/signals.db --dry-run  # report
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from src.site.generator import MAX_PUBLISH_BYTES  # noqa: E402
from src.storage import Database, Event  # noqa: E402


def prune(db_path: Path, limit: int = MAX_PUBLISH_BYTES, dry_run: bool = False) -> list[tuple[str, int]]:
    """Delete over-limit images under db_path.parent/images and clear refs.

    Returns [(filename, bytes)] so the caller can log or assert on it.
    """
    images = db_path.parent / "images"
    if not images.is_dir():
        return []

    oversized = [p for p in sorted(images.rglob("*")) if p.is_file() and p.stat().st_size > limit]
    if not oversized or dry_run:
        return [(p.name, p.stat().st_size) for p in oversized]

    removed = [(p.name, p.stat().st_size) for p in oversized]
    db = Database(db_path)
    try:
        with db.session() as session:
            for path in oversized:
                ref = f"/images/{path.name}"
                for event in session.scalars(select(Event).filter(Event.image_path == ref)):
                    event.image_path = ""
                path.unlink(missing_ok=True)
            session.commit()
    finally:
        db.engine.dispose()
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path, help="path to signals.db (images live beside it)")
    parser.add_argument("--limit-mib", type=float, default=MAX_PUBLISH_BYTES / 1_048_576)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if not args.db.exists():
        print(f"no archive at {args.db} — nothing to prune")
        return 0

    limit = int(args.limit_mib * 1_048_576)
    found = prune(args.db, limit=limit, dry_run=args.dry_run)
    if not found:
        print("[prune] no oversized images")
        return 0
    verb = "would remove" if args.dry_run else "removed"
    print(f"[prune] {verb} {len(found)} image(s) over {args.limit_mib:g} MiB:")
    for name, size in found:
        print(f"  {size / 1_048_576:6.1f} MiB  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
