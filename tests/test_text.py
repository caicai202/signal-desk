"""HTML entity handling: one decode point, and a repair that can run twice.

Two different promises are tested separately, because they are different
things and conflating them is how double-decoding creeps back in:

  * single-pass semantics — `&amp;nbsp;` decodes to the literal text
    `&nbsp;`, not to a space;
  * repair idempotency — running the cleanup plan again changes zero rows,
    because the first pass removed every entity reference.
"""

import json
import re
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import Settings  # noqa: E402
from src.site.generator import SiteGenerator, _write_feeds  # noqa: E402
from src.sources.base import Item, clean_text, decode_entities  # noqa: E402
from src.storage.cleanup import build_plan  # noqa: E402
from src.storage.db import Database  # noqa: E402


class TestSingleDecodePoint(unittest.TestCase):
    def test_amp_decodes_once(self):
        self.assertEqual(decode_entities("S&amp;P warns Nvidia"), "S&P warns Nvidia")

    def test_nbsp_becomes_a_plain_space(self):
        self.assertEqual(decode_entities("a&nbsp;b"), "a b")

    def test_double_encoded_is_not_decoded_twice(self):
        # The contract: one level only. This is the case that made a naive
        # "normalize() is naturally idempotent" claim wrong.
        self.assertEqual(decode_entities("&amp;nbsp;"), "&nbsp;")
        self.assertEqual(decode_entities("&amp;nbsp;"), "&nbsp;")

    def test_numeric_reference(self):
        self.assertEqual(decode_entities("Doesn&#8217;t"), "Doesn\u2019t")

    def test_clean_text_strips_markup_before_decoding(self):
        # Escaped tags survive as visible text; real tags do not survive at all.
        self.assertEqual(clean_text("<b>bold</b> text"), "bold text")
        self.assertEqual(clean_text("&lt;b&gt;literal&lt;/b&gt;"), "<b>literal</b>")

    def test_clean_text_collapses_after_decoding(self):
        self.assertEqual(clean_text("A&nbsp;&nbsp;B"), "A B")
        self.assertEqual(clean_text("  A   B  "), "A B")

    def test_item_normalises_on_construction(self):
        it = Item(
            source_id="gn", source_name="CNBC",
            title="S&amp;P warns Nvidia credit rating",
            url="https://www.cnbc.com/x",
            summary="Ratings agency&nbsp;says outlook is negative",
        )
        self.assertEqual(it.title, "S&P warns Nvidia credit rating")
        self.assertNotIn("\xa0", it.summary)
        self.assertNotIn("&nbsp;", it.summary)


class TestRepairIsIdempotent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "signals.db"
        self.db = Database(self.path)
        now = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
        with self.db.session() as s:
            from src.storage.db import Event

            s.add(Event(
                id="e1", title="S&amp;P warns Nvidia credit rating",
                url="https://www.cnbc.com/a", summary="Ratings agency&nbsp;says so.",
                source_name="CNBC", category="tech", published=now, status="published",
            ))
            s.add(Event(
                id="e2", title="A clean headline",
                url="https://www.reuters.com/b", summary="Nothing to decode.",
                source_name="Reuters", category="tech", published=now, status="published",
            ))
            s.commit()
        self.db.engine.dispose()

    def tearDown(self):
        self.tmp.cleanup()

    def _conn(self):
        return sqlite3.connect(self.path)

    def test_only_affected_fields_are_listed(self):
        conn = self._conn()
        try:
            plan = build_plan(conn)
        finally:
            conn.close()
        fields = {(r.event_id, r.field) for r in plan.repairs}
        self.assertEqual(fields, {("e1", "title"), ("e1", "summary")})

    def test_second_run_is_a_no_op(self):
        from src.storage.cleanup import apply_plan

        conn = self._conn()
        try:
            first = build_plan(conn)
            self.assertTrue(first.repairs)
            apply_plan(conn, first)
            second = build_plan(conn)
            self.assertEqual(second.repairs, [], "repair is not idempotent")
        finally:
            conn.close()

    def test_undo_restores_the_exact_text(self):
        from src.storage.cleanup import apply_plan, restore_undo

        conn = self._conn()
        try:
            before = dict(conn.execute("select id, title from events").fetchall())
            plan = build_plan(conn)
            undo = {"rows": {}}
            apply_plan(conn, plan, undo_path=Path(self.tmp.name) / "undo.json")
            undo = json.loads((Path(self.tmp.name) / "undo.json").read_text(encoding="utf-8"))
            restore_undo(conn, undo)
            after = dict(conn.execute("select id, title from events").fetchall())
            self.assertEqual(before, after)
        finally:
            conn.close()


class TestOutputChannels(unittest.TestCase):
    """No channel may emit a bare entity after the fix."""

    def _event(self, title, summary):
        now = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
        return type("E", (), {
            "id": "e1", "title": title, "url": "https://www.cnbc.com/a",
            "summary": summary, "editor_note": "", "so_what": "",
            "source_name": "CNBC", "category": "tech", "published": now,
            "image_path": "",
        })()

    def test_feeds_contain_no_literal_entity(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            out = Path(tmp.name)
            ev = self._event("S&P warns Nvidia credit rating", "Agency says so.")
            _write_feeds(out, "https://sift.ccwu.cc", [ev], {"name": "Signal Desk"})
            rss = (out / "feed.xml").read_text(encoding="utf-8")
            atom = (out / "atom.xml").read_text(encoding="utf-8")
            self.assertIn("S&amp;P warns", rss)     # escaped exactly once
            self.assertNotIn("&amp;amp;", rss)      # not double escaped
            self.assertNotIn("&nbsp;", rss)
            self.assertNotIn("&nbsp;", atom)
        finally:
            tmp.cleanup()

    def test_search_index_carries_no_entity_after_repair(self):
        # The renderer does not decode: legacy rows are repaired once in the
        # database, and this asserts the end state the repair produces.
        tmp = tempfile.TemporaryDirectory()
        try:
            root = Path(tmp.name)
            db_path = root / "signals.db"
            db = Database(db_path)
            now = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc)
            with db.session() as s:
                from src.storage.db import Event

                s.add(Event(
                    id="e1", title="S&amp;P warns Nvidia credit rating",
                    url="https://www.cnbc.com/a", summary="Agency&nbsp;says so.",
                    source_name="CNBC", category="tech", published=now, status="published",
                ))
                s.commit()
            db.engine.dispose()

            conn = sqlite3.connect(db_path)
            try:
                from src.storage.cleanup import apply_plan

                apply_plan(conn, build_plan(conn))
            finally:
                conn.close()

            db = Database(db_path)
            settings = Settings(
                root=root, site={"name": "Signal Desk", "tagline": ""},
                navigation=[], entities={}, entity_rules={"publish_products": False},
                adsense={"enabled": False, "publisher_id": "", "slots": {}},
                site_url="https://sift.ccwu.cc", db_path=db_path, out_dir=root / "out",
            )
            SiteGenerator(settings, db).generate()
            db.engine.dispose()
            html = (root / "out" / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("S&amp;amp;P", html)
            self.assertNotIn("Agency&nbsp;", html)
            self.assertNotIn("Agency&amp;nbsp;", html)
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
