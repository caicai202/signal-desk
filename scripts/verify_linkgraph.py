"""Walk the generated site and report who links to whom.

`tests/` proves the templates render; it cannot see the shape of the site that
comes out. Two failures only show up in the built directory:

  * a page that exists, is submitted in the sitemap, and nothing links to it;
  * a page that only reaches its neighbours through JavaScript.

Both are invisible to a render test and fatal to crawl discovery, so this
script reads `out/` the way a crawler would — plain `<a href>` only — and
prints an inbound count for every page the sitemap submits, plus any page in
the build that nothing links to.

    python scripts/verify_linkgraph.py --out out
    python scripts/verify_linkgraph.py --out out --fail-on-orphans
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

HREF = re.compile(r'<a\b[^>]*?\bhref="([^"]+)"', re.I)
LOC = re.compile(r"<loc>(.*?)</loc>")
MAIN = re.compile(r"(?s)<main\b.*?</main>")


def pretty(rel: str) -> str:
    if rel == "index.html":
        return "/"
    if rel.endswith("/index.html"):
        return "/" + rel[: -len("index.html")]
    if rel.endswith(".html"):
        return "/" + rel[: -len(".html")]
    return "/" + rel


def normalise(href: str) -> str | None:
    """The URL a crawler would follow, or None when it is not a page link."""
    href = href.split("#", 1)[0].split("?", 1)[0].strip()
    if not href or href.startswith(("mailto:", "javascript:", "tel:", "data:")):
        return None
    if href.startswith("http://") or href.startswith("https://"):
        return None  # off-site: counted separately, never a discovery path
    if href.startswith("//"):
        return None
    if not href.startswith("/"):
        return None
    return href


def url_to_file(out: Path, url: str) -> Path | None:
    rel = url.lstrip("/")
    candidates = [out / rel, out / rel / "index.html"]
    if rel and not rel.endswith(".html"):
        candidates.append(out / (rel + ".html"))
    for candidate in candidates:
        if candidate.is_file() and candidate.suffix == ".html":
            return candidate
    return None


def build_graph(out: Path):
    pages = {pretty(str(p.relative_to(out)).replace("\\", "/")): p
             for p in out.rglob("*.html")}
    inbound: dict[str, set[str]] = defaultdict(set)
    for url, path in pages.items():
        html = path.read_text(encoding="utf-8", errors="ignore")
        # Whole document, not just <main>: footer and nav links are followable
        # and are exactly how the transparency pages stay reachable.
        html = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", html)
        for href in HREF.findall(html):
            target = normalise(href)
            if target is None:
                continue
            if url_to_file(out, target) is None:
                continue
            if target != url:
                inbound[target].add(url)
    return pages, inbound


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="out")
    ap.add_argument("--fail-on-orphans", action="store_true")
    args = ap.parse_args()
    out = Path(args.out)
    print(f"out: {out}")

    pages, inbound = build_graph(out)
    print(f"pages: {len(pages)}")

    sitemap = out / "sitemap.xml"
    submitted = [u.strip() for u in LOC.findall(sitemap.read_text(encoding="utf-8"))] \
        if sitemap.exists() else []
    # <loc> is absolute; the graph is keyed by path.
    submitted = [urlsplit(u).path or "/" for u in submitted]
    print(f"sitemap urls: {len(submitted)}")

    missing, starved = [], []
    for url in submitted:
        if url_to_file(out, url) is None:
            missing.append(url)
            continue
        sources = inbound.get(url, set())
        if not sources:
            starved.append(url)
    if missing:
        print("MISSING (submitted, no file):")
        for url in missing:
            print("  ", url)
    if starved:
        print("NO INBOUND (submitted, nothing links to it):")
        for url in starved:
            print("  ", url)

    briefs = sorted(u for u in pages if u.startswith("/briefs/") and u != "/briefs/")
    print(f"deep pages: {len(briefs)}")
    weak = []
    for url in briefs:
        sources = sorted(inbound.get(url, set()))
        flag = "" if len(sources) >= 2 else "  <-- thin"
        if len(sources) < 2:
            weak.append(url)
        print(f"  {url:<34} inbound={len(sources):<3}{flag}")
        for src in sources[:4]:
            print(f"      from {src}")

    orphans = [u for u in pages
               if u not in ("/",) and not inbound.get(u) and u not in submitted]
    if orphans:
        print(f"orphans in build (no inbound, not submitted): {len(orphans)}")
        for url in sorted(orphans)[:15]:
            print("  ", url)

    ok = not missing and not starved
    print("RESULT:", "ok" if ok else "problems found")
    if args.fail_on_orphans and (missing or starved):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
