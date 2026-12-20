"""Cross-check archive facet results against independently parsed event pages.

Run after a static build:
    python scripts/verify_search_index.py --out out

The index is the client-facing source. This verifier reconstructs only the
facet dimensions (topic, company, date) from each rendered /events/*.html page,
then compares every topic × company × date-window combination.
"""
from __future__ import annotations

import argparse
import gzip
import json
import time
from pathlib import Path

from bs4 import BeautifulSoup


def _direct_event(path: Path) -> dict:
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
    meta = soup.select_one(".event-search-metadata")
    if meta is None:
        raise ValueError(f"{path}: missing event-search-metadata")
    companies = [
        {"slug": node.get("data-company-slug", ""), "name": node.get("data-company-name", "")}
        for node in meta.select("[data-company-slug]")
    ]
    return {
        "id": path.stem,
        "topic": meta.get("data-topic") or "unclassified",
        "date": meta.get("data-date") or "",
        "companies": companies,
    }


def _matches(row: dict, topic: str | None, company: str | None,
             start: str, end: str) -> bool:
    if topic and (row.get("topic") or "unclassified") != topic:
        return False
    companies = row.get("companies") or []
    if company and not any(c.get("slug") == company for c in companies):
        return False
    date = row.get("date") or ""
    if start and (not date or date < start):
        return False
    if end and (not date or date > end):
        return False
    return True


def verify_search_index(out: Path) -> dict:
    out = Path(out)
    index_path = out / "search-index.json"
    if not index_path.is_file():
        raise FileNotFoundError(index_path)
    raw = index_path.read_bytes()
    indexed = json.loads(raw)
    if not isinstance(indexed, list):
        raise ValueError("search-index.json must contain an array")
    direct = [_direct_event(path) for path in sorted((out / "events").glob("*.html"))]
    indexed_ids = [str(row.get("id", "")) for row in indexed]
    direct_ids = [row["id"] for row in direct]
    if len(indexed_ids) != len(set(indexed_ids)):
        raise AssertionError("search index has duplicate IDs")
    if set(indexed_ids) != set(direct_ids):
        raise AssertionError(
            f"index/event page ID mismatch: index={len(indexed_ids)}, pages={len(direct_ids)}"
        )

    topics = sorted({row.get("topic") or "unclassified" for row in direct})
    companies = sorted({
        company["slug"] for row in direct for company in row["companies"] if company["slug"]
    })
    dates = sorted({row["date"] for row in direct if row["date"]})
    if dates:
        # Exercise every valid inclusive range whose boundaries are observed
        # dates, plus each open-ended range and the unbounded archive.
        windows = [("", "")]
        windows.extend((start, "") for start in dates)
        windows.extend(("", end) for end in dates)
        windows.extend(
            (dates[i], dates[j])
            for i in range(len(dates))
            for j in range(i, len(dates))
        )
    else:
        windows = [("", "")]

    combinations = 0
    verification_started = time.perf_counter()
    for topic in [None, *topics]:
        for company in [None, *companies]:
            for start, end in windows:
                expected = {
                    row["id"] for row in direct
                    if _matches(row, topic, company, start, end)
                }
                actual = {
                    str(row["id"]) for row in indexed
                    if _matches(row, topic, company, start, end)
                }
                combinations += 1
                if actual != expected:
                    raise AssertionError(
                        "facet mismatch for "
                        f"topic={topic!r}, company={company!r}, from={start!r}, to={end!r}: "
                        f"index-only={sorted(actual - expected)[:8]}, "
                        f"page-only={sorted(expected - actual)[:8]}"
                    )

    facet_verification_ms = (time.perf_counter() - verification_started) * 1000
    latest_path = out / "latest" / "index.html"
    latest_html = latest_path.read_text(encoding="utf-8") if latest_path.is_file() else ""
    latest_soup = BeautifulSoup(latest_html, "html.parser")
    inline_script_bytes = sum(
        len(tag.get_text().encode("utf-8")) for tag in latest_soup.find_all("script")
        if not tag.get("src")
    )
    inline_style_bytes = sum(
        len(tag.get_text().encode("utf-8")) for tag in latest_soup.find_all("style")
    )
    return {
        "indexed_events": len(indexed),
        "rendered_event_pages": len(direct),
        "facet_combinations_checked": combinations,
        "topic_facets": len(topics),
        "company_facets": len(companies),
        "date_windows": len(windows),
        "facet_verification_ms": round(facet_verification_ms, 2),
        "index_json_bytes": len(raw),
        "index_gzip_bytes_level_9": len(gzip.compress(raw, compresslevel=9)),
        "latest_html_bytes": len(latest_html.encode("utf-8")),
        "latest_inline_script_bytes": inline_script_bytes,
        "latest_inline_style_bytes": inline_style_bytes,
        "latest_inline_total_bytes": inline_script_bytes + inline_style_bytes,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("out"))
    args = parser.parse_args()
    report = verify_search_index(args.out)
    print(json.dumps(report, indent=2))
    print("PASS: every topic × company × date-window facet combination matches event pages")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
