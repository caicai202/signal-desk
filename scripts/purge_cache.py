#!/usr/bin/env python3
"""Purge the Cloudflare edge cache right after a Cloudflare Pages deploy.

Why this exists
---------------
A Pages deploy swaps the files behind the production alias, but responses
already cached at the edge for URLs that no longer exist (removed junk entity
pages, the pre-normalisation sitemap.xml) keep being served until their
7-day ``s-maxage`` expires. Visitors and crawlers can therefore see a stale
build even though the deployment itself is correct. Purging the zone after
deploy makes the new build the one everyone actually gets.

Deliberately non-fatal: a missing token, a token without the Cache Purge
permission, an undiscoverable zone or a network error emits a GitHub Actions
warning and exits 0. A permissions problem must never block a deploy.

Environment
-----------
  CF_API_TOKEN  required  secrets.CLOUDFLARE_API_TOKEN
  CF_ZONE_ID    optional  secrets.CLOUDFLARE_ZONE_ID (recommended: avoids
                          needing Zone:Read just for discovery)
  SITE_URL      optional  canonical host, used to auto-discover the zone

API token needs ``Zone > Cache Purge``; discovery additionally needs
``Zone > Zone > Read``. A Pages-only deployment token usually has neither,
so setting CLOUDFLARE_ZONE_ID and granting Cache Purge is the reliable setup.
"""

from __future__ import annotations

import os
from urllib.parse import urlparse

import httpx

API_ROOT = "https://api.cloudflare.com/client/v4"


def warn(message: str) -> None:
    """A GitHub Actions annotation that is visible but does not fail the job."""
    print(f"::warning::{message}", flush=True)


def _errors(payload: dict) -> str:
    items = payload.get("errors") or []
    return "; ".join(str(e.get("message", e)) for e in items) or "unknown error"


def pick_zone_id(site_url: str, zones: list[dict]) -> str | None:
    """Most specific zone whose name is the site host or a suffix of it."""
    host = (urlparse(site_url).hostname or "").lower().rstrip(".")
    if not host:
        return None
    best: tuple[int, str] | None = None
    for zone in zones:
        name = (zone.get("name") or "").lower().rstrip(".")
        zid = zone.get("id")
        if not name or not zid:
            continue
        if host == name or host.endswith("." + name):
            if best is None or len(name) > best[0]:
                best = (len(name), zid)
    return best[1] if best else None


def discover_zone(client: httpx.Client, site_url: str) -> str | None:
    response = client.get(f"{API_ROOT}/zones", params={"per_page": 50})
    if response.status_code in (401, 403):
        raise PermissionError(
            f"HTTP {response.status_code}: token cannot list zones "
            "(needs Zone:Read — or set CLOUDFLARE_ZONE_ID to skip discovery)"
        )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("success"):
        raise RuntimeError(f"zones API 返回失败: {_errors(payload)}")
    return pick_zone_id(site_url, payload.get("result") or [])


def purge_zone(client: httpx.Client, zone_id: str) -> tuple[bool, int, str]:
    """Return (ok, http_status, error_detail)."""
    response = client.post(
        f"{API_ROOT}/zones/{zone_id}/purge_cache",
        json={"purge_everything": True},
    )
    try:
        payload = response.json()
    except Exception:
        payload = {}
    if response.status_code == 200 and payload.get("success"):
        return True, response.status_code, ""
    return False, response.status_code, _errors(payload) or f"HTTP {response.status_code}"


def main(client_factory=None) -> int:
    """Always returns 0 — cache purging is best-effort, never a deploy gate."""
    factory = client_factory or httpx.Client
    token = os.environ.get("CF_API_TOKEN", "").strip()
    if not token:
        warn("CLOUDFLARE_API_TOKEN 未配置，跳过 CDN 清缓存")
        return 0

    zone_id = os.environ.get("CF_ZONE_ID", "").strip()
    site_url = os.environ.get("SITE_URL", "https://sift.ccwu.cc").strip()
    headers = {"Authorization": f"Bearer {token}"}

    try:
        with factory(timeout=20.0, headers=headers) as client:
            if not zone_id:
                zone_id = discover_zone(client, site_url) or ""
                if zone_id:
                    # A Zone ID is a public identifier, not a credential —
                    # print it in full so it can be copied into the
                    # CLOUDFLARE_ZONE_ID secret without another API call.
                    print(
                        f"自动发现 Zone ID：{zone_id}（SITE_URL={site_url}）",
                        flush=True,
                    )
            if not zone_id:
                warn(
                    "无法确定 Zone ID：请在仓库 secrets 添加 CLOUDFLARE_ZONE_ID"
                    "（Cloudflare 域名概览页右侧可查）；本次跳过清缓存"
                )
                return 0
            ok, status, detail = purge_zone(client, zone_id)
    except Exception as exc:
        warn(f"清缓存失败（不阻断部署）：{type(exc).__name__}: {exc}")
        return 0

    if ok:
        print(f"CDN 缓存已清除：zone {zone_id} purge_everything=true", flush=True)
    else:
        hint = ""
        if status in (401, 403):
            # Cloudflare answers 401 "Authentication error" when an API token
            # lacks the permission for an endpoint, not just when the token
            # itself is bogus. Give the exact console path to fix it.
            hint = (
                " — API Token 缺少 Zone > Cache Purge 权限："
                "Cloudflare 控制台 → My Profile → API Tokens → 编辑该 token → "
                "Permissions 增加 Zone / Cache Purge / Purge，"
                "Zone Resources 勾选该域名；token 值不变，无需改 GitHub secret"
            )
        warn(f"Cloudflare 拒绝清缓存（HTTP {status}）：{detail}{hint}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
