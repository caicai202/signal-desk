"""Walk the generated site and report who links to whom.

`tests/` proves the templates render; it cannot see the shape of the site that
comes out. Two failures only show up in the built directory:

  * a page that exists, is submitted in the sitemap, and nothing links to it;
  * a page that only reaches its neighbours through JavaScript.

Both are invisible to a render test and fatal to crawl discovery, so this
script reads `out/` the way a crawler would — plain `<a href>` only — and
reports, for every URL the sitemap submits, how many **distinct pages** link to
it and which ones. Links are resolved through the filesystem rather than by
string comparison, so `/briefs/nvidia`, `/briefs/nvidia/`, `briefs/nvidia` and
`https://host/briefs/nvidia` all count once.

    python scripts/verify_linkgraph.py --out out
    python scripts/verify_linkgraph.py --out out --sources
    python scripts/verify_linkgraph.py --out out --min-inbound 2 --fail-on-orphans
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
SCRIPT_BLOCK = re.compile(r"(?s)<(script|style)\b.*?</\1>")


def pretty(rel: str) -> str:
    if rel == "index.html":
        return "/"
    if rel.endswith("/index.html"):
        return "/" + rel[: -len("index.html")]
    if rel.endswith(".html"):
        return "/" + rel[: -len(".html")]
    return "/" + rel


def resolve(href: str, base: str) -> str | None:
    """The path a crawler would request, or None when it is not a page link.

    Relative, root-relative and absolute forms all arrive here; same-origin
    absolute URLs are kept and off-site ones are left to fail the file lookup,
    which is the same outcome as a crawler refusing to follow them.
    """
    href = href.split("#", 1)[0].split("?", 1)[0].strip()
    if not href or href.startswith(("mailto:", "javascript:", "tel:", "data:", "//")):
        return None
    if href.startswith(("http://", "https://")):
        path = urlsplit(href).path or "/"
        return path
    if href.startswith("/"):
        return href
    # relative to the directory of the page that carries it
    base_dir = base.rsplit("/", 1)[0] or ""
    return base_dir + "/" + href


def url_to_key(out: Path, url: str) -> str | None:
    rel = url.lstrip("/")
    candidates = [out / rel, out / rel / "index.html"]
    if rel and not rel.endswith(".html"):
        candidates.append(out / (rel + ".html"))
    for candidate in candidates:
        if candidate.is_file() and candidate.suffix == ".html":
            return pretty(str(candidate.relative_to(out)).replace("\\", "/"))
    return None


def build_graph(out: Path):
    pages = {pretty(str(p.relative_to(out)).replace("\\", "/")): p
             for p in out.rglob("*.html")}
    inbound: dict[str, set[str]] = defaultdict(set)
    for url, path in pages.items():
        html = SCRIPT_BLOCK.sub(" ", path.read_text(encoding="utf-8", errors="ignore"))
        for href in HREF.findall(html):
            target = resolve(href, url)
            if target is None:
                continue
            key = url_to_key(out, target)
            if key is None or key == url:  # dead link, or a page linking itself
                continue
            inbound[key].add(url)
    return pages, inbound


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="out")
    ap.add_argument("--sources", action="store_true",
                    help="print the linking pages for every submitted URL")
    ap.add_argument("--min-inbound", type=int, default=1,
                    help="inbound pages required before a URL is called healthy")
    ap.add_argument("--fail-on-orphans", action="store_true")
    args = ap.parse_args()
    out = Path(args.out)
    print(f"out: {out}")

    pages, inbound = build_graph(out)
    print(f"pages: {len(pages)}")

    sitemap = out / "sitemap.xml"
    submitted = []
    if sitemap.exists():
        submitted = [urlsplit(u.strip()).path or "/"
                     for u in LOC.findall(sitemap.read_text(encoding="utf-8"))]
    print(f"sitemap urls: {len(submitted)}")

    missing, starved = [], []
    for url in submitted:
        key = url_to_key(out, url)
        if key is None:
            missing.append(url)
            continue
        sources = sorted(inbound.get(key, set()))
        if len(sources) < args.min_inbound:
            starved.append((url, sources))
        if args.sources:
            print(f"  {url:<30} inbound={len(sources)}")
            for src in sources:
                print(f"      from {src}")
    if missing:
        print("MISSING (submitted, no file):")
        for url in missing:
            print("  ", url)
    if starved:
        print(f"WEAK (< {args.min_inbound} distinct inbound pages):")
        for url, sources in starved:
            print(f"   {url}  from {sources or 'nowhere'}")

    briefs = sorted(u for u in pages if u.startswith("/briefs/") and u != "/briefs/")
    print(f"deep pages: {len(briefs)}")
    for url in briefs:
        sources = sorted(inbound.get(url, set()))
        print(f"  {url:<34} inbound={len(sources)}")
        if args.sources:
            for src in sources:
                print(f"      from {src}")

    orphans = sorted(u for u in pages
                     if u != "/" and not inbound.get(u))
    if orphans:
        print(f"pages with no inbound link: {len(orphans)}")
        for url in orphans[:20]:
            print("  ", url)

    ok = not missing and not starved
    print("RESULT:", "ok" if ok else "problems found")
    if args.fail_on_orphans and not ok:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
