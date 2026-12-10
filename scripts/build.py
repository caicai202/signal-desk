"""One-shot CLI: fetch -> process -> generate static site.

Usage (from project root, with .venv active):
  python scripts/build.py --seed          # offline demo with sample data
  python scripts/build.py                 # live fetch from configured sources
  python scripts/build.py --ids techcrunch gn_ai_funding
"""
from __future__ import annotations

import argparse
import dataclasses
import os
import sys
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import Settings  # noqa: E402
from src.pipeline.run import run_pipeline  # noqa: E402
from src.site import SiteGenerator  # noqa: E402
from src.storage import Database  # noqa: E402


def _emit_health(signals, annotate: bool) -> None:
    """Print the run's health, and make warnings visible in the Actions UI.

    Annotations, never a non-zero exit: a stale source or a quiet day must not
    block the deploy of the archive that did get built.
    """
    from src.pipeline.health import format_line

    print(format_line(signals))
    if annotate:
        for s in signals:
            if s.level == "warn":
                print(f"::warning title=Signal Desk health::{s.message}")


@contextmanager
def snapshot_database(source: Path):
    """Yield a consistent, read-only-safe copy of an archive, and clean up after.

    `copy2` is the wrong primitive here: rows committed but not yet
    checkpointed live in `<db>-wal`, so a bare file copy can return a database
    missing the newest transactions. SQLite's backup API reads through the WAL.

    The source is opened read-only through a `file:` URI, and the path is
    percent-encoded first — a directory called `a?b` or `100%` would otherwise
    be parsed as URI syntax (`?mode=ro`, escapes) instead of as a filename.
    The temporary directory is removed on the way out, including on failure, so
    repeated audits do not litter the temp dir.
    """
    import shutil
    import sqlite3
    import tempfile
    from urllib.parse import quote

    source = Path(source)
    if not source.is_file():
        raise SystemExit(f"--db {source} does not exist")
    workdir = Path(tempfile.mkdtemp(prefix="signal-desk-render-"))
    try:
        target = workdir / "render.db"
        uri = "file:" + quote(source.as_posix(), safe="/:") + "?mode=ro"
        src = sqlite3.connect(uri, uri=True)
        try:
            dst = sqlite3.connect(target)
            try:
                with dst:
                    src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        yield target
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the Signal Desk static site")
    parser.add_argument("--seed", action="store_true", help="Use offline sample data")
    parser.add_argument("--ids", nargs="*", help="Limit to specific source IDs")
    parser.add_argument("--no-publish", action="store_true", help="Only ingest, do not rewrite/publish")
    parser.add_argument("--build-only", action="store_true", help="Only regenerate site from DB")
    parser.add_argument("--no-images", action="store_true", help="Skip fetching original og:images")
    parser.add_argument("--publish-ids", nargs="*", help="Rewrite/publish only these draft event ids")
    parser.add_argument("--briefs", action="store_true", help="Generate entity deep-dive briefs")
    parser.add_argument("--db", help="Archive to render (default: data/signals.db)")
    parser.add_argument("--out", help="Output directory (default: out)")
    args = parser.parse_args()

    settings = Settings.load()
    if args.out:
        settings = dataclasses.replace(settings, out_dir=Path(args.out))
    # A production snapshot has to be renderable without swapping the working
    # copy of data/signals.db: the link-graph audit is only meaningful against
    # the archive that is actually live. Database opens read-write and runs
    # create_all, so the evidence file is never handed to it directly.
    if args.db:
        with snapshot_database(Path(args.db)) as snapshot:
            _build(dataclasses.replace(settings, db_path=snapshot), args)
        return
    _build(settings, args)


def _build(settings: Settings, args) -> None:
    db = Database(settings.db_path)

    report = None
    status: dict[str, str] = {}
    pages = 0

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
        if report.metrics:
            # The runner is ephemeral, so the log is the durable copy of the
            # per-source accounting; the JSON file is the machine-readable one.
            print("[metrics]")
            print(report.metrics.table())
            try:
                path = report.metrics.write(settings.root / "data" / "run_reports")
                print(f"[metrics] report written: {path}")
            except OSError as exc:
                print(f"::warning title=Signal Desk metrics::report not written: {exc}")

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

    # Only a run that fetched can be judged on fetching; a rebuild is judged on
    # the archive it rendered and the dossiers it refreshed.
    from src.pipeline.health import evaluate

    signals = evaluate(
        fetch_total=len(report.fetch.results) if report and report.fetch else 0,
        failed_sources=[e.source_name for e in (report.fetch.errors if report and report.fetch else [])],
        new_events=report.new_events if report else 0,
        published=report.published if report else 0,
        held_back=report.held_back if report else 0,
        briefs=status if args.briefs else None,
        pages=pages,
    )
    _emit_health(signals, annotate=bool(os.environ.get("GITHUB_ACTIONS")))


if __name__ == "__main__":
    main()
