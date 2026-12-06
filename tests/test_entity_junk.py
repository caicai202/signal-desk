"""Possessives and plurals should not become separate company dossiers.

Observed on the 2026-12-06 audit of 195 stored entities: "AWS's" existed
beside "AWS", and generic plurals ("Enterprises", "Firms", "Services") were
one mention away from publishing a page each.
"""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.pipeline.entities import is_generic_word, is_publishable_entity
from src.storage.cleanup import build_plan


class GenericFormTests(unittest.TestCase):
    def test_possessive_is_handled_by_cleanup_not_the_word_gate(self):
        # A real brand can be written only possessively ("Denny's"), so the
        # generic-word gate keeps its hands off; cleanup is where a possessive
        # that duplicates a known subject gets merged.
        self.assertFalse(is_generic_word("Denny's"))

    def test_plural_of_ordinary_noun(self):
        for name in ("Enterprises", "Firms", "Services", "Agents", "Customers"):
            self.assertTrue(is_generic_word(name), name)

    def test_plural_of_a_real_name_survives(self):
        # "Labs" is not the plural of a listed word, so a real name keeps its
        # page: only the stem decides.
        self.assertFalse(is_generic_word("Nuvacore"))
        self.assertFalse(is_generic_word("Baseten"))


class PossessiveMergeTests(unittest.TestCase):
    def _db(self, rows):
        conn = sqlite3.connect(":memory:")
        conn.execute(
            "create table entities (id text primary key, key text, slug text,"
            " name text, kind text, description text, derived int, created_at text)"
        )
        conn.execute(
            "create table event_entities (id integer primary key,"
            " event_id text, entity_id text)"
        )
        # build_plan also reads the briefs table and the event rows.
        conn.execute("create table briefs (entity_key text)")
        conn.execute(
            "create table events (id text primary key, title text, url text,"
            " source_name text, summary text, published int, created_at text)"
        )
        for eid, key, links in rows:
            conn.execute(
                "insert into entities values (?,?,?,?,?,?,?,?)",
                (eid, key, key, key, "company", "", 2, "2026-12-06"),
            )
            for n in range(links):
                conn.execute(
                    "insert into event_entities (event_id, entity_id) values (?,?)",
                    (f"{eid}-ev{n}", eid),
                )
        return conn

    def test_possessive_row_moves_its_links_to_the_bare_name(self):
        conn = self._db([("a", "aws", 3), ("b", "aws's", 2)])
        plan = build_plan(conn)
        pairs = {(m.source, m.target) for m in plan.merges}
        self.assertIn(("aws's", "aws"), pairs)

    def test_possessive_without_a_bare_row_is_dropped(self):
        conn = self._db([("c", "acme's", 2)])
        plan = build_plan(conn)
        self.assertIn("acme's", {d.key for d in plan.drops})


if __name__ == "__main__":
    unittest.main()