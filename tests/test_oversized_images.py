"""Guard tests for the 25 MiB deploy wall.

Cloudflare Pages rejects an entire upload when a single file exceeds 25 MiB —
"Pages only supports files up to 25 MiB in size", no override. Preview images
are part of the cached archive, so before this guard one oversized publisher
image did not fail a deploy once: it failed every deploy from then on, with
every earlier step green. That is what happened on 2026-12-16 and 2026-12-17
and why the site stayed on the 12-15 build.

Three places have to hold, and they are tested separately because each covers a
different moment: the fetch (don't store it), the archive (remove what is
already stored), and the copy into out/ (never publish it either way).
"""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from src.pipeline.images import MAX_IMAGE_BYTES, _oversized  # noqa: E402
from src.site.generator import MAX_PUBLISH_BYTES, _copy_publishable_images  # noqa: E402
from src.storage.db import Database  # noqa: E402
from prune_oversized_images import prune  # noqa: E402


def make_db(path: Path, image_refs: list[str]) -> None:
    """Real schema through the ORM, then events carrying image paths."""
    Database(path).engine.dispose()
    con = sqlite3.connect(path)
    for i, ref in enumerate(image_refs):
        con.execute(
            "insert into events (id, title, url, status, source_name, published, "
            "created_at, image_path) values (?, 't', ?, 'published', 'Reuters', "
            "'2026-12-16', '2026-12-16', ?)",
            (f"e{i}", f"https://example.com/{i}", ref),
        )
    con.commit()
    con.close()


def image_refs(path: Path) -> dict[str, str]:
    con = sqlite3.connect(path)
    try:
        return {row[0]: row[1] or "" for row in con.execute("select id, image_path from events")}
    finally:
        con.close()


class Oversized(unittest.TestCase):
    def test_declared_length_over_limit(self):
        self.assertTrue(_oversized(str(MAX_IMAGE_BYTES + 1), b"x" * 100))

    def test_declared_length_under_limit_but_body_over(self):
        """A server that lies about Content-Length must not get through."""
        self.assertTrue(_oversized("100", b"x" * (MAX_IMAGE_BYTES + 1)))

    def test_missing_or_garbage_length_falls_back_to_body(self):
        self.assertFalse(_oversized(None, b"x" * 1000))
        self.assertFalse(_oversized("not-a-number", b"x" * 1000))

    def test_normal_preview_accepted(self):
        self.assertFalse(_oversized("204800", b"x" * 204800))

    def test_limits_stay_under_the_pages_wall(self):
        wall = 25 * 1024 * 1024
        self.assertLess(MAX_IMAGE_BYTES, wall, "a fetched image must be deployable")
        self.assertLess(MAX_PUBLISH_BYTES, wall, "the copy guard must be under the wall")
        self.assertLess(MAX_IMAGE_BYTES, MAX_PUBLISH_BYTES,
                        "the archive copies more permissively than the fetch stores")


class CopyGuard(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.src = self.dir / "images"
        self.dst = self.dir / "out" / "images"
        self.src.mkdir()
        (self.src / "small.jpg").write_bytes(b"x" * 1024)
        with open(self.src / "huge.jpg", "wb") as handle:
            handle.truncate(MAX_PUBLISH_BYTES + 1)

    def tearDown(self):
        self._tmp.cleanup()

    def test_oversized_file_is_named_and_left_out(self):
        skipped = _copy_publishable_images(self.src, self.dst)
        self.assertEqual(skipped, ["huge.jpg"], "the log has to name the file")
        self.assertTrue((self.dst / "small.jpg").exists())
        self.assertFalse((self.dst / "huge.jpg").exists(),
                         "an oversized file must never reach the deploy")

    def test_nothing_is_skipped_when_all_files_fit(self):
        (self.src / "huge.jpg").unlink()
        self.assertEqual(_copy_publishable_images(self.src, self.dst), [])


class PruneScript(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.db = self.dir / "signals.db"
        (self.dir / "images").mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def _image(self, name: str, size: int) -> Path:
        """Sparse file of `size` bytes — no real writes for a 20 MiB fixture."""
        path = self.dir / "images" / name
        with open(path, "wb") as handle:
            handle.truncate(size)
        return path

    def test_removes_file_and_clears_reference(self):
        big = self._image("big.jpg", MAX_PUBLISH_BYTES + 1)
        small = self._image("ok.jpg", 1024)
        make_db(self.db, ["/images/big.jpg", "/images/ok.jpg"])

        removed = prune(self.db)

        self.assertEqual([name for name, _ in removed], ["big.jpg"])
        self.assertFalse(big.exists())
        self.assertTrue(small.exists(), "only the oversized file is removed")
        refs = image_refs(self.db)
        self.assertEqual(refs["e0"], "", "the page must not point at a missing image")
        self.assertEqual(refs["e1"], "/images/ok.jpg")

    def test_dry_run_changes_nothing(self):
        big = self._image("big.jpg", MAX_PUBLISH_BYTES + 1)
        make_db(self.db, ["/images/big.jpg"])

        removed = prune(self.db, dry_run=True)

        self.assertEqual([name for name, _ in removed], ["big.jpg"])
        self.assertTrue(big.exists())
        self.assertEqual(image_refs(self.db)["e0"], "/images/big.jpg")

    def test_idempotent_and_safe_without_images_dir(self):
        self.assertEqual(prune(self.db), [])
        make_db(self.db, [])
        (self.dir / "images").rmdir()
        self.assertEqual(prune(self.db), [])


if __name__ == "__main__":
    unittest.main()
