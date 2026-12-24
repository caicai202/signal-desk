"""What the reader is told about the analysis — and whether it is true.

The Phase A audit found three things the site asserted that its own data did not
support: deep dives claimed every figure came from the listed sources (45 of 120
figures did not), charts were drawn from the *feed* each story arrived on rather
than what the story was about, and pages implied an editorial review that never
happened.

These tests pin the fixes:
  * a figure is traced to the dispatch whose text actually carries it, scoped by
    the clause around the figure rather than by the newest dispatch that happens
    to print the same digits;
  * a figure with no such dispatch is reported as unlocated instead of being
    pinned on a plausible neighbour;
  * topics are counted two ways, with the denominators the pages promise;
  * review status says AI-assisted and never claims a human read the page;
  * the correction channel is a link that lands somewhere;
  * zero is drawn as zero, not as a two-pixel bar.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import re
import tempfile
import unittest

from bs4 import BeautifulSoup
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from src.config import Settings
from src.pipeline.rewrite import CATEGORY_FRAME
from src.pipeline.taxonomy import classify
from src.site import SiteGenerator
from src.site.generator import (_assert_search_index_matches_rendered, _figure_ledger, _sentence_around)
from scripts.verify_search_index import verify_search_index
from src.storage import Brief, Database, Entity, Event, EventEntity


def _ev(event_id: str, title: str, note: str = "") -> SimpleNamespace:
    """A dispatch whose text is `note`.

    `summary` is the publisher's own text and the only thing the ledger may cite;
    `editor_note` / `so_what` are this project's writing and are passed too, so a
    test that leaves a number only in `note` still exercises the publisher path
    while a test that wants to prove the editorial path is ignored sets them
    explicitly.
    """
    return SimpleNamespace(id=event_id, title=title, summary=note,
                           editor_note=note, so_what=note)


class TestFigureLedger(unittest.TestCase):
    """The ledger's whole job is to refuse to guess."""

    def test_the_clause_decides_not_the_newest_holder(self):
        """A newer story printing "50%" is not the source of the 50% figure."""
        events = [
            _ev("enron", "Interesting fact: Nvidia took Enron's place on the S&P 500",
                "Nvidia accounts for about 50% of the index's weight"),
            _ev("huang", "Huang Says Trump Asked for 50% of Nvidia China Chip Sales"),
        ]
        body = ("Huang's claim that Trump asked for 50% of Nvidia China chip sales "
                "points the same way: China revenue stays hostage.")
        rows, unlocated, cited = _figure_ledger(body, events)
        self.assertEqual([r["event"].id for r in rows], ["huang"])
        self.assertEqual(unlocated, [])
        self.assertEqual(cited, {"huang"})

    def test_our_own_editorial_line_is_not_a_source(self):
        """The OpenAI case: "$500B valuation" was printed nowhere by a publisher;
        it existed only in our summary of the $50B-revenue dispatch, and the
        ledger cited that dispatch as "Reported by" — the page quoting itself."""
        events = [
            SimpleNamespace(
                id="tc", title="OpenAI's annualized revenue reportedly hovers at $50B",
                summary="Revenue reportedly reached roughly $50 billion, per TechCrunch.",
                editor_note="Flat quarters at $50B mean its $500B valuation depends on ads.",
                so_what="Flat quarters at $50B mean its $500B valuation depends on ads.",
            ),
        ]
        body = ("OpenAI is a $50B-revenue company carrying a $500B valuation.")
        rows, unlocated, _ = _figure_ledger(body, events)
        self.assertEqual([r["figure"] for r in rows], ["$50"])
        self.assertEqual([r["event"].id for r in rows], ["tc"])
        self.assertEqual(unlocated, ["$500"])

    def test_digits_without_context_are_not_provenance(self):
        events = [_ev("a", "Nvidia capacity plans"), _ev("b", "Chip policy note")]
        body = "Roughly 88% of respondents said something we cannot attribute."
        rows, unlocated, _ = _figure_ledger(body, events)
        self.assertEqual(rows, [])
        self.assertEqual(unlocated, ["88%"])

    def test_a_sentence_carrying_two_numbers_is_split(self):
        events = [
            _ev("samsung", "Samsung shares fall after $14.5 billion Modexus buyout deal"),
            _ev("spacex", "SpaceX wins FCC approval to deploy 1 million orbital data centers"),
        ]
        body = ("Samsung's $14.5 billion Modexus bid to expand AI cooling was followed "
                "by a share fall, while SpaceX won FCC approval for 1 million satellites.")
        rows, unlocated, _ = _figure_ledger(body, events)
        self.assertEqual(unlocated, [])
        self.assertEqual({r["figure"]: r["event"].id for r in rows},
                         {"$14.5 billion": "samsung", "1 million": "spacex"})

    def test_sentence_scope_stops_at_the_clause(self):
        text = ("Samsung's bid failed, while SpaceX won approval. A later line.")
        start = text.index("SpaceX")
        clause = _sentence_around(text, start, start + 6)
        self.assertNotIn("Samsung", clause)
        self.assertNotIn("later line", clause)

    def test_the_same_figure_is_listed_once(self):
        events = [_ev("a", "TSMC adds $100 billion to Arizona buildout")]
        body = "TSMC added $100 billion. The same $100 billion was announced publicly."
        rows, _, _ = _figure_ledger(body, events)
        self.assertEqual([r["figure"] for r in rows], ["$100 billion"])

    def test_the_dispatch_that_prints_the_number_beats_one_that_matches_the_words(self):
        """Acceptance finding: $3 trillion was cited to a Fortune piece that
        discussed mega-cap valuations without ever printing the number."""
        events = [
            _ev("fortune", "Tech stocks face 'moment of truth' as Huang testifies",
                "Huang's testimony is now a market event for the thinning group of "
                "mega-caps carrying US indexes."),
            _ev("cnbc", "Jensen Huang faces Congress this week",
                "Huang must trade concessions against the revenue concentration "
                "that makes the stock's $3T-plus valuation defensible."),
        ]
        body = ("Nvidia is the heaviest name in a thinning group of mega-caps "
                "carrying US indexes, with a valuation described at $3 trillion.")
        rows, unlocated, _ = _figure_ledger(body, events)
        self.assertEqual(unlocated, [])
        self.assertEqual([r["event"].id for r in rows], ["cnbc"])

    def test_a_figure_no_dispatch_carries_is_unlocated_however_close_the_wording(self):
        """Acceptance finding: $4 trillion had no holder and was still reported
        as traced, to a dispatch about the same subject."""
        events = [
            _ev("fortune", "Tech stocks face 'moment of truth' as Huang testifies",
                "The thinning group of mega-caps carrying US indexes has $3 trillion "
                "of valuation riding on Huang's testimony."),
        ]
        body = ("Nvidia is the heaviest name in a thinning group of mega-caps carrying "
                "US indexes, with a valuation described at $3 trillion and above — and, "
                "per the December 2 coverage, over $4 trillion.")
        rows, unlocated, _ = _figure_ledger(body, events)
        self.assertEqual([r["figure"] for r in rows], ["$3 trillion"])
        self.assertEqual(unlocated, ["$4 trillion"])

    def test_the_same_number_written_differently_is_the_same_source(self):
        events = [
            _ev("tc", "OpenAI's annualized revenue reportedly hovers at $50B",
                "The run rate is the whole argument."),
        ]
        body = "OpenAI carries $50 billion in annualized revenue now."
        rows, unlocated, _ = _figure_ledger(body, events)
        self.assertEqual(unlocated, [])
        self.assertEqual([r["event"].id for r in rows], ["tc"])

    def test_a_larger_number_does_not_stand_in_for_a_smaller_one(self):
        events = [_ev("a", "Nvidia China revenue reaches $170B")]
        body = "Roughly $17 of China revenue is at stake."
        rows, unlocated, _ = _figure_ledger(body, events)
        self.assertEqual(rows, [])
        self.assertEqual(unlocated, ["$17"])

    def test_one_holder_is_enough_when_no_other_dispatch_competes(self):
        """The number appears exactly once in the record; wording that adds
        little must not veto the only place it exists."""
        events = [
            _ev("dots", "OpenAI rolls out Dots agent to ChatGPT Plus",
                "OpenAI is betting its $20-a-month consumer subscribers can absorb "
                "the compute cost of agents."),
            _ev("other", "An unrelated funding note", "Nothing to do with pricing."),
        ]
        body = "Agentic workloads now land on $20-a-month accounts."
        rows, unlocated, _ = _figure_ledger(body, events)
        self.assertEqual(unlocated, [])
        self.assertEqual([r["event"].id for r in rows], ["dots"])


