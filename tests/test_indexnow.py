"""IndexNow submission reads its URLs from the sitemap, nowhere else.

If it ever grew its own list, the two would drift and the engines would be
told about pages the sitemap deliberately withholds.
"""
import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("indexnow", ROOT / "scripts" / "indexnow.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestSitemapUrls(unittest.TestCase):
    def test_reads_locs_in_order(self):
        mod = _load()
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "sitemap.xml").write_text(
                "<urlset><url><loc>https://ex.com/a</loc></url>"
                "<url><loc>https://ex.com/b</loc></url></urlset>",
                encoding="utf-8",
            )
            self.assertEqual(
                mod.sitemap_urls(Path(tmp)), ["https://ex.com/a", "https://ex.com/b"]
            )

    def test_endpoint_is_https(self):
        mod = _load()
        self.assertTrue(mod.ENDPOINT.startswith("https://"))


if __name__ == "__main__":
    unittest.main()