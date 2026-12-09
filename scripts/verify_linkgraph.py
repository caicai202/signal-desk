"""Walk the generated site and report who links to whom.

`tests/` proves the templates render; it cannot see the shape of the site that
comes out. Two failures only show up in the built directory:

  * a page that exists, is submitted in the sitemap, and nothing links to it;
  * a page that only reaches its neighbours through JavaScript.

Both are invisible to a render test and fatal to crawl discovery, so this
script reads `out/` the way a crawler would — plain `<a href>` only — and
reports, for every URL the sitemap submits, how many **distinct pages** link to
it and which ones.

Internal vs external is decided by origin — scheme plus host plus effective
port — never by hostname alone: `http://sift.ccwu.cc/` is a different origin
from `https://sift.ccwu.cc/`, and `https://sift.ccwu.cc:8080/` is a different
origin from both. Everything else absolute is dropped rather than mapped onto a
same-named local file.

    python scripts/verify_linkgraph.py --out out
    python scripts/verify_linkgraph.py --out out --sources
    python scripts/verify_linkgraph.py --out out --min-inbound 2 --fail-on-orphans

Note for preview builds: `--site-url` defaults to `$SITE_URL`, which is the
canonical `https://sift.ccwu.cc`. A preview build served from `*.pages.dev`
while still being audited with that origin will report FOREIGN — that is the
audit saying "this output is not the canonical origin", not a link-graph
regression. Either audit it with no `--site-url` (and a single-origin sitemap)
or accept the FOREIGN lines as expected.
"""
from __future__ import annotations

import argparse
import os
import posixpath
import re
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote, urlsplit

HREF = re.compile(r'<a\b[^>]*?\bhref="([^"]+)"', re.I)
SCRIPT_BLOCK = re.compile(r"(?s)<(script|style)\b.*?</\1>")
DEFAULT_PORT = {"http": 80, "https": 443}
ORIGINS_NONE: frozenset = frozenset()  # no site origin known: absolute links are foreign
Origin = tuple[str, str, int]


def pretty(rel: str) -> str:
    if rel == "index.html":
        return "/"
    if rel.endswith("/index.html"):
        return "/" + rel[: -len("index.html")]
    if rel.endswith(".html"):
        return "/" + rel[: -len(".html")]
    return "/" + rel


def origin(url: str) -> Origin | None:
    """`(scheme, host, effective_port)` for an absolute URL, or None if unusable.

    `parts.port` is the only correct way to read a port: it raises ValueError
    on `:abc`, so a malformed port can never quietly become "no port". An
    absolute URL with no authority (`https:foo`) is not an origin either.
    """
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORT or not parts.netloc:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        return None
    return (scheme, host, port if port is not None else DEFAULT_PORT[scheme])


def protocol_relative_origin(href: str, origins: frozenset[Origin]) -> Origin | None:
    """Origin of a `//host/path` link, borrowing the scheme from the site.

    A browser resolves `//sift.ccwu.cc/x` with the *current page's* scheme, and
    every page here is served from the one site origin, so trying that origin's
    scheme(s) is exactly what a crawler does. Host and port are still checked
    properly: `//evil.test/x` and `//sift.ccwu.cc:8080/x` stay foreign.
    """
    for scheme in sorted({s for s, _, _ in origins}):
        found = origin(f"{scheme}:{href}")
        if found in origins:
            return found
    return None


def resolve(href: str, base: str, origins: frozenset[Origin] = frozenset()) -> str | None:
    """The path a crawler would request, or None when it is not an internal page link."""
    href = href.strip()
    if not href:
        return None
    try:
        parts = urlsplit(href)
    except ValueError:
        return None  # unparsable (bad IPv6, stray bracket): treat as no link
    scheme = parts.scheme.lower()
    if scheme:
        # A scheme means it *is* absolute; if the origin is not ours — wrong
        # scheme, wrong port, off-site, or no authority at all — drop it.
        if origin(href) not in origins:
            return None
        path = parts.path or "/"
    elif href.startswith("//"):
        if protocol_relative_origin(href, origins) is None:
            return None
        path = parts.path or "/"
    else:
        path = parts.path
        if not path:
            return None  # pure fragment or query: no page implied
        if not path.startswith("/"):
            base_dir = base.rsplit("/", 1)[0] or ""
            path = f"{base_dir}/{path}"
    path = unquote(path)
    path = posixpath.normpath(path)  # collapses ./, ../, // and keeps it rooted
    if not path.startswith("/"):
        path = "/" + path
    return path