class ProductFixture(unittest.TestCase):
    """A small archive where every promise above is visible in rendered HTML."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.out = root / "out"
        self.settings = Settings(
            root=root,
            site={
                "name": "Signal Desk",
                "tagline": "The business of AI, tracked.",
                "description": "A test archive.",
                "language": "en-US",
                "seo_title": "AI Industry Intelligence | Signal Desk",
                "seo_description": "Track the business of AI.",
                "positioning": "AI industry intelligence",
                "logo": "/logo-512.png",
            },
            navigation=[{"label": "Analysis", "path": "/briefs/"},
                        {"label": "Latest", "path": "/latest/"}],
            entities={},
            adsense={"enabled": False, "publisher_id": "", "slots": {}},
            monetization={"data_note": "Counted from the archive."},
            site_url="https://sift.example.com",
            db_path=root / "signals.db",
            out_dir=self.out,
        )
        db = Database(self.settings.db_path)
        self.addCleanup(db.engine.dispose)
        self.db = db
        now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        with db.session() as s:
            nvidia = Entity(key="nvidia", slug="nvidia", name="Nvidia",
                            kind="company", derived=0)
            s.add(nvidia)
            s.flush()
            # category is the *feed* label on purpose: the page must ignore it.
            events = [
                Event(id="e1", title="Nvidia chips face new export controls",
                      url="https://www.reuters.com/2026/12/01/e1/",
                      summary=("The Commerce Department tightened rules on advanced GPUs; "
                               "Nvidia's China run rate sits near $17B."),
                      so_what="Nvidia's China run rate of roughly $17B stays contingent.",
                      source_name="Reuters", category="tech",
                      published=now, status="published"),
                Event(id="e2", title="TSMC expands its Arizona buildout",
                      url="https://www.reuters.com/2026/12/01/e2/",
                      summary="The foundry added another phase of construction.",
                      so_what=CATEGORY_FRAME["venture"],
                      source_name="Reuters", category="business",
                      published=now - timedelta(minutes=1), status="published"),
                # matches no rule at all: it must stay an honest unknown
                Event(id="e3", title="A quiet week at the office",
                      url="https://www.reuters.com/2026/12/01/e3/",
                      summary="Nothing specific happened.",
                      so_what="Nothing specific.",
                      source_name="Reuters", category="tech",
                      published=now - timedelta(minutes=2), status="published"),
            ]
            # a dossier needs five dispatches before it is rendered at all
            for i in range(3):
                events.append(Event(
                    id=f"f{i}", title=f"Nvidia chips capacity note {i}",
                    url=f"https://www.reuters.com/2026/12/01/f{i}/",
                    summary="Capacity planning for advanced GPUs.",
                    so_what="A note.",
                    source_name="Reuters", category="tech",
                    published=now - timedelta(minutes=3 + i), status="published"))
            s.add_all(events)
            s.flush()
            for ev in events:
                s.add(EventEntity(event_id=ev.id, entity_id=nvidia.id))
            s.add(Brief(
                entity_key="nvidia",
                title="Nvidia's risk has moved from demand to Washington",
                body=("A judgment paragraph.\n\nA heading\n\n"
                      "The China exposure sits at roughly $17B in annual revenue, "
                      "which is the whole argument.\n\n"
                      "An unattributable 42% appears here."),
                event_count=3, generated_at=now, model="test"))
            s.commit()
        SiteGenerator(self.settings, db).generate()

    def read(self, rel: str) -> str:
        return (self.out / rel).read_text(encoding="utf-8")


class TestDeepDiveEvidence(ProductFixture):
    def test_review_status_is_ai_assisted_and_not_a_human_claim(self):
        page = self.read("briefs/nvidia.html")
        self.assertIn("AI-assisted", page)
        self.assertNotIn("reviewed by Signal Desk", page)
        self.assertNotIn("Editorially reviewed", page)

    def test_every_figure_row_links_a_dispatch_and_its_original(self):
        page = self.read("briefs/nvidia.html")
        table = page[page.index("Numbers in this deep dive"):]
        table = table[:table.index("</table>")]
        self.assertIn("$17", table)
        self.assertIn('href="/events/e1"', table)
        self.assertIn("https://www.reuters.com/2026/12/01/e1/", table)

    def test_figures_without_a_dispatch_are_reported_not_hidden(self):
        page = self.read("briefs/nvidia.html")
        self.assertIn("42%", page)
        self.assertIn("unverified", page.lower())

    def test_the_sources_block_lists_the_cited_dispatch(self):
        page = self.read("briefs/nvidia.html")
        sources = page[page.index('id="sources"'):]
        self.assertIn("https://www.reuters.com/2026/12/01/e1/", sources)

    def test_the_page_does_not_promise_a_check_that_did_not_happen(self):
        page = self.read("briefs/nvidia.html")
        self.assertNotIn("Every figure above is drawn from one of these dispatches", page)
        self.assertIn("Nobody reviewed this page line by line", page)


class TestTopicAccounting(ProductFixture):
    def test_the_primary_topic_comes_from_the_story_not_the_feed(self):
        page = self.read("events/e1.html")
        primary, _ = classify("Nvidia chips face new export controls",
                             "The Commerce Department tightened rules on advanced GPUs.")
        self.assertEqual(primary, "chips")
        self.assertIn("Semiconductors", page)
        self.assertIn('href="/trending/#topic-chips"', page)

    def test_an_unmatched_story_is_labelled_unclassified(self):
        page = self.read("events/e3.html")
        self.assertIn("Unclassified", page)

    def test_the_two_denominators_are_kept_apart(self):
        page = self.read("trending/index.html")
        table = page[page.index("Topics, counted two ways"):]
        table = table[:table.index("</table>")]
        chips_row = table[table.index('id="topic-chips"'):]
        chips_row = chips_row[:chips_row.index("</tr>")]
        self.assertIn("<strong>Semiconductors", chips_row)
        # chips is the primary topic of e1, and also *mentioned* by e2? no —
        # e2 is data_center. One primary, one mention, same denominator.
        self.assertIn("Primary counts sum to", page)
        self.assertIn("mention column", page)

    def test_zero_is_written_as_zero_and_never_as_a_two_pixel_bar(self):
        page = self.read("index.html")
        self.assertIn("withheld rather than drawn at zero", page)

    def test_the_data_page_reports_topics_as_well_as_publishers(self):
        page = self.read("data/index.html")
        self.assertIn("What the archive is about", page)
        self.assertIn("Primary counts sum to", page)
        self.assertIn('href="/trending/#topic-chips"', page)

    def test_the_archive_size_is_stated_for_every_chart(self):
        page = self.read("trending/index.html")
        self.assertIn("Denominator:", page)
        self.assertIn("Window:", page)


class TestStructuredDataClassification(ProductFixture):
    """Machine-readable classification must match what the page shows."""

    def test_article_section_is_the_topic_not_the_feed(self):
        page = self.read("events/e1.html")
        section = re.search(r'"articleSection":\s*"([^"]*)"', page)
        self.assertIsNotNone(section)
        self.assertIn("Semiconductors", section.group(1))
        self.assertNotEqual(section.group(1), "tech")

    def test_the_feed_category_is_the_topic_not_the_feed_label(self):
        feed = self.read("feed.xml")
        self.assertIn("<category>Semiconductors", feed)
        self.assertNotIn("<category>tech</category>", feed)

    def test_the_unclassified_event_agrees_across_page_markup_and_feed(self):
        page = self.read("events/e3.html")
        section = re.search(r'"articleSection":\s*"([^"]*)"', page)
        self.assertEqual(section.group(1), "Unclassified")
        self.assertIn("<category>Unclassified</category>", self.read("feed.xml"))


class TestCorrections(ProductFixture):
    def test_the_corrections_page_exists_and_explains_itself(self):
        page = self.read("corrections/index.html")
        self.assertIn("How to report", page)
        self.assertIn("no form", page.lower())

    def test_the_footer_links_it_from_every_page(self):
        for rel in ("index.html", "events/e1.html", "briefs/nvidia.html"):
            self.assertIn('href="/corrections/"', self.read(rel), rel)

    def test_the_report_link_lands_on_a_real_tracker_with_the_page_prefilled(self):
        page = self.read("briefs/nvidia.html")
        found = re.search(r'href="(https://github\.com/[^"]*issues/new[^"]*)"', page)
        self.assertIsNotNone(found)
        self.assertIn("briefs", found.group(1))

    def _report_query(self, rel: str) -> dict:
        from urllib.parse import parse_qs, urlsplit
        page = self.read(rel)
        found = re.search(r'href="(https://github\.com/[^"]*issues/new[^"]*)"', page)
        self.assertIsNotNone(found, rel)
        return parse_qs(urlsplit(found.group(1).replace("&amp;", "&")).query)

    def test_the_issue_carries_the_page_title_and_the_label(self):
        q = self._report_query("briefs/nvidia.html")
        self.assertIn("Nvidia's risk has moved from demand to Washington", q["title"][0])
        self.assertEqual(q["labels"], ["correction"])

    def test_the_issue_body_names_the_page_and_what_to_describe(self):
        q = self._report_query("events/e1.html")
        self.assertIn("https://sift.example.com/events/e1", q["body"][0])
        self.assertIn("What is wrong:", q["body"][0])
        self.assertIn("figure / date / company / link", q["body"][0])

    def test_the_corrections_page_opens_a_prefilled_issue_not_an_empty_one(self):
        from urllib.parse import parse_qs, urlsplit
        page = self.read("corrections/index.html")
        hrefs = re.findall(r'href="(https://github\.com/[^"]*issues/new[^"]*)"', page)
        self.assertTrue(hrefs)
        q = parse_qs(urlsplit(hrefs[0].replace("&amp;", "&")).query)
        self.assertTrue(q["title"][0].strip())
        self.assertIn("Page URL", q["body"][0])
        self.assertEqual(q["labels"], ["correction"])

    def test_a_single_unlocated_figure_is_reported_in_the_singular(self):
        page = self.read("briefs/nvidia.html")
        self.assertIn("could not be located in this dossier's dispatches and is listed", page)
        # the sentence stops at the dossier: the page did not search the corpus
        self.assertNotIn("could not be located in the archive", page)

    def test_the_corrections_page_href_escapes_its_query_separators(self):
        """The generic link is injected with `|safe`, so it skips autoescaping.

        Raw `&` in an attribute is tolerated by browsers and rejected by HTML
        validators; the separators must be `&amp;`, once, and the parameters
        must survive the escape.
        """
        from urllib.parse import parse_qs, urlsplit
        page = self.read("corrections/index.html")
        hrefs = re.findall(r'href="(https://github\.com/[^"]*issues/new[^"]*)"', page)
        self.assertTrue(hrefs)
        href = hrefs[0]
        self.assertNotRegex(href, r"&(?!amp;)")          # no bare separator
        self.assertNotIn("&amp;amp;", href)              # not escaped twice
        query = parse_qs(urlsplit(href.replace("&amp;", "&")).query)
        self.assertEqual(sorted(query), ["body", "labels", "title"])
        self.assertEqual(query["labels"], ["correction"])

    def test_every_page_level_report_href_is_escaped_too(self):
        for rel in ("events/e1.html", "briefs/nvidia.html"):
            page = self.read(rel)
            href = re.search(r'href="(https://github\.com/[^"]*issues/new[^"]*)"', page).group(1)
            self.assertNotRegex(href, r"&(?!amp;)", rel)
            self.assertNotIn("&amp;amp;", href, rel)


class TestMethodologyWording(ProductFixture):
    def test_methodology_describes_an_automated_pipeline(self):
        page = self.read("methodology/index.html")
        self.assertIn("AI-assisted", page)
        self.assertNotIn("checked by an editor", page)

    def test_methodology_names_the_only_review_labels_in_use(self):
        page = self.read("methodology/index.html")
        self.assertIn("Auto-published", page)
        self.assertIn("AI-assisted analysis", page)

    def test_methodology_calls_the_figure_gate_an_audit_not_a_veto(self):
        """Acceptance finding: the copy claimed a blocking check that only reports."""
        page = self.read("methodology/index.html")
        self.assertIn("It reports; it does not block publication", page)
        self.assertNotIn("No model output reaches a page without passing them", page)

    def test_methodology_states_what_the_ledger_does_not_cover(self):
        page = self.read("methodology/index.html")
        self.assertIn("not dates", page)
        self.assertIn("bare counts", page)

    def test_methodology_explains_the_gap_between_rows_and_rendered_events(self):
        page = self.read("methodology/index.html")
        self.assertIn("render-time counts", page)


class TestUnchangedContracts(ProductFixture):
    """P0 work must not cost the site the things that already worked."""

    def test_canonical_survives_on_a_deep_page(self):
        self.assertIn('rel="canonical" href="https://sift.example.com/briefs/nvidia"',
                      self.read("briefs/nvidia.html"))

    def test_the_sources_anchor_still_resolves(self):
        self.assertIn('id="sources"', self.read("briefs/nvidia.html"))

    def test_sitemap_and_feeds_are_still_written(self):
        for rel in ("sitemap.xml", "feed.xml", "atom.xml"):
            self.assertTrue((self.out / rel).is_file(), rel)
        self.assertIn("/briefs/nvidia", self.read("sitemap.xml"))

    def test_historical_event_urls_are_unchanged(self):
        self.assertTrue((self.out / "events" / "e1.html").is_file())

    def test_the_data_pages_collapse_to_one_column_on_phones(self):
        css = self.read("index.html")
        self.assertIn(".two-up{grid-template-columns:1fr!important", css)


class TestStandaloneSearchIndex(ProductFixture):
    def test_search_index_is_a_root_asset_covering_every_rendered_event(self):
        path = self.out / "search-index.json"
        self.assertTrue(path.is_file())
        rows = json.loads(path.read_text(encoding="utf-8"))
        indexed = {row["id"] for row in rows}
        rendered = {p.stem for p in (self.out / "events").glob("*.html")}
        self.assertEqual(indexed, rendered)
        self.assertEqual(len(rows), len(indexed))
        required = {"id", "title", "summary", "topic", "topic_label",
                    "source", "date", "entities", "companies"}
        self.assertTrue(all(required <= row.keys() for row in rows))

    def test_search_index_is_not_inlined_into_the_homepage(self):
        home = self.read("index.html")
        self.assertNotIn("searchIndex", home)
        self.assertNotIn("search_json", home)

    def test_search_index_has_an_explicit_json_content_type(self):
        headers = (self.out / "_headers").read_text(encoding="utf-8")
        self.assertIn("/search-index.json\n  Content-Type: application/json; charset=utf-8", headers)


class TestSearchIndexInvariant(unittest.TestCase):
    def test_mismatched_index_and_rendered_ids_fail_the_build(self):
        with self.assertRaisesRegex(RuntimeError, "ID mismatch"):
            _assert_search_index_matches_rendered([{"id": "a"}], ["a", "b"])

    def test_duplicate_index_ids_fail_the_build(self):
        with self.assertRaisesRegex(RuntimeError, "duplicate event IDs"):
            _assert_search_index_matches_rendered([{"id": "a"}, {"id": "a"}], ["a"])

    def test_matching_ids_pass(self):
        _assert_search_index_matches_rendered([{"id": "b"}, {"id": "a"}], ["a", "b"])


class TestArchiveExplorer(ProductFixture):
    def test_latest_page_loads_the_standalone_index_not_inline_events(self):
        page = self.read("latest/index.html")
        self.assertIn('data-index-url="/search-index.json"', page)
        self.assertIn("Loading the archive index", page)
        self.assertNotIn('id="archiveResults"><article', page)

    def test_latest_page_exposes_all_shareable_filters_and_states(self):
        page = self.read("latest/index.html")
        for control in ("archiveTopic", "archiveCompany", "archiveFrom",
                        "archiveTo", "archiveSort"):
            self.assertIn('id="' + control + '"', page)
        for state_id in ("archiveEmpty", "archiveError", "archiveRetry"):
            self.assertIn('id="' + state_id + '"', page)
        self.assertIn("does not silently fall back", page)

    def test_latest_restores_and_replaces_url_query_state(self):
        page = self.read("latest/index.html")
        self.assertIn("new URLSearchParams(location.search)", page)
        self.assertIn("history.replaceState", page)
        for key in ("q", "topic", "company", "from", "to", "sort"):
            self.assertIn("params.set('" + key + "'", page)

    def test_facet_all_option_counts_respect_other_active_filters(self):
        page = self.read("latest/index.html")
        self.assertIn("var topicTotal=rows.filter(function(row){return matches(row,'topic');}).length", page)
        self.assertIn("var companyTotal=rows.filter(function(row){return matches(row,'company');}).length", page)
        self.assertIn("firstLabel+' ('+totalCount+')'", page)

    def test_invalid_facets_dates_and_sort_are_cleared(self):
        page = self.read("latest/index.html")
        self.assertIn("unknown topic filter was cleared", page)
        self.assertIn("unknown company filter was cleared", page)
        self.assertIn("invalid start date was cleared", page)
        self.assertIn("unknown sort order was reset", page)

    def test_unclassified_is_a_real_topic_facet_without_a_silent_default(self):
        # Unclassified rows are indexed with topic="unknown" and the label
        # "Unclassified", so the facet exists without a fallback. A row that
        # lost its topic is a broken payload: loadIndex rejects it and the page
        # shows the failure state rather than filing it under "unclassified".
        page = self.read("latest/index.html")
        self.assertIn("function topicOf(row){return row.topic;}", page)
        self.assertIn("row.topic_label||'Unclassified'", page)
        self.assertIn("row&&row.id&&row.topic", page)
        self.assertIn("Index rows are missing required fields", page)
        self.assertNotIn("row.topic||'unclassified'", page)

    def test_archive_has_loading_failure_and_empty_result_copy(self):
        page = self.read("latest/index.html")
        self.assertIn("No dispatches match these filters", page)
        self.assertIn("archive index could not be loaded", page)
        self.assertIn("full-archive search is unavailable", page)

    def test_mobile_layout_and_reduced_motion_are_defined(self):
        page = self.read("latest/index.html")
        self.assertIn("@media(max-width:420px)", page)
        self.assertIn("@media(prefers-reduced-motion:reduce)", page)

    def test_filter_and_sort_runtime_is_measured(self):
        page = self.read("latest/index.html")
        self.assertIn("performance.now()", page)
        self.assertIn("Filter + sort", page)

    def test_inline_javascript_parses_in_node_when_available(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is not installed in this environment")
        soup = BeautifulSoup(self.read("latest/index.html"), "html.parser")
        source = "\n;\n".join(
            tag.get_text() for tag in soup.find_all("script") if not tag.get("src")
        )
        path = Path(self.tmp.name) / "latest-inline.js"
        path.write_text(source, encoding="utf-8")
        result = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_global_search_submits_to_latest_with_query_parameter(self):
        home = self.read("index.html")
        self.assertIn("location.href='/latest/?q='+encodeURIComponent", home)
        self.assertNotIn("sessionStorage", home)

    def test_global_search_keeps_existing_latest_facets_when_submitted(self):
        latest = self.read("latest/index.html")
        self.assertIn("location.pathname==='/latest/'", latest)
        self.assertIn("input.dispatchEvent(new Event('input'))", latest)



class TestSearchIndexPageCrossCheck(ProductFixture):
    def test_facet_combinations_match_independent_event_page_traversal(self):
        report = verify_search_index(self.out)
        self.assertEqual(report["indexed_events"], report["rendered_event_pages"])
        self.assertGreater(report["facet_combinations_checked"], 0)
        self.assertGreater(report["index_gzip_bytes_level_9"], 0)
        dates = sorted({
            row["date"] for row in json.loads(
                (self.out / "search-index.json").read_text(encoding="utf-8")
            ) if row["date"]
        })
        expected_windows = 1 + 2 * len(dates) + len(dates) * (len(dates) + 1) // 2
        self.assertEqual(report["date_windows"], expected_windows)

    def test_event_pages_expose_facet_metadata_for_independent_verification(self):
        page = self.read("events/e1.html")
        self.assertIn('class="event-search-metadata"', page)
        self.assertIn('data-topic="chips"', page)
        self.assertIn('data-date="2026-12-01"', page)
        self.assertIn('data-company-slug="nvidia"', page)


if __name__ == "__main__":
    unittest.main()
