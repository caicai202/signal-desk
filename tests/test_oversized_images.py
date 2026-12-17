"""Guard tests for the 25 MiB deploy wall.

Cloudflare Pages rejects an entire upload when a single file exceeds 25 MiB —
"Pages only supports files up to 25 MiB in size", no override. Preview images
are part of the cached archive, so before this guard one oversized publisher
image did not fail a deploy once: it failed every deploy from then on, with
every earlier step green. That is what happened on 2026-12-16 and 2026-12-17
and why the site stayed on the 12-15 build.

An oversized image is not dropped but re-encoded to card size, because at least
one publisher serves a 27 MiB print-resolution photo in its og:image tag as a
matter of course — dropping them would leave every one of its cards blank.
Dropping is the fallback for images that cannot be decoded.

Four places have to hold, and they are tested separately because each covers a
different moment: the fetch (shrink or refuse before storing), the archive
(remove what is already stored), the copy into out/ (never publish it either
way), and the arithmetic that keeps the limits ordered under the wall.
"""

import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from PIL import Image, ImageDraw  # noqa: E402

import src.pipeline.images as images_mod  # noqa: E402
from src.pipeline.images import (  # noqa: E402
    MAX_IMAGE_BYTES,
    PREVIEW_MAX_EDGE,
    _fetch_one,
    _oversized,
    _shrink,
)
from src.site.generator import MAX_PUBLISH_BYTES, _copy_publishable_images  # noqa: E402
from src.storage.db import Database  # noqa: E402
from prune_oversized_images import prune  # noqa: E402

_BIG: bytes | None = None


def big_jpeg() -> bytes:
    """A JPEG larger than MAX_IMAGE_BYTES — noise, because flat colour compresses.

    Built once: encoding 20 MP of noise is seconds of work and every test that
    needs it wants the same bytes.
    """
    global _BIG
    if _BIG is None:
        width, height = 5200, 3600
        image = Image.frombytes("RGB", (width, height), __import__("os").urandom(width * height * 3))
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=97)
        _BIG = out.getvalue()
        assert len(_BIG) > MAX_IMAGE_BYTES, f"fixture too small: {len(_BIG)}"
    return _BIG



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


class Shrink(unittest.TestCase):
    def test_big_photo_becomes_a_card_sized_jpeg(self):
        body = big_jpeg()
        shrunk = _shrink(body)

        self.assertIsNotNone(shrunk, "a decodable photo must be shrunk, not dropped")
        self.assertLessEqual(len(shrunk), MAX_IMAGE_BYTES)
        # The whole point: a photo that failed the deploy becomes a file the
        # card can actually use.
        self.assertLess(len(shrunk), len(body) / 10)
        with Image.open(io.BytesIO(shrunk)) as out:
            self.assertEqual(out.format, "JPEG")
            self.assertLessEqual(max(out.size), PREVIEW_MAX_EDGE)

    def test_transparency_is_flattened_onto_white(self):
        """A PNG logo with alpha must not become a black rectangle in JPEG."""
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        ImageDraw.Draw(image).text((4, 4), "SD", fill=(0, 0, 0, 255))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")

        shrunk = _shrink(buffer.getvalue())

        self.assertIsNotNone(shrunk)
        with Image.open(io.BytesIO(shrunk)) as out:
            self.assertEqual(out.mode, "RGB")
            # JPEG is lossy, so "white" arrives as 252-255; what matters is
            # that it is near-white and not the black a naive RGB conversion of
            # a transparent pixel produces.
            self.assertTrue(all(channel > 240 for channel in out.getpixel((0, 0))),
                            f"transparent pixels must be white, got {out.getpixel((0, 0))}")

    def test_undecodable_bytes_are_dropped(self):
        self.assertIsNone(_shrink(b"<html>not an image</html>"))

    def test_unreachable_limit_is_reported_rather_than_faked(self):
        """If even a re-encode cannot fit, the caller must learn that."""
        self.assertIsNone(_shrink(big_jpeg(), limit=1024))

    def test_missing_pillow_degrades_to_skip(self):
        with mock.patch.object(images_mod, "_PIL", False):
            self.assertIsNone(_shrink(big_jpeg()),
                              "without Pillow the picture is skipped, never published raw")


class _Response:
    def __init__(self, status_code=200, headers=None, content=b"", text=""):
        self.status_code = status_code
        self.headers = headers or {}
        self.content = content
        self.text = text


class _Client:
    """Stands in for httpx.Client: one article page, one oversized image."""

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, url):
        if url.startswith("https://example.com/article"):
            return _Response(text='<meta property="og:image" content="https://cdn.example.com/big.jpg">')
        body = big_jpeg()
        return _Response(
            headers={"content-type": "image/jpeg", "content-length": str(len(body))},
            content=body,
        )


class FetchIntegration(unittest.TestCase):
    def test_oversized_fetch_is_shrunk_and_stored(self):
        """The path that failed production: og:image over the limit."""
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(images_mod.httpx, "Client", _Client):
            out_dir = Path(tmp)
            event_id, path = _fetch_one("e1", "https://example.com/article", out_dir)

            self.assertEqual(event_id, "e1")
            self.assertTrue(path.endswith(".jpg"), f"expected a JPEG, got {path!r}")
            stored = out_dir / Path(path).name
            self.assertLessEqual(stored.stat().st_size, MAX_IMAGE_BYTES,
                                 "what lands in the archive must be deployable")

    def test_absurd_download_is_refused_before_decoding(self):
        class Huge(_Client):
            def get(self, url):
                if url.startswith("https://example.com/article"):
                    return super().get(url)
                body = b"x" * (images_mod.MAX_DOWNLOAD_BYTES + 1)
                return _Response(headers={"content-type": "image/jpeg"}, content=body)

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(images_mod.httpx, "Client", Huge):
            out_dir = Path(tmp)
            event_id, path = _fetch_one("e2", "https://example.com/article", out_dir)
            self.assertEqual(event_id, "e2")
            self.assertEqual(path, "", "a 40 MiB+ download is not a preview image")
            self.assertEqual(list(out_dir.iterdir()), [], "nothing may be written")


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
