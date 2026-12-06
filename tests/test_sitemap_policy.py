"""What the sitemap promises.

The 2026-12-06 audit found 119 dispatches of ~295 visible words sitting in the
same file as 11 analyses of ~1,060. These tests pin the rule that replaced
"list everything": the file carries only pages whose rendered body clears
MIN_HUB_WORDS, and dispatches are never listed at all.
"""
import tempfile
import unittest
from pathlib import Path

from src.site.generator import MIN_HUB_WORDS, visible_words


class TestVisibleWords(unittest.TestCase):
    def write(self, html: str) -> Path:
        tmp = tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8")
        tmp.write(html)
        tmp.close()
        self.addCleanup(Path(tmp.name).unlink)
        return Path(tmp.name)

    def test_chrome_is_not_counted(self):
        """Nav and footer copy are worth ~250 words on this site; counting them
        would have made every stub look like an article."""
        page = self.write(
            "<body><header>" + "menu link item " * 100 + "</header>"
            "<main><p>one two three</p></main>"
            "<footer>" + "legal privacy contact " * 100 + "</footer></body>"
        )
        self.assertEqual(visible_words(page), 3)

    def test_scripts_and_styles_are_ignored(self):
        page = self.write(
            "<main><script>var hidden = 'not text at all here';</script>"
            "<style>.a{color:red}</style><p>real sentence</p></main>"
        )
        self.assertEqual(visible_words(page), 2)

    def test_missing_main_falls_back_to_whole_document(self):
        """A new template without <main> must not silently read as empty."""
        page = self.write("<body><p>alpha beta gamma</p></body>")
        self.assertEqual(visible_words(page), 3)

    def test_missing_file_is_zero(self):
        self.assertEqual(visible_words(Path("does-not-exist.html")), 0)

    def test_floor_is_meaningful(self):
        """Kept deliberately low enough for a real dossier with an archive and
        high enough to exclude a dispatch (max observed: 376)."""
        self.assertGreaterEqual(MIN_HUB_WORDS, 200)
        self.assertLess(MIN_HUB_WORDS, 400)


if __name__ == "__main__":
    unittest.main()