"""Tests for the post-deploy Cloudflare cache purge (scripts/purge_cache.py)."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("purge_cache", ROOT / "scripts" / "purge_cache.py")
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


class FakeResponse:
    def __init__(self, status=200, payload=None):
        self.status_code = status
        self._payload = payload if payload is not None else {"success": True}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeClient:
    def __init__(self, zones=None, get_status=200, post_status=200,
                 post_payload=None, get_exc=None, post_exc=None):
        self.zones = zones if zones is not None else []
        self.get_status = get_status
        self.post_status = post_status
        self.post_payload = post_payload
        self.get_exc = get_exc
        self.post_exc = post_exc
        self.calls: list[tuple] = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def get(self, url, params=None):
        self.calls.append(("get", url))
        if self.get_exc:
            raise self.get_exc
        return FakeResponse(self.get_status, {"success": True, "result": self.zones})

    def post(self, url, json=None):
        self.calls.append(("post", url, json))
        if self.post_exc:
            raise self.post_exc
        return FakeResponse(self.post_status, self.post_payload)


def run_main(client, **env):
    """Run main() with a controlled environment, capture output."""
    buf = io.StringIO()
    with patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(buf):
        code = mod.main(client_factory=lambda **_kw: client)
    return code, buf.getvalue()


class PickZoneTests(unittest.TestCase):
    def test_most_specific_zone_wins(self):
        zones = [
            {"id": "Z-example", "name": "example.com"},
            {"id": "Z-parent", "name": "ccwu.cc"},
            {"id": "Z-other", "name": "other.ccwu.cc"},
        ]
        # 'other.ccwu.cc' is not a suffix of the host, so ccwu.cc wins
        self.assertEqual(mod.pick_zone_id("https://sift.ccwu.cc/", zones), "Z-parent")

    def test_exact_host_match(self):
        zones = [{"id": "Z1", "name": "sift.ccwu.cc"}, {"id": "Z2", "name": "ccwu.cc"}]
        self.assertEqual(mod.pick_zone_id("https://sift.ccwu.cc", zones), "Z1")

    def test_no_match_returns_none(self):
        self.assertIsNone(mod.pick_zone_id("https://sift.ccwu.cc", [{"id": "Z", "name": "elsewhere.com"}]))

    def test_blank_and_empty_rows_are_ignored(self):
        zones = [{}, {"id": "", "name": "ccwu.cc"}, {"name": "ccwu.cc"}, {"id": "Z", "name": "CCWU.CC"}]
        self.assertEqual(mod.pick_zone_id("https://sift.ccwu.cc", zones), "Z")


class MainTests(unittest.TestCase):
    def test_missing_token_warns_and_exits_zero(self):
        client = FakeClient()
        code, out = run_main(client)
        self.assertEqual(code, 0)
        self.assertIn("::warning::", out)
        self.assertIn("CLOUDFLARE_API_TOKEN 未配置", out)
        self.assertEqual(client.calls, [])

    def test_explicit_zone_purges_without_discovery(self):
        client = FakeClient()
        code, out = run_main(client, CF_API_TOKEN="tok", CF_ZONE_ID="ZONE123456")
        self.assertEqual(code, 0)
        self.assertIn("CDN 缓存已清除", out)
        self.assertNotIn("::warning::", out)
        self.assertEqual([c[0] for c in client.calls], ["post"])
        self.assertEqual(client.calls[0][1], f"{mod.API_ROOT}/zones/ZONE123456/purge_cache")
        self.assertEqual(client.calls[0][2], {"purge_everything": True})

    def test_auto_discovery_then_purge(self):
        zone = "f9150874a1b2c3d4e5f60718293a4b5c6d"
        client = FakeClient(zones=[{"id": zone, "name": "ccwu.cc"}])
        code, out = run_main(client, CF_API_TOKEN="tok", SITE_URL="https://sift.ccwu.cc")
        self.assertEqual(code, 0)
        self.assertIn("自动发现 Zone ID", out)
        self.assertIn(zone, out)  # full ID, so it can be copied into a secret
        self.assertIn("CDN 缓存已清除", out)
        self.assertEqual([c[0] for c in client.calls], ["get", "post"])
        self.assertTrue(client.calls[1][1].endswith(f"/zones/{zone}/purge_cache"))

    def test_permission_error_on_discovery_warns_but_does_not_block(self):
        client = FakeClient(get_status=403)
        code, out = run_main(client, CF_API_TOKEN="tok", SITE_URL="https://sift.ccwu.cc")
        self.assertEqual(code, 0)
        self.assertIn("::warning::", out)
        self.assertIn("Zone:Read", out)
        self.assertEqual([c[0] for c in client.calls], ["get"])

    def test_purge_403_gives_actionable_hint(self):
        client = FakeClient(
            post_status=403,
            post_payload={"success": False, "errors": [{"message": "Invalid Authorization"}]},
        )
        code, out = run_main(client, CF_API_TOKEN="tok", CF_ZONE_ID="ZONE")
        self.assertEqual(code, 0)
        self.assertIn("::warning::", out)
        self.assertIn("Cache Purge 权限", out)
        self.assertIn("Invalid Authorization", out)

    def test_purge_401_also_explains_the_permission_fix(self):
        client = FakeClient(
            post_status=401,
            post_payload={"success": False, "errors": [{"message": "Authentication error"}]},
        )
        code, out = run_main(client, CF_API_TOKEN="tok", CF_ZONE_ID="ZONE")
        self.assertEqual(code, 0)
        self.assertIn("::warning::", out)
        self.assertIn("API Tokens", out)
        self.assertIn("Zone > Cache Purge", out)

    def test_no_zone_found_skips_purge(self):
        client = FakeClient(zones=[])
        code, out = run_main(client, CF_API_TOKEN="tok", SITE_URL="https://sift.ccwu.cc")
        self.assertEqual(code, 0)
        self.assertIn("CLOUDFLARE_ZONE_ID", out)
        self.assertEqual([c[0] for c in client.calls], ["get"])

    def test_network_error_is_non_fatal(self):
        client = FakeClient(get_exc=OSError("connection reset"))
        code, out = run_main(client, CF_API_TOKEN="tok", SITE_URL="https://sift.ccwu.cc")
        self.assertEqual(code, 0)
        self.assertIn("::warning::", out)
        self.assertIn("connection reset", out)

    def test_token_is_never_printed(self):
        client = FakeClient()
        _code, out = run_main(client, CF_API_TOKEN="super-secret-token", CF_ZONE_ID="ZONE")
        self.assertNotIn("super-secret-token", out)


if __name__ == "__main__":
    unittest.main()