def url_to_key(out: Path, url: str) -> str | None:
    rel = url.lstrip("/").rstrip("/")
    candidates = [out / rel] if rel else [out / "index.html"]
    if rel:
        candidates += [out / rel / "index.html"]
        if not rel.endswith(".html"):
            candidates.append(out / (rel + ".html"))
    root = out.resolve()
    for candidate in candidates:
        if not candidate.is_file() or candidate.suffix != ".html":
            continue
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root):
            continue  # ../ escaped the build directory
        return pretty(str(resolved.relative_to(root)).replace("\\", "/"))
    return None


def site_origins(out: Path, extra: str | None = None) -> tuple[frozenset[Origin], list[str]]:
    """The origins this build is allowed to call its own, plus any complaints.

    The site has exactly one canonical origin (`https://sift.ccwu.cc`, from
    `config/site.yaml: url` / `SITE_URL`). When it is known, it is authoritative:
    the sitemap lists URLs, it does not get to widen what counts as internal.
    Without it we fall back to the sitemap only if every `<loc>` agrees on one
    origin — a sitemap naming two origins is a fault to report, not a licence to
    treat both as ours.
    """
    problems: list[str] = []
    if extra:
        found = origin(extra)
        if not found:
            return frozenset(), [f"--site-url {extra!r} is not a usable origin"]
        return frozenset({found}), problems

    locs, _ = read_sitemap(out)
    declared = {origin(loc) for loc in locs}
    declared.discard(None)
    if not declared:
        return frozenset(), problems
    if len(declared) > 1:
        listing = sorted(f"{s}://{h}:{p}" for s, h, p in declared)
        problems.append(
            "sitemap mixes several origins and no --site-url was given: "
            + ", ".join(listing)
        )
        return frozenset(), problems
    return frozenset(declared), problems


def local_tag(el) -> str:
    """Tag name without the `{namespace}` prefix — compared exactly, not by suffix."""
    tag = el.tag
    return tag.split("}", 1)[1] if isinstance(tag, str) and "}" in tag else str(tag)


def read_sitemap(out: Path) -> tuple[list[str], str | None]:
    """`<loc>` values, parsed as XML rather than grepped.

    Grepping would miss entity-encoded URLs (nothing escapes `&amp;` for us)
    and would report a malformed sitemap as an empty one rather than an error.
    The root element is checked too: well-formed XML that is a sitemap index, or
    a feed, is not a sitemap and must not be read as an empty one.
    """
    path = out / "sitemap.xml"
    if not path.exists():
        return [], "no sitemap.xml"
    try:
        tree = ET.parse(path)
    except ET.ParseError as exc:
        return [], f"sitemap.xml is not well-formed XML: {exc}"
    root = tree.getroot()
    if local_tag(root) != "urlset":
        return [], f"sitemap.xml root is <{local_tag(root)}>, expected <urlset>"
    locs = [el.text.strip() for el in root.iter()
            if local_tag(el) == "loc" and el.text and el.text.strip()]
    return locs, None


def canonical_path(loc: str) -> str:
    """One spelling per address, for duplicate detection.

    Dot segments collapse, percent-escapes decode, and a trailing slash is
    dropped — `Content-Type` aside, `/latest/` and `/latest` are the same page.
    Query and fragment are not part of a sitemap address, so they are dropped
    too; a sitemap that submits the same path with different queries is reported
    as a duplicate rather than counted as two URLs.
    """
    path = unquote(urlsplit(loc).path or "/")
    path = posixpath.normpath(path)
    if not path.startswith("/"):
        path = "/" + path
    return path.rstrip("/") or "/"


def build_graph(out: Path, origins: frozenset[Origin] = frozenset()):
    root = out.resolve()
    pages: dict[str, Path] = {}
    for path in out.rglob("*.html"):
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            continue  # a symlink pointing outside the build is not a page here
        pages[pretty(str(path.relative_to(out)).replace("\\", "/"))] = path
    inbound: dict[str, set[str]] = defaultdict(set)
    for url, path in pages.items():
        html = SCRIPT_BLOCK.sub(" ", path.read_text(encoding="utf-8", errors="ignore"))
        for href in HREF.findall(html):
            target = resolve(href, url, origins)
            if target is None:
                continue
            key = url_to_key(out, target)
            if key is None or key == url:  # dead link, or a page linking itself
                continue
            inbound[key].add(url)
    return pages, inbound


class SitemapReport(NamedTuple):
    duplicated: list[tuple[str, int]]
    invalid: list[str]
    foreign: list[str]
    missing: list[str]
    weak: list[tuple[str, list[str]]]
    error: str | None = None

    @property
    def ok(self) -> bool:
        return not (self.error or self.duplicated or self.invalid or self.foreign
                    or self.missing or self.weak)


