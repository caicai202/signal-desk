"""Unit tests for the link-graph resolver.

The audit exists to make a negative claim ("nothing important is unreachable"),
so the resolver has to be conservative: when in doubt it must drop a link, not
invent one. These cases pin that down — internal is decided by origin (scheme +
host + effective port), the same page reached by five spellings counts once, and
an off-site absolute URL is never credited to a same-named local file.
"""
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.verify_linkgraph import (  # noqa: E402
    ORIGINS_NONE, build_graph, canonical_path, classify_sitemap, origin,
    read_sitemap, resolve, site_origins, url_to_key,
)

# the site under audit: https on the default port
ORIGINS = frozenset({("https", "sift.ccwu.cc", 443)})
BOTH = frozenset({("https", "sift.ccwu.cc", 443), ("http", "sift.ccwu.cc", 80)})


class TestOrigin(unittest.TestCase):
    def test_default_ports_are_filled_in(self):
        self.assertEqual(origin("https://sift.ccwu.cc/x"), ("https", "sift.ccwu.cc", 443))
        self.assertEqual(origin("http://sift.ccwu.cc/x"), ("http", "sift.ccwu.cc", 80))

    def test_explicit_default_port_is_the_same_origin(self):
        self.assertEqual(origin("https://sift.ccwu.cc:443/x"), origin("https://sift.ccwu.cc/x"))

    def test_scheme_and_port_are_part_of_the_origin(self):
        # each of these is a *different* origin from https://host:443
        for url in ("http://sift.ccwu.cc/",          # wrong scheme, port 80
                    "http://sift.ccwu.cc:443/",      # http on https' port
                    "https://sift.ccwu.cc:80/",      # https on http's port
                    "https://sift.ccwu.cc:8080/"):
            self.assertNotEqual(origin(url), origin("https://sift.ccwu.cc/"), url)

    def test_uppercase_and_trailing_dot_are_normalised(self):
        self.assertEqual(origin("HTTPS://SIFT.CCWu.CC./x"), ("https", "sift.ccwu.cc", 443))

    def test_userinfo_is_not_the_host(self):
        self.assertEqual(origin("https://a:b@sift.ccwu.cc/x"), ("https", "sift.ccwu.cc", 443))
        self.assertEqual(origin("https://sift.ccwu.cc@evil.test/x")[1], "evil.test")

    def test_invalid_port_is_rejected(self):
        self.assertIsNone(origin("https://sift.ccwu.cc:abc/x"))
        self.assertIsNone(origin("https://sift.ccwu.cc:99999/x"))

    def test_no_authority_is_rejected(self):
        self.assertIsNone(origin("https:foo"))
        self.assertIsNone(origin("http:/briefs/nvidia"))

    def test_non_http_schemes_are_rejected(self):
        for url in ("ftp://sift.ccwu.cc/x", "mailto:a@b.c", "javascript:void(0)"):
            self.assertIsNone(origin(url), url)


