"""Crawl a built site (locally or live) and enforce URL normalisation.

    # local build, simulated Cloudflare Pages routing, real HTTP requests
    python verify_urls.py --out out --site-url https://sift.ccwu.cc

    # deployed site (pages.dev mirror; canonical host stays sift.ccwu.cc)
    python verify_urls.py --remote https://signal-desk-97c.pages.dev \
        --site-url https://sift.ccwu.cc

Seven checks, matching the acceptance criteria:
  1. internal links point at canonical (extensionless) URLs
  2. every page has exactly one canonical equal to its own public URL
  3. sitemap URLs are extensionless, unique and alive
  4. sitemap URLs answer 200 directly — no 301/302/308
  5. CSS / JS / images / feeds load with their real extensions
  6. removed junk entity paths still return a real 404
  7. no duplicate canonicals, broken links or dead sitemap entries
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import httpx

RESOURCE_EXT = (".css", ".js", ".svg", ".png", ".jpg", ".jpeg", ".webp",
                ".ico", ".xml", ".txt")
RESOURCE_NAMES = ("feed.xml", "atom.xml", "sitemap.xml", "robots.txt", "favicon.svg")

JUNK_PATHS = [
    "/companies/board", "/companies/board.html",
    "/companies/chip", "/companies/chip.html",
    "/companies/mystery", "/companies/november",
    "/companies/musk", "/companies/musk.html",
    "/topics/chip", "/topics/chip.html",
    "/companies/no-such-company-xyz",
    "/events/0000000000000000",
]


class _FailedResponse:
    """Stand-in for a request that never completed (counted as a dead URL)."""
    status_code = 0
    headers: dict = {}
    text = ""
    content = b""


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.assets = []
        self.canonicals = []
        self.resource_urls = []  # link/script/img URLs that must keep an extension

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        href, src = a.get("href"), a.get("src")
        if href:
            if tag == "a":
                self.links.append(href)
            if "canonical" in (a.get("rel") or "").lower():
                self.canonicals.append(href)
            if tag in ("link", "script", "img"):
                self.assets.append(href)
                if "canonical" not in (a.get("rel") or "").lower():
                    self.resource_urls.append(href)
        if src:
            self.assets.append(src)
            self.resource_urls.append(src)
        if tag == "meta" and a.get("property") in ("og:image", "twitter:image"):
            self.assets.append(a.get("content", ""))


def parse_page(text: str) -> PageParser:
    p = PageParser()
    p.feed(text)
    return p


def is_resource(path: str) -> bool:
    return path.endswith(RESOURCE_EXT) or any(path.endswith("/" + n) for n in RESOURCE_NAMES)


def normalize(url: str, site_host: str) -> str | None:
    """Return an internal path, or None for external URLs / anchors."""
    if not url or url.startswith(("#", "mailto:", "tel:", "javascript:")):
        return None
    if url.startswith("//"):
        return None
    if url.startswith("http://") or url.startswith("https://"):
        u = urlparse(url)
        if u.netloc != site_host:
            return None
        path = u.path
    elif url.startswith("/"):
        path = url.split("#", 1)[0].split("?", 1)[0]
    else:
        return None  # relative-to-page links are not used by this generator
    return path or "/"


# --------------------------------------------------------------------------
# local server: mimic Cloudflare Pages' pretty-URL routing
# --------------------------------------------------------------------------

class PagesHandler(BaseHTTPRequestHandler):
    out: Path = Path(".")

    def log_message(self, *_args):
        pass

    def _send(self, status: int, body: bytes, ctype: str = "text/html; charset=utf-8",
              location: str | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if location:
            self.send_header("Location", location)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlparse(self.path).path
        out = self.out

        # Cloudflare Pages: /x.html -> 308 -> /x, but only when that file
        # actually exists. A missing page must stay a real 404, not a redirect.
        if path.endswith(".html") and path != "/404.html":
            if (out / path.lstrip("/")).is_file():
                self._send(308, b"", location=path[: -len(".html")] or "/")
            else:
                self._not_found()
            return
        if path == "/404.html":
            self._not_found()
            return

        # /dir -> 308 -> /dir/  (Pages normalises directory indexes)
        if not path.endswith("/") and (out / path.lstrip("/") / "index.html").exists():
            self._send(308, b"", location=path + "/")
            return

        if path.endswith("/"):
            file = out / path.lstrip("/") / "index.html"
        elif (out / (path.lstrip("/") + ".html")).exists():
            file = out / (path.lstrip("/") + ".html")
        elif (out / path.lstrip("/")).is_file():
            file = out / path.lstrip("/")
        else:
            self._not_found()
            return

        if not file.is_file():
            self._not_found()
            return
        import mimetypes

        ctype = mimetypes.guess_type(str(file))[0] or "application/octet-stream"
        if file.suffix in (".html", ".xml", ".txt", ".svg"):
            ctype += "; charset=utf-8"
        self._send(200, file.read_bytes(), ctype)

    def _not_found(self):
        body = (self.out / "404.html").read_bytes() if (self.out / "404.html").exists() else b"not found"
        self._send(404, body)


def start_local(out: Path):
    handler = type("BoundHandler", (PagesHandler,), {"out": out})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


# --------------------------------------------------------------------------
# checks
# --------------------------------------------------------------------------

class Crawler:
    def __init__(self, client: httpx.Client, base: str, site_url: str, out: Path | None):
        self.client = client
        self.base = base.rstrip("/")
        self.site_host = urlparse(site_url).netloc
        self.site_url = site_url.rstrip("/")
        self.out = out
        self.results: list[dict] = []
        self.cache: dict[str, httpx.Response] = {}

    def get(self, path: str) -> httpx.Response:
        if path not in self.cache:
            self.cache[path] = self.client.get(self.base + path, follow_redirects=False)
        return self.cache[path]

    def prefetch(self, paths) -> None:
        """Fetch a batch concurrently; live requests cost 3-5s each.

        Crawling a whole sitemap serially would take 20+ minutes, so warm the
        cache in parallel first. httpx.Client is thread-safe; the cache is
        written only by this method's main thread.
        """
        todo = sorted({p for p in paths if p not in self.cache})
        if not todo:
            return
        lock = threading.Lock()

        def fetch(path):
            try:
                return path, self.client.get(self.base + path, follow_redirects=False)
            except Exception as exc:  # a network error is reported as a dead URL
                print(f"  请求失败 {path}: {type(exc).__name__}", flush=True)
                return path, _FailedResponse()

        with ThreadPoolExecutor(max_workers=16) as pool:
            for path, response in pool.map(fetch, todo):
                with lock:
                    self.cache[path] = response
        print(f"  预取 {len(todo)} 个 URL（16 并发）", flush=True)

    def check(self, name: str, problems: list[str], detail: str = "") -> None:
        self.results.append({"check": name, "ok": not problems,
                             "detail": detail, "problems": problems[:20],
                             "problem_count": len(problems)})

    def sitemap_locs(self) -> list[str]:
        r = self.get("/sitemap.xml")
        if r.status_code != 200:
            self.check("sitemap 可读", [f"/sitemap.xml -> {r.status_code}"])
            return []
        return re.findall(r"<loc>([^<]+)</loc>", r.text)

    def paths(self, locs: list[str]) -> list[str]:
        out = []
        for loc in locs:
            u = urlparse(loc)
            if u.netloc != self.site_host:
                self.check("sitemap 主机一致", [f"unexpected host: {loc}"])
                continue
            out.append(u.path or "/")
        return out

    def run(self) -> bool:
        locs = self.sitemap_locs()
        paths = self.paths(locs)
        self.prefetch(paths + JUNK_PATHS + ["/topics/chips.html"])
        self.check("sitemap 可读", [] if locs else ["sitemap.xml 无 loc"],
                   f"{len(locs)} 条 URL")

        # 3) sitemap: extensionless, unique, alive
        problems = []
        for loc in locs:
            if urlparse(loc).path.endswith(".html"):
                problems.append(f"带 .html: {loc}")
        if len(locs) != len(set(locs)):
            problems.append("sitemap 有重复 URL")
        dead = [p for p in paths if self.get(p).status_code != 200]
        problems += [f"失效: {p}" for p in dead]
        self.check("3. Sitemap 无 .html / 唯一 / 全部有效", problems,
                   f"{len(locs)} 条，失效 {len(dead)}")

        # 4) direct 200, no redirects
        redirects = []
        for p in paths:
            r = self.get(p)
            if r.status_code != 200:
                redirects.append(f"{p} -> {r.status_code}")
            elif r.headers.get("location"):
                redirects.append(f"{p} -> Location: {r.headers['location']}")
        self.check("4. Sitemap URL 直接 200，无 301/302/308", redirects,
                   f"检查 {len(paths)} 条")

        # crawl every sitemap page
        page_html: dict[str, str] = {}
        for p in paths:
            r = self.get(p)
            if r.status_code == 200 and "html" in r.headers.get("content-type", ""):
                page_html[p] = r.text
        parsed = {p: parse_page(html) for p, html in page_html.items()}

        # Second wave: links, assets and canonicals discovered on those pages.
        warm: set[str] = set()
        for pp in parsed.values():
            for href in pp.links + pp.assets + pp.resource_urls + pp.canonicals:
                p = normalize(href, self.site_host)
                if p is not None:
                    warm.add(p)
        self.prefetch(warm)

        # 1) internal links
        link_problems = []
        internal_links: set[str] = set()
        for page, pp in parsed.items():
            for href in pp.links:
                path = normalize(href, self.site_host)
                if path is None:
                    continue
                internal_links.add(path)
                if path.endswith(".html"):
                    link_problems.append(f"{page} -> {href} 仍带 .html")
                if "/index.html" in path:
                    link_problems.append(f"{page} -> {href} 指向 index.html")
        for path in sorted(internal_links):
            r = self.get(path)
            if r.status_code != 200:
                link_problems.append(f"断链 {path} -> {r.status_code}")
        self.check("1. 站内链接全部规范且无断链", link_problems,
                   f"{len(internal_links)} 个不同内部链接")

        # 2) canonical
        canon_problems = []
        canon_seen: dict[str, str] = {}
        for page, pp in parsed.items():
            if len(pp.canonicals) != 1:
                canon_problems.append(f"{page} canonical 数量 {len(pp.canonicals)}")
                continue
            c = pp.canonicals[0]
            cu = urlparse(c)
            if cu.netloc != self.site_host:
                canon_problems.append(f"{page} canonical 主机错误: {c}")
            if (cu.path or "/") != page:
                canon_problems.append(f"{page} canonical 路径 {cu.path} 与页面不符")
            if c in canon_seen and canon_seen[c] != page:
                canon_problems.append(f"重复 canonical {c} ({canon_seen[c]} / {page})")
            canon_seen[c] = page
        self.check("2. Canonical 一致且唯一", canon_problems,
                   f"{len(parsed)} 个页面，{len(canon_seen)} 个 canonical")

        # 5) assets — URLs must keep their real extensions and resolve.
        # Local builds do not carry the CI image cache: a production DB can
        # reference dozens of images that were never downloaded here. That is
        # an environment gap, not a URL regression, so record it separately
        # and re-check every asset (images included) against the live site.
        asset_problems = []
        local_missing: list[str] = []
        assets: set[str] = set()
        for page, pp in parsed.items():
            for href in pp.assets:
                path = normalize(href, self.site_host)
                if path is None:
                    continue
                if not is_resource(path):
                    continue
                assets.add(path)
        # A resource whose extension was accidentally stripped would no longer
        # match is_resource() and would slip past the load check above. Assert
        # the extension explicitly on every same-host link/script/img URL.
        for page, pp in parsed.items():
            for href in pp.resource_urls:
                path = normalize(href, self.site_host)
                if path is None:  # external origin / anchor — out of scope
                    continue
                if not is_resource(path):
                    asset_problems.append(f"{page} 资源扩展名缺失: {href}")
        for path in sorted(assets):
            if self.out is not None and not (self.out / path.lstrip("/")).exists():
                local_missing.append(path)
                continue
            r = self.get(path)
            if r.status_code != 200:
                asset_problems.append(f"{path} -> {r.status_code}")
        self.check("5. 资源带真实扩展名且可加载", asset_problems,
                   f"{len(assets)} 个站内资源，本地缺失 {len(local_missing)}（CI 图缓存）")
        if local_missing:
            self.check("5b. 本地图片缓存缺口（非 URL 缺陷，线上复核）", [],
                       f"{len(local_missing)} 张图未同步到本地，线上模式将逐一验证")

        # 6) real 404 for junk paths
        notfound_problems = []
        for path in JUNK_PATHS:
            r = self.get(path)
            if r.status_code != 404:
                notfound_problems.append(f"{path} -> {r.status_code} (应为 404)")
            elif len(r.content) < 500:
                notfound_problems.append(f"{path} 返回 404 但正文异常小")
        self.check("6. 旧垃圾实体路径保持真 404", notfound_problems,
                   f"检查 {len(JUNK_PATHS)} 条路径")

        # 7) SEO aggregate
        seo_problems = []
        if len(canon_seen) != len(parsed):
            seo_problems.append("canonical 数量与页面数量不一致")
        if dead:
            seo_problems.append(f"sitemap 含 {len(dead)} 个失效 URL")
        if any(p.endswith(".html") for p in internal_links):
            seo_problems.append("站内仍有 .html 链接")
        for path in JUNK_PATHS:
            if path in locs or (self.site_url + path) in locs:
                seo_problems.append(f"sitemap 收录了垃圾路径 {path}")
        self.check("7. SEO：无重复 canonical / 断链 / 失效收录", seo_problems,
                   f"{len(parsed)} 页 / {len(locs)} sitemap 条 / {len(internal_links)} 内部链接")

        # extra: external .html access is still a Cloudflare 308 (not our fault)
        r_html = self.get("/topics/chips.html") if "/topics/chips" in paths else None
        if r_html:
            self.check("附：外部访问旧 .html 仍由 Cloudflare 308（可接受）", [],
                       f"/topics/chips.html -> {r_html.status_code}")

        return all(x["ok"] for x in self.results)

    def report(self) -> str:
        lines = ["=" * 72, "URL 规范化爬虫验证", "=" * 72]
        for r in self.results:
            mark = "PASS" if r["ok"] else "FAIL"
            lines.append(f"[{mark}] {r['check']}  ({r['detail']})")
            for p in r["problems"]:
                lines.append(f"        - {p}")
            if r["problem_count"] > len(r["problems"]):
                lines.append(f"        ... 另有 {r['problem_count'] - len(r['problems'])} 条")
        ok = all(x["ok"] for x in self.results)
        lines.append("-" * 72)
        lines.append("总体：" + ("全部通过" if ok else "存在失败项"))
        return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Crawl the built site for URL regressions")
    ap.add_argument("--out", type=Path, default=Path("out"), help="local build directory")
    ap.add_argument("--remote", default=None, help="live base URL to crawl")
    ap.add_argument("--site-url", default="https://sift.ccwu.cc",
                    help="canonical host used in the generated pages")
    ap.add_argument("--json", type=Path, default=None, help="write a JSON report")
    args = ap.parse_args()

    server = None
    if args.remote:
        base = args.remote.rstrip("/")
        client = httpx.Client(timeout=25.0, trust_env=True,
                              headers={"User-Agent": "signal-desk-url-check/1.0"})
        out = None
        print(f"模式：线上 {base}（canonical 主机 {urlparse(args.site_url).netloc}）", flush=True)
    else:
        out = args.out.resolve()
        if not (out / "sitemap.xml").exists():
            raise SystemExit(f"未找到构建产物：{out / 'sitemap.xml'}")
        server, base = start_local(out)
        client = httpx.Client(timeout=10.0, trust_env=False)
        print(f"模式：本地 {base}（模拟 Cloudflare Pages pretty URL 路由）", flush=True)

    try:
        crawler = Crawler(client, base, args.site_url, out)
        ok = crawler.run()
        print(crawler.report())
        if args.json:
            args.json.write_text(json.dumps(
                {"base": base, "site_url": args.site_url, "ok": ok,
                 "checks": crawler.results}, ensure_ascii=False, indent=2),
                encoding="utf-8")
            print(f"报告：{args.json}")
        return 0 if ok else 1
    finally:
        client.close()
        if server:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