def classify_sitemap(out: Path, origins: frozenset[Origin],
                     inbound: dict[str, set[str]], min_inbound: int = 1) -> SitemapReport:
    """Sort submitted URLs into DUPLICATE / INVALID / FOREIGN / MISSING / WEAK.

    Kept separate from `main` so the two rules can be tested together on one
    input: a sitemap that repeats an address *and* names a foreign origin must
    report both, and the foreign entry must not merge into the duplicate check
    or feed the graph.

    A sitemap that will not parse travels with the report. Dropping the error
    here would let a caller other than `main` read a broken sitemap as a clean,
    empty one — `ok` has to mean the same thing however this is called.
    """
    locs, error = read_sitemap(out)
    # Duplicates are addresses *on the same origin*: /latest on evil.example is
    # not a repeat of /latest here, it is a FOREIGN entry. Keying on the path
    # alone would have conflated the two and hidden the foreign fault.
    seen: dict[str, int] = defaultdict(int)
    labels: dict[str, str] = {}
    for loc in locs:
        found = origin(loc)
        if found is None:
            seen[loc] += 1
            labels[loc] = loc
            continue
        address = f"{found[0]}://{found[1]}:{found[2]}{canonical_path(loc)}"
        seen[address] += 1
        labels[address] = (canonical_path(loc) if not origins or found in origins else loc)

    duplicated = [(labels[addr], count) for addr, count in seen.items() if count > 1]
    invalid, foreign, missing, weak = [], [], [], []
    for loc in locs:
        found = origin(loc)
        if found is None:
            invalid.append(loc)
            continue
        if origins and found not in origins:
            # A sitemap entry on someone else's origin: the sitemap does not get
            # to widen what counts as ours, so this is a fault, not a URL.
            foreign.append(loc)
            continue
        path = canonical_path(loc)
        key = url_to_key(out, path)
        if key is None:
            missing.append(path)
            continue
        sources = sorted(inbound.get(key, set()))
        if len(sources) < min_inbound:
            weak.append((path, sources))
    return SitemapReport(duplicated, invalid, foreign, missing, weak, error)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="out")
    ap.add_argument("--site-url", default=os.environ.get("SITE_URL") or None,
                    help="the site's one canonical origin; authoritative when given "
                         "(default: $SITE_URL, else inferred if the sitemap agrees on one)")
    ap.add_argument("--sources", action="store_true",
                    help="print the linking pages for every submitted URL")
    ap.add_argument("--min-inbound", type=int, default=1,
                    help="inbound pages required before a URL is called healthy")
    ap.add_argument("--fail-on-orphans", action="store_true")
    args = ap.parse_args()
    out = Path(args.out)
    print(f"out: {out}")

    origins, origin_problems = site_origins(out, args.site_url)
    print("site origins:", sorted(f"{s}://{h}:{p}" for s, h, p in origins) or "(none)")
    for problem in origin_problems:
        print("ORIGIN PROBLEM:", problem)

    locs, _ = read_sitemap(out)
    pages, inbound = build_graph(out, origins)
    print(f"pages: {len(pages)}")
    print(f"sitemap urls: {len(locs)}")

    report = classify_sitemap(out, origins, inbound, args.min_inbound)
    if report.error:
        print("SITEMAP PROBLEM:", report.error)
    if args.sources:
        for loc in locs:
            if origin(loc) is None or (origins and origin(loc) not in origins):
                continue
            path = canonical_path(loc)
            key = url_to_key(out, path)
            if key is None:
                continue
            sources = sorted(inbound.get(key, set()))
            print(f"  {path:<30} inbound={len(sources)}")
            for src in sources:
                print(f"      from {src}")

    if report.duplicated:
        print(f"DUPLICATE ({len(report.duplicated)}):")
        for url, count in report.duplicated:
            print(f"   {url}  submitted {count}x")
    if report.invalid:
        print(f"INVALID ({len(report.invalid)}):")
        for loc in report.invalid:
            print("  ", loc)
    if report.foreign:
        print(f"FOREIGN ({len(report.foreign)}): <loc> outside the site origin")
        for loc in report.foreign:
            print("  ", loc)
    if report.missing:
        print(f"MISSING ({len(report.missing)}):")
        for path in report.missing:
            print("  ", path)
    if report.weak:
        print(f"WEAK (< {args.min_inbound} distinct inbound pages):")
        for path, sources in report.weak:
            print(f"   {path}  from {sources or 'nowhere'}")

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

    ok = not origin_problems and report.ok
    print("RESULT:", "ok" if ok else "problems found")
    if args.fail_on_orphans and not ok:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