class TestResolve(unittest.TestCase):
    def test_root_relative_is_kept(self):
        self.assertEqual(resolve("/briefs/nvidia", "/", ORIGINS), "/briefs/nvidia")

    def test_query_and_fragment_are_stripped(self):
        self.assertEqual(resolve("/briefs/nvidia?utm=x", "/", ORIGINS), "/briefs/nvidia")
        self.assertEqual(resolve("/briefs/nvidia#sources", "/", ORIGINS), "/briefs/nvidia")

    def test_pure_fragment_or_query_links_no_page(self):
        self.assertIsNone(resolve("#top", "/briefs/nvidia", ORIGINS))
        self.assertIsNone(resolve("?page=2", "/latest/", ORIGINS))

    def test_relative_link_resolves_against_the_page_directory(self):
        self.assertEqual(resolve("openai", "/companies/nvidia", ORIGINS), "/companies/openai")

    def test_parent_relative_link_is_collapsed(self):
        self.assertEqual(resolve("../briefs/nvidia", "/companies/nvidia", ORIGINS),
                         "/briefs/nvidia")

    def test_escaping_the_root_stays_rooted(self):
        self.assertEqual(resolve("../../briefs/x", "/a/b", ORIGINS), "/briefs/x")

    def test_percent_encoding_is_decoded(self):
        self.assertEqual(resolve("/people/dario%2Damodei", "/", ORIGINS),
                         "/people/dario-amodei")

    def test_same_origin_absolute_is_kept(self):
        self.assertEqual(resolve("https://sift.ccwu.cc/briefs/nvidia", "/", ORIGINS),
                         "/briefs/nvidia")

    def test_absolute_links_are_inert_without_known_origins(self):
        self.assertIsNone(resolve("https://sift.ccwu.cc/briefs/nvidia", "/", ORIGINS_NONE))

    def test_scheme_must_match_the_site_origin(self):
        # the site is https-only: an http link to the same host is not internal
        self.assertIsNone(resolve("http://sift.ccwu.cc/briefs/nvidia", "/", ORIGINS))
        self.assertEqual(resolve("http://sift.ccwu.cc:80/briefs/nvidia", "/", BOTH),
                         "/briefs/nvidia")

    def test_offsite_absolute_is_dropped(self):
        self.assertIsNone(resolve("https://example.com/briefs/nvidia", "/", ORIGINS))
        self.assertIsNone(resolve("//cdn.example.com/x", "/", ORIGINS))


class TestProtocolRelative(unittest.TestCase):
    """`//host/path` inherits the page's scheme, so it is resolvable — and only
    internal when host and port are the site's own."""

    def test_same_origin_protocol_relative_is_kept(self):
        self.assertEqual(resolve("//sift.ccwu.cc/briefs/nvidia", "/", ORIGINS),
                         "/briefs/nvidia")

    def test_foreign_host_protocol_relative_is_dropped(self):
        self.assertIsNone(resolve("//evil.test/briefs/nvidia", "/", ORIGINS))

    def test_non_default_port_protocol_relative_is_dropped(self):
        self.assertIsNone(resolve("//sift.ccwu.cc:8080/briefs/nvidia", "/", ORIGINS))

    def test_protocol_relative_is_inert_without_known_origins(self):
        self.assertIsNone(resolve("//sift.ccwu.cc/briefs/nvidia", "/", ORIGINS_NONE))

    def test_lookalike_hosts_do_not_match(self):
        for href in ("https://sift.ccwu.cc.evil.test/briefs/nvidia",
                     "https://evil.test/sift.ccwu.cc/briefs/nvidia"):
            self.assertIsNone(resolve(href, "/", ORIGINS), href)

    def test_invalid_port_link_is_dropped_not_credited(self):
        self.assertIsNone(resolve("https://sift.ccwu.cc:abc/briefs/nvidia", "/", ORIGINS))

    def test_scheme_without_authority_is_dropped(self):
        self.assertIsNone(resolve("https:foo", "/briefs/nvidia", ORIGINS))
        self.assertIsNone(resolve("http:/briefs/nvidia", "/briefs/nvidia", ORIGINS))

    def test_non_http_schemes_are_dropped(self):
        for href in ("mailto:a@b.c", "javascript:void(0)", "tel:+1", "data:text/html,x"):
            self.assertIsNone(resolve(href, "/", ORIGINS), href)

    def test_unparsable_url_is_dropped(self):
        self.assertIsNone(resolve("https://[not-an-ip/briefs/nvidia", "/", ORIGINS))


class TestUrlToKey(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.out = Path(self.tmp.name)
        (self.out / "briefs").mkdir()
        (self.out / "briefs" / "nvidia.html").write_text("x", encoding="utf-8")
        (self.out / "latest").mkdir()
        (self.out / "latest" / "index.html").write_text("x", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_four_spellings_are_one_key(self):
        keys = {url_to_key(self.out, u) for u in
                ("/briefs/nvidia", "/briefs/nvidia/", "/briefs/nvidia.html")}
        self.assertEqual(keys, {"/briefs/nvidia"})

    def test_directory_page_and_its_index_agree(self):
        self.assertEqual(url_to_key(self.out, "/latest/"), url_to_key(self.out, "/latest"))

    def test_missing_target_is_none(self):
        self.assertIsNone(url_to_key(self.out, "/briefs/nope"))

    def test_traversal_cannot_escape_the_build(self):
        self.assertIsNone(url_to_key(self.out, "/../etc/passwd"))


class TestBuildGraph(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.out = Path(self.tmp.name)
        for name in ("index.html", "briefs/nvidia.html", "briefs/openai.html",
                     "companies/index.html"):
            path = self.out / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")
        (self.out / "index.html").write_text(
            '<a href="/briefs/nvidia">a</a>'
            '<a href="/briefs/nvidia/">b</a>'
            '<a href="briefs/nvidia">c</a>'
            '<a href="https://sift.ccwu.cc/briefs/nvidia">d</a>'
            '<a href="/briefs/nvidia#top">e</a>'
            '<a href="https://example.com/briefs/openai">off-site</a>'
            '<a href="https://sift.ccwu.cc:abc/briefs/openai">bad port</a>'
            '<a href="/index">self</a>'
            '<a href="/briefs/gone">dead</a>'
            '<script>var u="/briefs/openai"</script>',
            encoding="utf-8")
        (self.out / "briefs" / "nvidia.html").write_text(
            '<a href="/">home</a>', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_repeated_and_varied_links_count_once(self):
        _, inbound = build_graph(self.out, ORIGINS)
        self.assertEqual(inbound["/briefs/nvidia"], {"/"})

    def test_self_link_and_dead_link_are_ignored(self):
        _, inbound = build_graph(self.out, ORIGINS)
        self.assertNotIn("/", inbound["/"])
        self.assertNotIn("/briefs/gone", inbound)

    def test_offsite_bad_port_and_script_links_create_no_inbound(self):
        _, inbound = build_graph(self.out, ORIGINS)
        self.assertFalse(inbound.get("/briefs/openai"))

    def test_html_symlink_outside_the_build_is_not_a_page(self):
        outside = Path(self.tmp.name).parent / "outside-page.html"
        outside.write_text("<a href='/'>x</a>", encoding="utf-8")
        link = self.out / "leak.html"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not permitted here")
        pages, _ = build_graph(self.out, ORIGINS)
        self.assertNotIn("/leak", pages)


class TestSitemapOriginTrust(unittest.TestCase):
    """The sitemap lists URLs; it does not get to widen what counts as ours."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.out = Path(self.tmp.name)
        (self.out / "index.html").write_text(
            '<a href="https://evil.example/briefs/tesla">x</a>', encoding="utf-8")
        (self.out / "briefs").mkdir()
        (self.out / "briefs" / "tesla.html").write_text("", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def write_sitemap(self, *urls):
        body = "".join(f"<url><loc>{u}</loc></url>" for u in urls)
        (self.out / "sitemap.xml").write_text(
            '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"{body}</urlset>", encoding="utf-8")

    def test_site_url_is_authoritative_and_foreign_loc_is_not_adopted(self):
        self.write_sitemap("https://sift.ccwu.cc/",
                           "https://evil.example/briefs/tesla")
        origins, problems = site_origins(self.out, "https://sift.ccwu.cc")
        self.assertEqual(origins, ORIGINS)
        self.assertEqual(problems, [])
        # an in-page link to that foreign host is still not an internal link
        _, inbound = build_graph(self.out, origins)
        self.assertNotIn("/briefs/tesla", inbound)

    def test_sitemap_naming_two_origins_is_a_reported_fault(self):
        self.write_sitemap("https://sift.ccwu.cc/",
                           "https://evil.example/briefs/tesla")
        origins, problems = site_origins(self.out, None)
        self.assertEqual(origins, frozenset())
        self.assertTrue(any("mixes several origins" in p for p in problems))

    def test_single_origin_sitemap_is_usable_as_a_fallback(self):
        self.write_sitemap("https://sift.ccwu.cc/", "https://sift.ccwu.cc/latest/")
        origins, problems = site_origins(self.out, None)
        self.assertEqual(origins, ORIGINS)
        self.assertEqual(problems, [])

    def test_unusable_site_url_is_reported(self):
        origins, problems = site_origins(self.out, "sift.ccwu.cc")
        self.assertEqual(origins, frozenset())
        self.assertTrue(problems)


class TestCanonicalPath(unittest.TestCase):
    def test_one_spelling_per_address(self):
        for loc in ("https://sift.ccwu.cc/latest/",
                    "https://sift.ccwu.cc/latest",
                    "https://sift.ccwu.cc/./latest",
                    "https://sift.ccwu.cc/latest?utm=x"):
            self.assertEqual(canonical_path(loc), "/latest", loc)

    def test_root_stays_root(self):
        self.assertEqual(canonical_path("https://sift.ccwu.cc/"), "/")


class TestDuplicateAndForeignTogether(unittest.TestCase):
    """One input, both rules: repeated address, foreign origin, and a link graph
    that must not learn about the foreign host from the sitemap."""

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.out = Path(self.tmp.name)
        (self.out / "latest").mkdir()
        (self.out / "latest" / "index.html").write_text("", encoding="utf-8")
        (self.out / "index.html").write_text(
            '<a href="/latest/">x</a>', encoding="utf-8")
        (self.out / "sitemap.xml").write_text(
            '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            "<url><loc>https://sift.ccwu.cc/latest/</loc></url>"
            "<url><loc>https://sift.ccwu.cc/latest?utm_source=test</loc></url>"
            "<url><loc>https://evil.example/latest/</loc></url>"
            "</urlset>", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_repeats_and_foreign_entries_are_both_reported(self):
        origins, _ = site_origins(self.out, "https://sift.ccwu.cc")
        _, inbound = build_graph(self.out, origins)
        report = classify_sitemap(self.out, origins, inbound, min_inbound=1)

        self.assertEqual(report.duplicated, [("/latest", 2)])
        self.assertEqual(report.foreign, ["https://evil.example/latest/"])
        self.assertEqual(report.missing, [])
        self.assertFalse(report.ok)
        # the foreign host never entered the allow-list …
        self.assertEqual(origins, ORIGINS)
        # … and the internal /latest/ still counts its real inbound link
        self.assertEqual(inbound["/latest/"], {"/"})


class TestReadSitemap(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.out = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_entities_are_decoded_by_the_xml_parser(self):
        (self.out / "sitemap.xml").write_text(
            '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            "<url><loc>https://sift.ccwu.cc/events/a?x=1&amp;y=2</loc></url>"
            "</urlset>", encoding="utf-8")
        locs, error = read_sitemap(self.out)
        self.assertIsNone(error)
        self.assertEqual(locs, ["https://sift.ccwu.cc/events/a?x=1&y=2"])

    def test_malformed_sitemap_is_an_error_not_an_empty_list(self):
        (self.out / "sitemap.xml").write_text("<urlset><url>", encoding="utf-8")
        locs, error = read_sitemap(self.out)
        self.assertEqual(locs, [])
        self.assertIn("not well-formed", error)

    def test_wrong_root_is_an_error_not_an_empty_list(self):
        (self.out / "sitemap.xml").write_text(
            '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            "<sitemap><loc>https://sift.ccwu.cc/sitemap-1.xml</loc></sitemap>"
            "</sitemapindex>", encoding="utf-8")
        locs, error = read_sitemap(self.out)
        self.assertEqual(locs, [])
        self.assertIn("expected <urlset>", error)

    def test_a_tag_merely_ending_in_loc_is_not_a_loc(self):
        (self.out / "sitemap.xml").write_text(
            '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            "<url><loc>https://sift.ccwu.cc/a</loc><xloc>junk</xloc></url>"
            "</urlset>", encoding="utf-8")
        locs, error = read_sitemap(self.out)
        self.assertIsNone(error)
        self.assertEqual(locs, ["https://sift.ccwu.cc/a"])


if __name__ == "__main__":
    unittest.main()
