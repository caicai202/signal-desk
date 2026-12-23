"""Static site generator — SEO-first HTML, no JS build step required."""
from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..storage import Brief, Database, Entity, Event, EventEntity


# Transparency pages. Required by advertising programmes and useful to readers.
# Plain and factual on purpose: no marketing copy, no invented promises.
STATIC_PAGES = {
    "about": {
        "path": "/about/",
        "title": "About Signal Desk",
        "kicker": "About",
        "lede": "Signal Desk is a searchable archive of business dispatches in the AI industry: financings, launches, executive moves, chip policy and the deals behind them.",
        "sections": [
            {"heading": "What we publish", "paragraphs": [
                "Each dispatch is one discrete event, a link to the publisher that reported it, and a one-line editorial note explaining what is actually at stake. We do not republish articles. Headlines are collected from a fixed set of thirty-odd business and technology publishers, checked against a source-quality gate, and deduplicated by story rather than by URL.",
                "Events are grouped into dossiers by company, person and topic once there is enough coverage to justify a page. The Analysis section carries longer original write-ups on the entities with the deepest archive; those are written from the recorded events, not from wire copy.",
            ]},
            {"heading": "What we are not", "paragraphs": [
                "This is not a newsroom and we do not do original reporting. It is not investment advice, and nothing here should be read as a recommendation to buy or sell a security. Where a headline is a rumour or an unconfirmed report, the dispatch says so.",
            ]},
            {"heading": "How often it updates", "paragraphs": [
                "The archive is rebuilt every day at 06:30 UTC. Older entries are kept, so the dossiers accumulate history instead of resetting each morning. Corrections are made by updating the entry in place.",
            ]},
        ],
    },
    "privacy": {
        "path": "/privacy/",
        "title": "Privacy Policy",
        "kicker": "Privacy",
        "lede": "A short, plain account of what this site collects. The answer is: very little.",
        "sections": [
            {"heading": "Data you give us", "paragraphs": [
                "Signal Desk has no accounts, no registration, no comments and no stored newsletter submissions. The search box runs entirely in your browser; nothing you type into it is sent to us.",
            ]},
            {"heading": "Technical logs", "paragraphs": [
                "The site is served through Cloudflare. Like any web host, Cloudflare may process your IP address, browser type and requested URL in order to deliver pages and block abuse. We do not run first-party analytics and we do not set our own tracking cookies.",
            ]},
            {"heading": "Third-party advertising", "paragraphs": [
                'We display advertising served by Google AdSense. Google and its partners may use cookies, including the DART cookie, to serve ads based on your visits to this and other websites. You can opt out of personalised advertising at <a href="https://adssettings.google.com">Google Ads Settings</a>, learn more at <a href="https://www.aboutads.info">aboutads.info</a>, and read <a href="https://policies.google.com/privacy">Google\'s privacy policy</a>, which governs that data.',
                "We do not sell personal information and we do not share a reader list with advertisers — there is no reader list to share.",
            ]},
            {"heading": "Your choice in the EEA, UK and Switzerland", "paragraphs": [
                "Advertising is not yet being served on this site — Google's review of it is still in progress — so at the time of writing no advertising cookie is set for any visitor, in any country.",
                "Once ads begin serving, a visitor from the European Economic Area, the United Kingdom or Switzerland will see a consent message before any advertising cookie is set. It asks whether you agree to personalised advertising and offers three options side by side: accept, reject, or manage individual purposes. Rejecting is a single click and is given the same weight as accepting — nothing is pre-ticked and no dark pattern nudges you the other way.",
                'The choice is remembered but not permanent. The message can be reopened — when you return in a fresh browser session, or after clearing cookies — and you can switch either way. If you reject, you will still see advertising on this site, but it is served without personalised targeting.',
                'This message is delivered by Google\'s certified consent management platform, which is also the system that records and honours your decision on our behalf.',
            ]},
            {"heading": "Changes and questions", "paragraphs": [
                'If this policy changes we will update this page. Questions about it can be sent through the <a href="/contact/">contact page</a>.',
            ]},
        ],
    },
    "contact": {
        "path": "/contact/",
        "title": "Contact",
        "kicker": "Contact",
        "lede": "Corrections, source questions and removal requests are welcome.",
        "sections": [
            {"heading": "Get in touch", "paragraphs": [
                'The fastest route is to open an issue on our public repository: <a href="https://github.com/caicai202/signal-desk/issues">github.com/caicai202/signal-desk/issues</a>. Issues are public, so please do not include private information there.',
            ]},
            {"heading": "Corrections", "paragraphs": [
                'If a dispatch misstates a fact, links to the wrong publisher, or attributes an event to the wrong company, use the <a href="/corrections/">corrections page</a> — it opens a public issue with the page URL already filled in. We fix the underlying entry so the change also appears in the relevant dossier.',
            ]},
            {"heading": "Advertising and policy enquiries", "paragraphs": [
                "Use the same issue tracker and mark the issue as an enquiry. We read every issue and reply within a few days.",
            ]},
        ],
    },
    "advertise": {
        "path": "/advertise/",
        "title": "Work with Signal Desk",
        "kicker": "Advertising",
        "lede": "Who reads this archive, what can be bought, and the three things that are not for sale.",
        "sections": [
            {"heading": "Who reads it", "paragraphs": [
                "Signal Desk is read by people who track AI deals for a living: founder's-office and corporate-development teams, hardware and cloud procurement, and analysts who need a dated record of who launched, raised and shipped what. The audience is small and specific rather than large and general — that is the point of the site, and it is why an advertiser here is buying attention from people already looking for a supplier.",
            ]},
            {"heading": "What can be bought", "paragraphs": [
                "<strong>Display advertising.</strong> Standard IAB placements served through Google AdSense, alongside the archive. Rates are set by the auction; no direct negotiation is needed and no insertion order is signed.",
                "<strong>A labelled sponsor slot.</strong> One named sponsor per week on the dispatch index and the weekly brief, clearly marked as a sponsor and shown separately from the editorial list. Suited to a product whose buyer is the reader — inference capacity, data tooling, compliance and diligence software.",
                "<strong>Dataset licensing.</strong> The event record — date, company, category, amount where parsed, and the publisher link for each entry — can be licensed as CSV for internal research. It is the same record that builds the public pages, not a separate feed.",
            ]},
            {"heading": "What is not for sale", "paragraphs": [
                "Coverage. A sponsor cannot commission a dispatch, buy a place in an analysis, or have a story removed. The source list and the publish gate are the same for every event, sponsored or not.",
                "A verdict. No payment changes a ranking, a headline, or the conclusion of an analysis page.",
                "Reader data. There is no reader list to rent, and no first-party tracking to target against.",
            ]},
            {"heading": "How to start", "paragraphs": [
                'Send the enquiry through the <a href="/contact/">contact page</a> with the format you are interested in and the dates you have in mind. Replies come within a few days; there is no rate card to download and no sales sequence after the first reply.',
            ]},
        ],
    },
    "corrections": {
        "path": "/corrections/",
        "title": "Corrections",
        "kicker": "Corrections",
        "lede": "How to report a mistake, what happens to it, and what this site can and cannot fix.",
        "sections": [
            {"heading": "How to report a mistake", "paragraphs": [
                'Every dispatch, dossier and deep dive carries a <strong>Report an error</strong> link that opens a public issue on the repository with the page title and URL already filled in. If you are here without one of those pages, this is the same form: {report_link}. Issues are public — please do not put private information in one.',
                'The link is the whole mechanism. There is no form on this site and no inbox behind it, so nothing you type is silently dropped: a correction exists once it is filed, and is answered in the same place.',
            ]},
            {"heading": "What we can fix", "paragraphs": [
                "<strong>A wrong fact in a dispatch.</strong> If the publisher reported something different, the entry is amended and, where the dispatch became wrong rather than merely thin, it is withdrawn from publication.",
                "<strong>A wrong link or publisher.</strong> A dispatch that points at the wrong article, or credits the wrong outlet, is re-pointed or removed.",
                "<strong>A wrong entity link.</strong> A story filed to the wrong company, person or topic is re-filed, and the dossier it was polluting is rebuilt on the next run.",
                "<strong>A bad deep dive.</strong> Analysis is machine synthesis, so it can be confidently wrong. A challenged passage is either corrected against the record or cut.",
            ]},
            {"heading": "What we cannot fix", "paragraphs": [
                "We cannot correct the original publisher's article, and we do not host it — corrections there belong to them.",
                "We cannot make a story disappear. Coverage is not for sale and removal requests are only honoured when the underlying reporting has been retracted or the entry is factually wrong about a person.",
                "We cannot promise the correction is instant. The archive is rebuilt on a daily schedule, so a fix lands in the next build rather than the moment it is filed.",
            ]},
            {"heading": "What a correction does not change", "paragraphs": [
                "A correction never changes a ranking, a headline's position, or the conclusion of an analysis page. If the argument survives the corrected fact, it stays; if it does not, the page is rebuilt against the amended record.",
                "Corrections are not sponsored, and no sponsor sees one before it is filed.",
            ]},
        ],
    },
    "methodology": {
        "path": "/methodology/",
        "title": "How this archive is built",
        "kicker": "Methodology",
        "lede": "Where the events come from, what we filter out, how the analysis is written, and what we get wrong.",
        "sections": [
            {"heading": "Sources", "paragraphs": [
                "A dispatch is one item in the archive. The data layer and build logs use the term “event” for that same unit. Reader-facing page counts use “dispatch” instead.",
                "Events are collected from a fixed list of thirty-odd business and technology publishers, plus targeted searches of aggregated news feeds. The list lives in the repository and changes by pull request, not by whim. Every dispatch links to the publisher that reported it — we do not republish their articles, and a dispatch that only repeats a headline without adding anything is not published at all.",
                "Aggregated feeds contain a long tail of rewritten press releases and content farms. A source-quality gate checks each item against a publisher allow-list and a block-list before it can enter the archive; anything whose publisher cannot be resolved is held rather than waved through.",
            ]},
            {"heading": "What gets excluded", "paragraphs": [
                "Consumer product launches, celebrity and lifestyle coverage, opinion columns, and stories whose only AI connection is a mention are dropped. Entities are only given their own dossier page after at least two tracked events, because a one-event page is thin content that helps nobody.",
                "An event is published only when the editorial line is specific to that story. Category filler — the sentence that would be equally true of any financing round — is rejected, and the entry stays in the draft queue.",
            ]},
            {"heading": "How the analysis is written", "paragraphs": [
                "Analysis pages are <strong>AI-assisted</strong>. A language model drafts them from the tracked events alone — it is given our own event list and the editorial line attached to each one, never the open web — and the draft is then put through automated gates before publication.",
                "Those gates are mechanical, and they are checkable in a narrower sense than a fact-check. The figure gate reads each number in a draft against the text of the dispatches behind the page. A dispatch has to carry that number — same figure, same unit, so <em>$50 billion</em> and <em>$50B</em> count as one — before it can be cited at all; where several dispatches carry it, the wording of the clause the figure sits in decides which one. Every figure that can be placed is printed on the page next to the dispatch that carries it. A figure the record cannot support is printed as unlocated rather than pinned on a plausible neighbour.",
                "What that gate is <em>not</em> is a veto, and it is not reading everything a page asserts. It reports; it does not block publication. It covers money, percentages and magnitudes — not dates, and not bare counts such as a page's own tally of tracked events. A reader who wants to check a date or a count has to open the dispatches, which is why they are linked. A headline that repeats a category sentence rather than saying anything about the specific story is refused, and the entry stays in the draft queue.",
                "What does <em>not</em> happen is a human fact-check. Nothing on this site has been reviewed line by line by a person, and the pages do not claim otherwise. That is a real limitation, and saying it is more useful than implying a review that does not exist.",
                "A dossier is only written once an entity carries at least five dispatches. Below that line the argument would be a guess dressed as a trend, so the page is held until the archive catches up — the company page stays live in the meantime.",
                "Signal Desk does not do original reporting. Facts are whatever the linked dispatches record; the argument that connects them is machine synthesis, and where a claim is an inference rather than a recorded fact the page marks it as such.",
            ]},
            {"heading": "Review status", "paragraphs": [
                "Pages are labelled by what actually happened to them, and there are only two labels in use today: <strong>Auto-published</strong> (a dispatch that passed the source, topic and boilerplate gates) and <strong>AI-assisted analysis</strong> (a deep dive synthesised from the record and audited by the figure gate described above, which reports the numbers it cannot place rather than blocking the page).",
                "Editorially reviewed is not a label this site uses, because there is no human review step to back it. If that changes, the label will appear only on pages whose review is recorded, not site-wide.",
            ]},
            {"heading": "Numbers on the data pages", "paragraphs": [
                "The data pages count events in this archive, not events in the world. A quiet month can mean a quiet month or a month when a feed was unreachable; financing totals are parsed from headline text and are a floor, not a census. Every row links to the dispatches behind it so a reader can check the arithmetic before citing it.",
                "The counts are render-time counts, not the database's row count. A published row that fails today's source and topic gates is kept in the database — so the judgement can be revisited — but is not rendered, which is why the archive page and the table here carry the same total while the table behind them holds a few more rows.",
            ]},
            {"heading": "Corrections", "paragraphs": [
                'Mistakes are fixed in the underlying record, which then reappears corrected in the dossier and the data pages. The reporting route and the rules behind it are on the <a href="/corrections/">corrections page</a>; corrections are noted in the entry rather than silently overwritten.',
            ]},
            {"heading": "Independence and funding", "paragraphs": [
                "The site is supported by display advertising and, where a page says so, by a named sponsor. Sponsors do not see coverage before publication, cannot commission an analysis, and are never described as endorsing a conclusion. Advertising is labelled, and no payment changes a ranking, a headline or a verdict.",
            ]},
        ],
    },
}


# Hard ceiling for a single deployed file. Cloudflare Pages refuses an entire
# upload when one file exceeds 25 MiB, with no way to raise it, so one oversized
# image blocks every deploy of the site until somebody notices. The fetch path
# refuses new ones (src/pipeline/images.py), but the archive is cached: an image
# stored before that guard existed — or by a run that raced it — would keep
# failing every subsequent deploy. Leaving it out of the build makes the archive
# self-healing instead of self-poisoning. 20 MiB under a 25 MiB wall leaves room
# for the count being in MiB rather than bytes.
MAX_PUBLISH_BYTES = 20 * 1024 * 1024


def _assert_search_index_matches_rendered(search_index: list[dict], rendered_event_ids: list[str]) -> None:
    """Fail the build unless the standalone index covers each rendered event once."""
    index_ids = [str(row.get("id", "")) for row in search_index]
    rendered_ids = [str(event_id) for event_id in rendered_event_ids]
    if len(index_ids) != len(set(index_ids)):
        raise RuntimeError("search index contains duplicate event IDs")
    if len(rendered_ids) != len(set(rendered_ids)):
        raise RuntimeError("rendered event pages contain duplicate IDs")
    if set(index_ids) != set(rendered_ids):
        missing = sorted(set(rendered_ids) - set(index_ids))
        extra = sorted(set(index_ids) - set(rendered_ids))
        raise RuntimeError(
            "search index/rendered event ID mismatch: "
            f"missing from index={missing[:10]}, not rendered={extra[:10]}"
        )


def _copy_publishable_images(src: Path, dst: Path) -> list[str]:
    """Copy src into dst, skipping files Cloudflare Pages would reject.

    Returns the names left out so the build log says which ones, rather than
    leaving a later `wrangler pages deploy` to report the limit with no file.
    """
    skipped: list[str] = []
    for path in sorted(p for p in src.rglob("*") if p.is_file()):
        if path.stat().st_size > MAX_PUBLISH_BYTES:
            skipped.append(path.name)
            continue
        target = dst / path.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    return skipped


def pretty_path(rel: str) -> str:
    """The public URL for a generated .html file.

    Cloudflare Pages serves `events/abc.html` at `/events/abc` and 308-redirects
    `/events/abc.html` to it. Files keep their .html names (that is what Pages
    maps from), but every URL we emit — links, canonical, sitemap, feeds —
    must be the extensionless form or we hand every visitor and crawler an
    extra hop.
    """
    if rel == "index.html":
        return "/"
    if rel.endswith("/index.html"):
        return "/" + rel[: -len("index.html")]
    if rel.endswith(".html"):
        return "/" + rel[: -len(".html")]
    return "/" + rel


def page_url(*parts: str) -> str:
    """Build an internal page URL from path segments. Never adds .html.

    Templates use this instead of hand-written paths so a future page type
    cannot silently reintroduce the suffix.
    """
    segments = [str(p).strip("/") for p in parts if str(p).strip("/")]
    return "/" + "/".join(segments) if segments else "/"


# One place that maps an entity kind to its URL directory and its listing.
# A new kind added here is automatically routed; an unknown kind falls back to
# topics rather than inventing a directory that nothing links to.
KIND_DIRS = {
    "company": "companies",
    "person": "people",
    "topic": "topics",
    "product": "products",
}

# The two things called "topics" are not the same thing, so they get different
# words. This map names the dossier directories: a topic dossier is a page that
# accumulates the dispatches filed under one entity (GPU, Israel, Beijing). The
# content classification printed on events and counted on /trending/ and /data/
# keeps the plain word "Topics". Renaming here changes the page title and the
# cross-directory links as well, which is the point: one concept, one name.
KIND_LABELS = {
    "companies": "Companies",
    "people": "People",
    "topics": "Topic dossiers",
    "products": "Products",
}


# Directory pages are otherwise identical, so the sentence that explains a
# directory lives here rather than in the template. Only topics carries one:
# it is the directory a reader is most likely to confuse with the content
# classification.
LISTING_LEDE = {
    "topics": (
        "Each dossier collects the dispatches filed under one topic — GPU, "
        "Israel, Beijing. These are entities, not the content topics counted on "
        "the home page and in Trends: a story carries one content topic, but it "
        "can sit in several dossiers."
    ),
}

# The meta description of a directory page. Without one, every directory shipped
# the site description verbatim, which made /companies/ and /topics/ duplicates
# in a search result. Written per directory, from what the directory actually
# holds; `products` is deliberately absent and keeps the site description,
# because those pages are only emitted when product dossiers are enabled.
LISTING_DESCRIPTION = {
    "companies": (
        "Companies in the Signal Desk archive: the AI businesses with enough "
        "dispatches to hold a dossier of their own — funding, launches, people "
        "and policy, each dispatch dated and sourced."
    ),
    "people": (
        "People in the Signal Desk archive: executives, researchers and "
        "officials whose moves it follows. A dossier opens once there are "
        "enough dispatches to fill one."
    ),
    "topics": (
        "Topic dossiers: entity-level pages that collect every dispatch filed "
        "under one topic — GPU, Israel, Beijing. These are entities, not the "
        "content topics counted on the home page and in Trends."
    ),
}


def entity_path(entity) -> str:
    """Canonical URL for a company / person / topic / product dossier."""
    folder = KIND_DIRS.get(getattr(entity, "kind", ""), KIND_DIRS["topic"])
    return page_url(folder, entity.slug)


def renders_page(kind: str, event_count: int, publish_products: bool = False) -> bool:
    """The single predicate deciding whether an entity has a dossier page.

    Previously `count >= 2` was re-implemented in five places (event-page tags,
    co-occurring links, the entity loop, three listings, the sitemap). Adding a
    kind that is stored but not published — products, while
    `entity_rules.publish_products` is false — would have made those copies
    disagree and produced links to pages that do not exist.

    A product additionally needs the publication switch: the classification is
    allowed to be right while the page is still withheld.
    """
    if event_count < 2:
        return False
    if kind == "product" and not publish_products:
        return False
    return True


def sitemap_priority(path: str) -> str:
    """Crawl hint that matches what the site is actually selling.

    Original analysis and the data pages are the assets that can rank and that
    a reviewer should land on first; individual dispatches are supporting
    evidence, so they rank last and a crawler budgeting its way through the
    file spends that budget on the pages with a reason to exist.
    """
    if path == "/":
        return "1.0"
    if path.startswith("/briefs"):
        return "0.9"
    if path.startswith("/data"):
        return "0.8"
    if path.startswith(("/companies", "/people", "/topics", "/products")):
        return "0.6"
    if path.startswith("/events/"):
        return "0.4"
    return "0.5"


# ---- Sitemap inclusion policy -------------------------------------------
# A sitemap is a promise — "these are the pages worth indexing" — not an
# inventory dump. Measured on 2026-12-06, 119 of 162 submitted URLs were
# dispatches averaging 295 words of visible text, against 11 analyses averaging
# 1,062. Submitting all of them tells Google the archive of restatements and the
# analyses are peers, and the archive wins on volume. So:
#   * analyses, listings and transparency pages are always listed;
#   * a dossier must carry at least this many words of real text to be listed;
#   * dispatches are never listed. They stay reachable — every dossier links
#     its own — but they no longer compete for crawl budget.
MIN_HUB_WORDS = 250

# How many days of the *prior* 30-day window must actually have been collected
# before "last 30 days vs the 30 before" is printed at all. Below this the prior
# count is zero because the archive did not exist yet, and a comparison against
# nothing renders as growth. 20 of 30 days is the point where the prior window
# is mostly real; the exact number matters less than the fact that it is stated
# and cannot be inherited accidentally from a young archive.
MIN_BASELINE_DAYS = 20

# Where the brand assets the site publishes actually live. A module constant so
# the build can be pointed at an empty directory in tests: the "logo is missing"
# path has to be exercised, and deleting the real asset to do it is not a test.
BRAND_DIR = Path(__file__).resolve().parents[2] / "brand"

_MAIN_BLOCK = re.compile(r"(?s)<main\b.*?</main>")
_DROP_BLOCKS = re.compile(r"(?s)<(script|style)\b.*?</\1>")
_TAGS = re.compile(r"<[^>]+>")
_WORDS = re.compile(r"\b[A-Za-z][A-Za-z']+\b")


def visible_words(path: Path) -> int:
    """Words of readable text inside <main>, ignoring chrome and scripts.

    Counting the whole document would have flattered thin pages: navigation and
    footer copy alone are worth ~250 words here. Fall back to the whole file
    only when a template has no <main>, so a new template can never silently
    pass as long-form.
    """
    try:
        html = path.read_text(encoding="utf-8")
    except OSError:
        return 0
    block = _MAIN_BLOCK.search(html)
    body = block.group(0) if block else html
    text = _TAGS.sub(" ", _DROP_BLOCKS.sub(" ", body))
    return len(_WORDS.findall(text))


ADS_TXT_AUTHORITY = "f08c47fec0942fa0"  # Google's certification authority id


def ads_txt_line(adsense: dict) -> str | None:
    """The ads.txt record AdSense requires — or None while monetisation is off.

    Emitted only for a real publisher ID. A file claiming `ca-pub-000…` is
    worse than no file: it tells ad buyers the inventory is authorised when it
    is not, which is exactly what gets an account flagged.
    """
    adsense = adsense or {}
    publisher = str(adsense.get("publisher_id") or "")
    if not adsense.get("enabled") or not publisher:
        return None
    if "0000000000000000" in publisher:
        return None
    bare = publisher[len("ca-"):] if publisher.startswith("ca-") else publisher
    if not bare.startswith("pub-"):
        return None
    return f"google.com, {bare}, DIRECT, {ADS_TXT_AUTHORITY}\n"


# Rows removed by a cleanup merge leave a URL behind, and the dossier they were
# merged into is the honest destination for it. Written as paths, not keys,
# because the retired slug is not a row the renderer knows about any more.
RETIRED_URLS: dict[str, str] = {
    # `/companies/huangs` shipped as a company called "Huang's" — Jensen
    # Huang's possessive. Both apostrophe spellings merged into the person.
    "/companies/huangs": "/people/jensen-huang",
    # Starlink merged into SpaceX: same company, and the two dispatches it had
    # were not enough for a dossier of its own.
    "/companies/starlink": "/companies/spacex",
}


def dossier_redirects(dossiers) -> list[str]:
    """`_redirects` lines that keep a renamed dossier at its old address.

    A dossier's URL carries its kind, so a correction (`Lutnick` from companies
    to people) retires a URL that was already crawled. `dossiers` is
    (kind, slug) pairs; only rows whose kind is not "company" need a line,
    because /companies/ was the path the extractor used to default to.
    """
    lines = [
        f"{source} {target} 301" for source, target in RETIRED_URLS.items()
    ]
    for kind, slug in dossiers:
        folder = KIND_DIRS.get(kind, KIND_DIRS["topic"])
        if folder == "companies":
            continue
        lines.append(f"/companies/{slug} /{folder}/{slug} 301")
    return lines


_AMOUNT_RE = re.compile(r"\$\s?([\d,.]+)\s*(billion|million|bn|mn|[bm])\b", re.I)


def parse_amount_musd(text: str) -> float | None:
    """Headline money in USD millions. A floor parsed from prose, not a census."""
    match = _AMOUNT_RE.search(text or "")
    if not match:
        return None
    try:
        value = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    unit = match.group(2).lower()
    return value * 1000 if unit.startswith("b") else value


def _naive(value):
    return value.replace(tzinfo=None) if value is not None and value.tzinfo else value


def _first_paragraph(body: str) -> str:
    """The verdict line a brief opens with, for index teasers."""
    for chunk in re.split(r"\n\s*\n", (body or "").strip()):
        text = " ".join(line.strip() for line in chunk.splitlines() if line.strip())
        if text and not text.endswith((".", "!", "?", ":", ";")) and len(text) < 70:
            continue  # a heading, not the opening
        if text:
            return text
    return ""


def _funding_context(events, entities_by_event, now_naive, months: int = 9) -> dict:
    """Monthly financing totals and the largest rounds in the archive.

    Amounts are parsed from headline text, so this is a floor: a round reported
    without a figure in the headline simply does not appear.
    """
    from collections import defaultdict

    rounds: list[dict] = []
    for ev in events:
        amount = parse_amount_musd(ev.title or "")
        if amount is None:
            continue
        companies = [e.name for e in entities_by_event.get(ev.id, []) if e.kind == "company"]
        rounds.append({"event": ev, "amount": amount, "company": companies[0] if companies else ""})

    buckets: dict[str, dict] = {}
    for i in range(months - 1, -1, -1):
        month = (now_naive.replace(day=1) - _months_back(i)).strftime("%Y-%m")
        buckets[month] = {"label": _month_label(month), "count": 0, "total": 0.0}

    for row in rounds:
        month = _naive(row["event"].published)
        if not month:
            continue
        key = month.strftime("%Y-%m")
        if key in buckets:
            buckets[key]["count"] += 1
            buckets[key]["total"] += row["amount"]

    series = [{"month": k, **v} for k, v in sorted(buckets.items())]
    largest = sorted(rounds, key=lambda r: r["amount"], reverse=True)[:10]
    return {
        "series": series,
        "largest": largest,
        "total_rounds": len(rounds),
        "total_usd": sum(r["amount"] for r in rounds),
        "max_total": max([s["total"] for s in series] + [1.0]),
    }


def _months_back(count: int):
    from datetime import timedelta
    # 31 days per step keeps month boundaries stable enough for a 9-bar chart.
    return timedelta(days=31 * count)


def _month_label(key: str) -> str:
    try:
        year, month = key.split("-")
        return datetime(int(year), int(month), 1).strftime("%b %y")
    except (ValueError, TypeError):
        return key


def _coverage_context(events, entities, events_by_entity, now_naive) -> dict:
    """Reporting velocity per company: last 30 days against the 30 before.

    The interesting number is not volume but change — a company going from 2 to
    9 dispatches in a month is the story before the story.

    Change is only worth printing when the prior window was actually collected.
    The archive is younger than 60 days for its first two months, and during
    that stretch every company's prior count is zero because nothing had been
    collected yet — not because nothing had been published. Rendering that as
    "0 → N (+N)" turns the archive's own startup ramp into a growth chart, and
    it makes "nothing has dropped off yet" a statement that cannot be false:
    the cooling list requires a non-zero prior count, so an empty cooling list
    is guaranteed rather than observed. So the comparison is withheld until the
    prior window is mostly covered, and only the measurable quantity — volume in
    the last 30 days — is shown until then.
    """
    from datetime import timedelta

    start_recent = now_naive - timedelta(days=30)
    start_prev = now_naive - timedelta(days=60)

    dated_all = [d for e in events if e.published for d in [_naive(e.published)] if d]
    archive_start = min(dated_all) if dated_all else None
    if archive_start is None:
        prev_covered = 0
    else:
        prev_covered = max(0, (start_recent - max(archive_start, start_prev)).days)
    baseline_ok = prev_covered >= MIN_BASELINE_DAYS

    rows = []
    for ent in entities:
        if ent.kind != "company":
            continue
        dated = [_naive(e.published) for e in events_by_entity.get(ent.id, []) if e.published]
        if len(dated) < 2:
            continue
        recent = sum(1 for d in dated if d >= start_recent)
        previous = sum(1 for d in dated if start_prev <= d < start_recent)
        rows.append({
            "entity": ent,
            "recent": recent,
            "previous": previous,
            "total": len(dated),
            "delta": (recent - previous) if baseline_ok else None,
            "last": max(dated),
        })

    rows.sort(key=lambda r: (-r["recent"], -r["total"]))
    if baseline_ok:
        rising = sorted([r for r in rows if r["delta"] and r["delta"] > 0], key=lambda r: -r["delta"])[:6]
        cooling = sorted([r for r in rows if r["delta"] and r["delta"] < 0 and r["previous"] > 0], key=lambda r: r["delta"])[:6]
        headline = rising
    else:
        rising = []
        cooling = []
        headline = rows[:6]

    return {
        "rows": rows[:20],
        "rising": rising,
        "cooling": cooling,
        "headline": headline,
        "baseline_ok": baseline_ok,
        "prev_covered": prev_covered,
        "total_companies": len(rows),
        "recent_label": f"{start_recent.strftime('%b %d')}\u2013{now_naive.strftime('%b %d')}",
        "prev_label": f"{start_prev.strftime('%b %d')}\u2013{start_recent.strftime('%b %d')}",
        "archive_start_label": archive_start.strftime("%b %d, %Y") if archive_start else "",
    }


class SiteGenerator:
    def __init__(self, settings: Settings, db: Database):
        self.settings = settings
        self.db = db
        self.out = settings.out_dir
        self.templates = Environment(
            loader=FileSystemLoader(Path(__file__).parent / "templates"),
            autoescape=select_autoescape(["html", "xml"]),
        )
        self.templates.filters["date"] = _date_filter
        # Single source of truth for page links in every template.
        self.templates.globals["page_url"] = page_url
        self.templates.globals["entity_path"] = entity_path
        self.templates.globals["sitemap_priority"] = sitemap_priority

    def generate(self) -> int:
        # Read once: this single flag decides whether product dossiers exist at
        # all. While false, the products/ directory is not even created, so a
        # build with the switch off is byte-identical to one from before the
        # product kind existed.
        publish_products = bool(
            (self.settings.entity_rules or {}).get("publish_products", False)
        )
        if self.out.exists():
            shutil.rmtree(self.out)
        (self.out / "events").mkdir(parents=True, exist_ok=True)
        (self.out / "companies").mkdir(parents=True, exist_ok=True)
        (self.out / "topics").mkdir(parents=True, exist_ok=True)
        (self.out / "people").mkdir(parents=True, exist_ok=True)
        if publish_products:
            (self.out / "products").mkdir(parents=True, exist_ok=True)
        (self.out / "briefs").mkdir(parents=True, exist_ok=True)
        (self.out / "data").mkdir(parents=True, exist_ok=True)
        # Copy persistent original images into the published site after the wipe.
        image_src = self.settings.db_path.parent / "images"
        if image_src.exists():
            skipped = _copy_publishable_images(image_src, self.out / "images")
            if skipped:
                print(
                    f"[images] {len(skipped)} file(s) over {MAX_PUBLISH_BYTES // 1_048_576} MiB "
                    f"left out of the build: {', '.join(skipped[:10])}"
                    + (" ..." if len(skipped) > 10 else "")
                )
        # Brand mark referenced by the homepage Organization markup. Copied from
        # the committed brand folder to the site root, so the URL in structured
        # data resolves on the deployed site and not just on the machine that
        # built it. A missing source is a build error, never a silent skip: the
        # alternative is shipping `Organization.logo` pointing at a 404, which
        # is a false claim about the publisher rather than a cosmetic gap.
        logo_setting = str((self.settings.site or {}).get("logo") or "").strip()
        if logo_setting:
            logo_name = logo_setting.lstrip("/")
            if not logo_name or "/" in logo_name:
                raise RuntimeError(
                    f"site.logo must be a root-relative file name, got {logo_setting!r}"
                )
            brand_logo = BRAND_DIR / logo_name
            if not brand_logo.is_file():
                raise RuntimeError(
                    f"site.logo is {logo_setting!r} but {brand_logo} does not exist. "
                    "Commit the asset (see .gitignore) or remove site.logo; the build "
                    "will not emit structured data pointing at a missing logo."
                )
            shutil.copy2(brand_logo, self.out / logo_name)

        with self.db.session() as s:
            events = list(s.scalars(
                select(Event).where(Event.status == "published")
                .order_by(Event.published.desc())
            ).all())
            entities = list(s.scalars(select(Entity)).all())
            event_entity = list(s.scalars(select(EventEntity)).all())
            briefs = list(s.scalars(select(Brief)).all())

        # Re-apply the editorial gate at render time. Anything ingested before
        # the gate existed — an Apple consumer launch, a dating-advice column —
        # would otherwise stay published forever. Rows stay in the database so
        # the judgement can be revisited; they are simply not published.
        from ..pipeline.filter import NOISE_SIGNALS, OFF_TOPIC, clean_title
        from ..pipeline.source_quality import is_credible
        from ..sources.base import Item as _RawItem

        def _publishable(ev: Event) -> bool:
            title = ev.title or ""
            if NOISE_SIGNALS.search(f"{title} {ev.summary or ''}"):
                return False
            if OFF_TOPIC.search(title):
                return False
            try:
                probe = _RawItem(
                    source_id="archive", source_name=ev.source_name or "",
                    title=title, url=ev.url or "", summary=ev.summary or "",
                )
            except Exception:
                return True
            return is_credible(probe)

        events = [e for e in events if _publishable(e)]

        # Archived rows still carry publisher furniture ("… - Apple",
        # "… | Markets P.M. for November 30 - WSJ"). Clean at render time so the
        # whole archive reads consistently without a database migration;
        # detached objects, so nothing is written back.
        for e in events:
            e.title = clean_title(e.title or "", e.source_name or "")

        # Content-level topics, recomputed at build time.
        # `Event.category` is inherited from the source config, so it answers
        # "which feed did this arrive on", never "what is this story about" — in
        # a 412-event snapshot 201 rows were about chips while only 4 carried
        # the chips feed tag. The taxonomy is deterministic and pure, so the
        # site can apply the same definition the run report uses without a
        # database migration and without touching the pipeline.
        from ..pipeline.taxonomy import LABELS as TOPIC_LABELS, classify as classify_topic
        for e in events:
            primary, matches = classify_topic(e.title or "", e.summary or "")
            e.topic = primary
            e.topic_label = TOPIC_LABELS.get(primary, primary)
            e.topics = matches

        # Legacy junk entities (ordinary words, outlet names, places) still
        # exist as rows in older databases. Drop them once here so every
        # downstream view — trending, dossiers, tags, listings, sitemap — is
        # built only from publishable entities. Curated gazetteer entries are
        # hand-vetted and kept only while their entry still exists in the
        # gazetteer (an orphan row must not resurrect a removed page);
        # everything else is checked strictly.
        # EventEntity links pointing at dropped rows are skipped below because
        # their id is missing from `id_to_entity`.
        from ..pipeline.entities import is_publishable_entity
        curated_keys = {
            name.lower()
            for group in self.settings.entities.values()
            for name in group
        }
        # How many *publishable* events actually back each entity. A pending
        # (derived=2) entity needs two or more before it earns a page.
        link_counts: Counter[int] = Counter()
        live_event_ids = {e.id for e in events}
        for link in event_entity:
            if link.event_id in live_event_ids:
                link_counts[link.entity_id] += 1
        entities = [
            e for e in entities
            if is_publishable_entity(
                e.name,
                int(e.derived) if e.derived is not None else 1,
                link_counts.get(e.id, 0),
                curated=(not curated_keys or e.key in curated_keys),
            )
        ]

        publish_products = bool(
            (self.settings.entity_rules or {}).get("publish_products", False)
        )
        if not publish_products:
            # Products stay in the database with their event links and their
            # own kind; they are simply not rendered. Dropping them here (one
            # point, before any view is built) is what keeps event tags,
            # co-occurrence, the search index, listings and the sitemap from
            # disagreeing — a product tag would otherwise link to a page that
            # was deliberately never written.
            entities = [e for e in entities if e.kind != "product"]

        # index event -> entity names
        events_by_entity: dict[int, list[Event]] = {}
        entities_by_event: dict[str, list[Entity]] = {}
        id_to_entity = {e.id: e for e in entities}
        id_to_event = {e.id: e for e in events}

        def has_page(entity_id: int) -> bool:
            """Same answer everywhere a link to a dossier is emitted."""
            ent = id_to_entity.get(entity_id)
            if ent is None:
                return False
            return renders_page(
                ent.kind, len(events_by_entity.get(entity_id, [])), publish_products
            )

        for link in event_entity:
            ev = id_to_event.get(link.event_id)
            ent = id_to_entity.get(link.entity_id)
            if not ev or not ent:
                continue
            events_by_entity.setdefault(ent.id, []).append(ev)
            entities_by_event.setdefault(ev.id, []).append(ent)

        # ---- Derived data for retention features ----
        from datetime import datetime, timedelta, timezone

        now = datetime.now(timezone.utc)
        week_ago = (now - timedelta(days=7)).replace(tzinfo=None)

        trending = sorted(
            [(e, len(events_by_entity.get(e.id, []))) for e in entities
             if e.kind == "company" and len(events_by_entity.get(e.id, [])) >= 2],
            key=lambda x: x[1], reverse=True,
        )[:8]
        # Two different questions, two different denominators, and the pages
        # have to say which one they are answering:
        #   primary_counts  — one topic per event, sums to the archive size;
        #   mention_counts  — every topic an event touches, so one story about
        #                     chips export policy counts once under chips and
        #                     once under regulation. This sum exceeds the
        #                     archive size by design.
        primary_counts = Counter(e.topic for e in events)
        mention_counts: Counter = Counter()
        multi_label_items = 0
        for e in events:
            if len(e.topics) > 1:
                multi_label_items += 1
            for slug in e.topics:
                mention_counts[slug] += 1
        total_events = len(events) or 1
        topic_rows = [
            {
                "slug": slug,
                "label": TOPIC_LABELS.get(slug, slug),
                "primary": count,
                "primary_share": count / total_events,
                "mentioned": mention_counts.get(slug, 0),
                "mention_rate": mention_counts.get(slug, 0) / total_events,
            }
            for slug, count in primary_counts.most_common()
        ]
        mention_rows = [
            {
                "slug": slug,
                "label": TOPIC_LABELS.get(slug, slug),
                "mentioned": count,
                "mention_rate": count / total_events,
                "primary": primary_counts.get(slug, 0),
            }
            for slug, count in mention_counts.most_common()
        ]
        matched_items = sum(1 for e in events if e.topics)
        taxonomy_stats = {
            "events": len(events),
            "topics": len(primary_counts),
            "mention_coverage": (matched_items / total_events) if events else 0.0,
            "multi_label_share": (multi_label_items / matched_items) if matched_items else 0.0,
            "mentions_per_event": (sum(mention_counts.values()) / total_events) if events else 0.0,
            "unclassified": primary_counts.get("unknown", 0),
        }
        this_week = sum(
            1 for e in events
            if e.published and (
                e.published.replace(tzinfo=None) if e.published.tzinfo else e.published
            ) >= week_ago
        )

        # ---- Entity dossiers: stats, timeline, co-occurring entities ----
        from collections import defaultdict

        entity_stats: dict[int, dict] = {}
        for ent in entities:
            evs = events_by_entity.get(ent.id, [])
            if not evs:
                entity_stats[ent.id] = {
                    "count": 0, "first": None, "last": None,
                    "categories": [], "monthly": [], "co_occurring": [],
                }
                continue
            dates = sorted(
                (e.published.replace(tzinfo=None) if e.published and e.published.tzinfo
                 else e.published for e in evs if e.published)
            )
            cat_counter = Counter(e.topic_label for e in evs)
            monthly_counter = Counter(d.strftime("%Y-%m") for d in dates)
            # co-occurrence: entities sharing the same events
            co_counter: Counter = Counter()
            for ev in evs:
                for other in entities_by_event.get(ev.id, []):
                    if other.id != ent.id:
                        co_counter[other.id] += 1
            # Only link to entities that actually have a dossier page; links
            # to stripped single-event entities would be dead ends.
            co_occurring = [
                (id_to_entity[eid], count)
                for eid, count in co_counter.most_common(20)
                if has_page(eid)
            ][:6]
            entity_stats[ent.id] = {
                "count": len(evs),
                "first": dates[0] if dates else None,
                "last": dates[-1] if dates else None,
                "categories": cat_counter.most_common(),
                "monthly": sorted(monthly_counter.items())[-8:],
                "co_occurring": co_occurring,
            }

        # ---- Deep dives: computed before the homepage so the analysis can lead ----
        key_to_entity = {e.key: e for e in entities}
        from ..pipeline.entities import BLOCKLIST
        from ..pipeline.briefs import MIN_EVENTS, STOP_ENTITY_NAMES
        # The writing bar and the publishing bar are the same number. A dossier
        # whose entity has since fallen below the floor keeps its body in the
        # library but stops being served — otherwise an archive that lost
        # dispatches would keep publishing an argument it can no longer support.
        # `dossiers.hold` stays as the manual lever for editorial reasons.
        dossier_hold = {
            k.lower() for k in ((self.settings.dossiers or {}).get("hold") or {})
        }
        brief_entities = [
            (b, key_to_entity[b.entity_key])
            for b in briefs
            if b.entity_key in key_to_entity and b.body
            and b.entity_key.lower() not in BLOCKLIST
            and b.entity_key.lower() not in STOP_ENTITY_NAMES
            and b.entity_key.lower() not in dossier_hold
            and entity_stats[key_to_entity[b.entity_key].id]["count"] >= MIN_EVENTS
        ]
        brief_entities.sort(key=lambda x: x[0].generated_at or datetime.min, reverse=True)
        analysis = [
            {
                "slug": ent.slug,
                "name": ent.name,
                "title": brief.title,
                "verdict": _first_paragraph(brief.body),
                "count": entity_stats[ent.id]["count"],
                "updated": brief.generated_at,
            }
            for brief, ent in brief_entities
        ]
        brief_by_entity = {ent.key: ent.slug for _, ent in brief_entities}

        # ---- Ranking transparency: why the lead story leads ----
        def lead_reason(ev: Event) -> str:
            linked = entities_by_event.get(ev.id, [])
            names = [e.name for e in linked if e.kind == "company"]
            if ev.topic == "funding" and "$" in ev.title:
                return "Largest financing event in today's feed"
            if ev.topic == "ma":
                return "A corporate move with money and counterparties in the headline"
            if names:
                return f"Most-covered company in today's feed: {names[0]}"
            return "Highest editorial signal across today's sources"

        # Lead with the newest event that has a real preview image — the
        # homepage hero needs a visual anchor. Fall back to newest if none.
        featured = next((e for e in events[:40] if e.image_path), None) or (events[0] if events else None)
        why_lead = lead_reason(featured) if featured else ""

        # ---- Data pages ------------------------------------------------------
        # Two numbers a news feed cannot give you: how the money is trending and
        # which companies are gaining or losing coverage. Both are computed from
        # the archive every build and are the only pages a competitor cannot
        # copy by rewriting our headlines.
        now_naive = now.replace(tzinfo=None)
        funding = _funding_context(events, entities_by_event, now_naive)
        coverage = _coverage_context(events, entities, events_by_entity, now_naive)

        # ---- Which dispatches are indexable ----------------------------------
        # A dispatch whose only editorial line is category filler is a thin page:
        # it stays reachable (it is linked from its dossier) but is kept out of
        # the index, so search and ad review see the analysis and data pages
        # rather than hundreds of restatements. The sitemap no longer depends on
        # this set — dispatches are not listed there at all (MIN_HUB_WORDS) —
        # but `noindex` still enters the page itself.
        from ..pipeline.rewrite import is_boilerplate_note
        noindex_ids = {
            e.id for e in events if is_boilerplate_note(e.editor_note or e.so_what)
        }

        # ---- Trend data for the trends page ----
        now_naive = now.replace(tzinfo=None)
        month_start = now_naive.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        month_events = [
            e for e in events if e.published and (
                e.published.replace(tzinfo=None) if e.published.tzinfo else e.published
            ) >= month_start
        ]
        monthly_companies = sorted(
            [
                (ent, sum(
                    1 for ev in events_by_entity.get(ent.id, [])
                    if ev.published and (
                        ev.published.replace(tzinfo=None) if ev.published.tzinfo else ev.published
                    ) >= month_start
                ))
                for ent in entities if ent.kind == "company"
            ],
            key=lambda x: x[1], reverse=True,
        )
        monthly_companies = [(e, c) for e, c in monthly_companies if c > 0][:12]

        weekly_counts: list[tuple[str, int]] = []
        for i in range(7, -1, -1):
            start = (now_naive - timedelta(days=7 * i + 7))
            end = (now_naive - timedelta(days=7 * i))
            label = start.strftime("%b %d")
            count = sum(
                1 for e in events if e.published and (
                    start <= (e.published.replace(tzinfo=None) if e.published.tzinfo else e.published) < end
                )
            )
            weekly_counts.append((label, count))

        source_counts = Counter(e.source_name for e in events).most_common(10)

        # Search index for client-side filtering (no backend needed)
        search_index = [
            {
                "id": e.id,
                "title": e.title,
                "summary": e.so_what or e.summary,
                "topic": e.topic,
                "topic_label": e.topic_label,
                "source": e.source_name,
                "date": e.published.strftime("%Y-%m-%d") if e.published else "",
                "entities": [x.name for x in entities_by_event.get(e.id, [])],
                "companies": [
                    {"slug": x.slug, "name": x.name}
                    for x in entities_by_event.get(e.id, []) if x.kind == "company"
                ],
            }
            for e in events
        ]

        base_ctx = {
            "site": self.settings.site,
            "site_url": self.settings.site_url.rstrip("/"),
            "adsense": self.settings.adsense,
            "monetization": self.settings.monetization or {},
            "nav": self.settings.navigation or self.settings.site.get("navigation", []),
            "default_title": _default_title(self.settings),
            "updated": now.strftime("%B %d, %Y"),
            "report_url": lambda path, title=None: correction_url(
                self.settings.site_url, path, title
            ),
            "built_at": now.strftime("%Y-%m-%d %H:%M UTC"),
        }

        # Homepage — an edited front page, not a firehose. Three layers on
        # purpose: the argument (deep dives), the newest judgement (the lead
        # dispatch plus a short run of dispatches), then the standing structure
        # (companies, topics, counts). The full chronology lives on /latest/,
        # so trimming the homepage does not strand any dispatch: everything the
        # homepage used to link directly is one click deeper, on a page whose
        # only job is to list it.
        topic_links = [
            (e, entity_stats[e.id]["count"])
            for e in entities
            if e.kind == "topic" and has_page(e.id)
        ]
        topic_links.sort(key=lambda x: x[1], reverse=True)
        self._write("index.html", "index.html", {
            **base_ctx,
            "events": events[:14],
            "analysis": analysis[:4],
            "brief_total": len(brief_entities),
            "featured": featured,
            "why_lead": why_lead,
            "featured_coverage": _coverage_count(featured, entities_by_event, events_by_entity) if featured else 0,
            "total": len(events),
            "trending": trending,
            "topics": topic_links[:8],
            "topic_rows": topic_rows,
            "taxonomy_stats": taxonomy_stats,
            "this_week": this_week,
            "funding": funding,
            "coverage": coverage,
            "site_jsonld": _site_jsonld(self.settings),
        })

        # Event pages
        rendered_event_ids: list[str] = []
        for ev in events:
            linked = entities_by_event.get(ev.id, [])
            related: dict[str, Event] = {}
            for ent in linked:
                for other in events_by_entity.get(ent.id, []):
                    if other.id != ev.id:
                        related[other.id] = other
            # Send the reader from a dispatch into the argument built on top of
            # it. This is the internal link that makes deep pages rank instead
            # of sitting orphaned behind the homepage.
            deep_slug = next(
                (brief_by_entity[e.key] for e in linked if e.key in brief_by_entity), None
            )
            self._write(f"events/{ev.id}.html", "event.html", {
                **base_ctx,
                "event": ev,
                "entities": [x for x in linked if has_page(x.id)],
                "search_companies": [x for x in linked if x.kind == "company"],
                "related": list(related.values())[:6],
                "noindex": ev.id in noindex_ids,
                "deep_slug": deep_slug,
                "jsonld": _event_jsonld(ev, self.settings),
            })
            rendered_event_ids.append(ev.id)

        # A separate root asset keeps the chronology HTML small and lets the
        # browser cache the complete archive independently of /latest/.
        _assert_search_index_matches_rendered(search_index, rendered_event_ids)
        (self.out / "search-index.json").write_text(
            json.dumps(search_index, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )

        # Entity pages (companies / people / topics / products).
        # Only entities with a page-worthy archive get a dossier: single-event
        # dossiers are thin content that drags down site quality in Google's
        # eyes. They still appear as tags on the event pages themselves.
        for ent in entities:
            if not has_page(ent.id):
                continue
            folder = KIND_DIRS.get(ent.kind, KIND_DIRS["topic"])
            self._write(f"{folder}/{ent.slug}.html", "entity.html", {
                **base_ctx,
                "entity": ent,
                "events": events_by_entity.get(ent.id, []),
                "stats": entity_stats[ent.id],
                "has_brief": any(
                    b.entity_key == ent.key and (b.body or "").strip()
                    and b.entity_key.lower() not in dossier_hold
                    and entity_stats[ent.id]["count"] >= MIN_EVENTS
                    for b in briefs
                ),
                "jsonld": _entity_jsonld(ent, self.settings),
            })

        # Deep-dive brief pages — original analysis, the highest-value asset.
        # `brief_entities` and `analysis` were computed before the homepage so
        # the analysis block could lead it; nothing is recomputed here.
        brief_links = [
            {"slug": ent.slug, "name": ent.name, "count": entity_stats[ent.id]["count"]}
            for _, ent in brief_entities
        ]
        for brief, ent in brief_entities:
            blocks = _parse_brief_body(brief.body)
            # The dossier's citations, on the page: a reader who wants to check a
            # number needs the dispatch it came from, not just the count of them.
            owned = sorted(
                events_by_entity.get(ent.id, []),
                key=lambda e: e.published or datetime.min,
                reverse=True,
            )
            figure_rows, unlocated, cited_ids = _figure_ledger(brief.body, owned)
            # Cite what the page actually uses: the dispatches whose text carries
            # the figures, newest first. Events the argument draws on but that
            # back no number are offered as "more from this record" rather than
            # padding the citation list with things the text never mentions.
            cited_events = [ev for ev in owned if ev.id in cited_ids]
            if not cited_events:
                cited_events = owned[:8]
            rest_events = [ev for ev in owned if ev.id not in cited_ids][:8]
            self._write(f"briefs/{ent.slug}.html", "brief.html", {
                **base_ctx,
                "brief": brief,
                "entity": ent,
                "blocks": blocks,
                "sources": cited_events[:12],
                "figure_rows": figure_rows,
                "unlocated_figures": unlocated,
                "more_sources": rest_events,
                "others": [x for x in brief_links if x["slug"] != ent.slug][:8],
                "jsonld": _brief_jsonld(brief, ent, self.settings),
            })

        # Briefs index
        self._write("briefs/index.html", "briefs_index.html", {
            **base_ctx,
            "briefs": [
                {"slug": ent.slug, "name": ent.name, "title": brief.title,
                 "count": entity_stats[ent.id]["count"]}
                for brief, ent in brief_entities
            ],
        })

        # Full chronology. The homepage is an edited selection now, so the page
        # that carries every dispatch has to exist and be linked from it. This
        # is the guarantee that trimming the front page never strands a story:
        # anything dropped from the homepage is one click away here.
        (self.out / "latest").mkdir(parents=True, exist_ok=True)
        self._write("latest/index.html", "latest.html", {
            **base_ctx,
            "events": events,
            "total": len(events),
            "this_week": this_week,
        })

        # Index pages — only entities that have a real dossier page.        # The products listing is emitted only when product pages are enabled,
        # so an empty directory never becomes a crawlable dead end.
        # Every directory page links the other directories. Without this the
        # /people/ listing had no inbound <a> at all: the dossiers under it were
        # linked from events, the index itself from nothing. Cheaper than a
        # sixth nav item, and it makes the two entity indexes reachable from
        # each other instead of from the homepage only.
        directory_links = []
        for kind, folder in KIND_DIRS.items():
            if folder == "products" and not publish_products:
                continue
            directory_links.append({
                "label": KIND_LABELS[folder],
                "path": f"/{folder}/",
                "count": sum(1 for e in entities if e.kind == kind and has_page(e.id)),
            })

        for kind, folder in KIND_DIRS.items():
            if folder == "products" and not publish_products:
                continue
            self._write(f"{folder}/index.html", "listing.html", {
                **base_ctx,
                "title": KIND_LABELS[folder],
                "lede": LISTING_LEDE.get(folder, ""),
                "listing_description": LISTING_DESCRIPTION.get(folder, ""),
                "entities": [e for e in entities if e.kind == kind and has_page(e.id)],
                "directories": [d for d in directory_links if d["path"] != f"/{folder}/"],
            })

        # Trends page — indexable statistics
        (self.out / "trending").mkdir(parents=True, exist_ok=True)
        self._write("trending/index.html", "trending.html", {
            **base_ctx,
            "monthly_companies": monthly_companies,
            "weekly_counts": weekly_counts,
            "source_counts": source_counts,
            "topic_rows": topic_rows,
            "mention_rows": mention_rows,
            "taxonomy_stats": taxonomy_stats,
            "total": len(events),
            "this_month": len(month_events),
            "month_label": month_start.strftime("%B %Y"),
            "month_start": month_start.strftime("%Y-%m-%d"),
            "week_window": (
                "each bar is a rolling seven-day window ending on the build date, "
                "not a calendar week; the right-hand bar is the last seven days"
            ),
        })

        # Data pages — the numbers a headline feed cannot give a reader.
        data_note = (self.settings.monetization or {}).get("data_note", "")
        self._write("data/index.html", "data_hub.html", {
            **base_ctx,
            "funding": funding,
            "coverage": coverage,
            "total": len(events),
            "source_counts": source_counts,
            "topic_rows": topic_rows,
            "taxonomy_stats": taxonomy_stats,
            "data_note": data_note,
        })
        self._write("data/funding/index.html", "data_funding.html", {
            **base_ctx,
            "funding": funding,
            "data_note": data_note,
            "jsonld": _dataset_jsonld(
                "AI financing rounds tracked by month",
                "Monthly count and headline value of AI financing events in the Signal Desk archive.",
                self.settings,
                "data/funding",
            ),
        })
        self._write("data/coverage/index.html", "data_coverage.html", {
            **base_ctx,
            "coverage": coverage,
            "data_note": data_note,
            "jsonld": _dataset_jsonld(
                "AI company coverage velocity",
                "Dispatches per company in the last 30 days against the previous 30, from the Signal Desk archive.",
                self.settings,
                "data/coverage",
            ),
        })

        # Static transparency pages
        for slug, page in STATIC_PAGES.items():
            self._write(
                f"{slug}/index.html",
                "page.html",
                {**base_ctx, "page": _static_page_view(page, self.settings.site_url)},
            )

        # Syndication, icon, and a real 404. Cloudflare Pages serves a root
        # 404.html for unmatched paths; without it every typo returned the
        # homepage with HTTP 200 and Google saw infinite duplicate content.
        (self.out / "favicon.svg").write_text(FAVICON_SVG, encoding="utf-8")
        self._write("404.html", "404.html", {**base_ctx, "show_canonical": False})
        _write_feeds(self.out, self.settings.site_url, events, self.settings.site)

        # ads.txt — required by AdSense before it will serve on a domain, and
        # the first thing an ad buyer's crawler asks for.
        ads_line = ads_txt_line(self.settings.adsense or {})
        if ads_line:
            (self.out / "ads.txt").write_text(ads_line, encoding="utf-8")

        # Search Console ownership files. Google asks for one root-level file
        # per property and keeps re-checking it; a rebuild that dropped it would
        # silently unverify the property, so they live in config and are always
        # re-emitted.
        for name, body in (self.settings.site.get("verification_files") or {}).items():
            (self.out / name).write_text(body, encoding="utf-8")

        # Sitemap & robots. See MIN_HUB_WORDS: the file lists what is worth
        # indexing, not everything that was rendered. Ordering matters — this
        # block runs after every page has been written, because the word count
        # that decides a dossier's place is read back off the rendered file
        # rather than estimated from the archive.
        urls = ["/", "/briefs/", "/data/", "/data/funding/", "/data/coverage/", "/trending/"]
        # /latest/ is the archive's front door, but it is still a list: submit it
        # only once it carries enough text to be worth a slot, the same rule the
        # dossiers live under. A small archive keeps the page reachable without
        # asking Google to index a stub.
        if visible_words(self.out / "latest" / "index.html") >= MIN_HUB_WORDS:
            urls.insert(1, "/latest/")
        urls += [p["path"] for p in STATIC_PAGES.values()]
        urls += [page_url("briefs", ent.slug) for _, ent in brief_entities]
        for e in entities:
            if not has_page(e.id):
                continue
            folder = KIND_DIRS.get(e.kind, KIND_DIRS["topic"])
            if visible_words(self.out / f"{folder}/{e.slug}.html") < MIN_HUB_WORDS:
                continue
            urls.append(entity_path(e))
        # Dispatches are deliberately absent — see MIN_HUB_WORDS.
        xml = self.templates.get_template("sitemap.xml").render(
            site_url=self.settings.site_url.rstrip("/"),
            urls=urls,
            lastmod=datetime.utcnow().strftime("%Y-%m-%d"),
        )
        (self.out / "sitemap.xml").write_text(xml, encoding="utf-8")

        # IndexNow. Bing, Yandex and Seznam accept a plain key file at the site
        # root and then trust `POST /indexnow` pushes naming that key. It is the
        # only indexing channel that needs no account, which matters because
        # nothing else here can be automated without one.
        indexnow_key = (self.settings.site.get("indexnow_key") or "").strip()
        if indexnow_key:
            (self.out / f"{indexnow_key}.txt").write_text(indexnow_key, encoding="utf-8")

        # llms.txt: a short, structured map for AI retrieval systems, which
        # cannot guess that /briefs/nvidia is the analysis and /companies/nvidia
        # is the dossier. Same selection as the sitemap - the pages worth citing.
        base = self.settings.site_url.rstrip("/")
        about = STATIC_PAGES["about"]
        lines = [
            f"# {self.settings.site.get('name', 'Signal Desk')}",
            "",
            f"> {about['lede']}",
            "",
            f"Updated daily. Analysis pages are original synthesis written from the"
            f" {len(entities)} tracked subjects below; dispatches cite the publisher"
            f" that reported each event.",
            "",
            "## Analysis",
        ]
        for _, ent in brief_entities:
            lines.append(f"- [{ent.name}]({base}{page_url('briefs', ent.slug)})")
        # Headings name the dossier directories, so the third one follows
        # KIND_LABELS rather than the plain word "Topics" used for the content
        # classification.
        for heading, kind in (("Companies", "company"), ("People", "person"), ("Topic dossiers", "topic")):
            rows = [
                f"- [{e.name}]({base}{entity_path(e)})"
                + (f": {e.description.strip()}" if (e.description or "").strip() else "")
                for e in entities
                if e.kind == kind
                and has_page(e.id)
                and visible_words(self.out / f"{KIND_DIRS.get(e.kind, KIND_DIRS['topic'])}/{e.slug}.html") >= MIN_HUB_WORDS
            ]
            if rows:
                lines += ["", f"## {heading}"] + sorted(rows)
        lines += [
            "",
            "## Reference",
            f"- [Methodology]({base}/methodology/): where events come from and what is excluded",
            f"- [Data]({base}/data/): counts by category, funding parsed from headlines",
            f"- [About]({base}/about/)",
            "",
            "## Notes",
            "- Not investment advice. Nothing here is a recommendation to buy or sell.",
            "- Dispatches link to the reporting publisher; this site does not republish articles.",
            "- Cite an analysis page by its URL and date; the underlying record is revised in place.",
            "",
        ]
        (self.out / "llms.txt").write_text("\n".join(lines), encoding="utf-8")

        # A dossier's URL carries its kind, so a kind correction (`Lutnick` from
        # companies to people, `Huang's` merged away) retires a URL that was
        # already crawled. Cloudflare Pages reads _redirects and never serves
        # it, so a renamed dossier keeps its old address instead of 404ing.
        redirects = dossier_redirects(
            (e.kind, e.slug) for e in entities if has_page(e.id)
        )
        if redirects:
            (self.out / "_redirects").write_text("\n".join(redirects) + "\n", encoding="utf-8")
        # MIME types. Pages was handing every non-HTML file back as
        # text/html, and Search Console refused to parse the sitemap because of
        # it ("无法抓取"). _headers is consumed by Pages itself, never served.
        (self.out / "_headers").write_text(
            "/sitemap.xml\n  Content-Type: application/xml; charset=utf-8\n\n"
            "/feed.xml\n  Content-Type: application/rss+xml; charset=utf-8\n\n"
            "/atom.xml\n  Content-Type: application/atom+xml; charset=utf-8\n\n"
            "/search-index.json\n  Content-Type: application/json; charset=utf-8\n\n"
            "/ads.txt\n  Content-Type: text/plain; charset=utf-8\n\n"
            "/favicon.svg\n  Content-Type: image/svg+xml\n",
            encoding="utf-8",
        )

        (self.out / "robots.txt").write_text(
            f"User-agent: *\nAllow: /\nSitemap: {self.settings.site_url.rstrip('/')}/sitemap.xml\n",
            encoding="utf-8",
        )
        return len(list(self.out.rglob("*.html")))

    def _write(self, rel: str, template: str, ctx: dict) -> None:
        path = self.out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        # base.html needs the real request path for a correct canonical URL.
        # Without this every page claimed to be the homepage and Google would
        # treat the whole archive as duplicate content. The path is the public
        # (extensionless) URL, not the filename we write to disk.
        request_path = pretty_path(rel)
        ctx = {**ctx, "request_path": ctx.get("request_path", request_path)}
        # The correction issue is titled with the page's own headline, so a
        # triager reads "Correction: Nvidia's China business… — /briefs/nvidia"
        # instead of an opaque id. Derived here rather than passed by six
        # templates that would each get it slightly different.
        ctx.setdefault("request_title", _page_title_of(ctx))
        path.write_text(self.templates.get_template(template).render(**ctx), encoding="utf-8")


def _static_page_view(page: dict, site_url: str) -> dict:
    """Fill the one link a static page cannot bake in: the prefilled issue form.

    The corrections page is where a reader lands when a page has no report link
    at hand, so its own entry must arrive with a titled, labelled issue open —
    an empty editor is exactly the dead end this page exists to avoid.
    """
    if "{report_link}" not in str(page):
        return page
    link = correction_link_html(site_url)
    sections = [
        {**section, "paragraphs": [p.replace("{report_link}", link) for p in section["paragraphs"]]}
        for section in page["sections"]
    ]
    return {**page, "sections": sections}


def _page_title_of(ctx: dict) -> str | None:
    """The headline a correction report should quote, if this page has one."""
    for key in ("event", "brief", "entity", "featured"):
        obj = ctx.get(key)
        for attr in ("title", "name"):
            value = getattr(obj, attr, None) if not isinstance(obj, dict) else obj.get(attr)
            if value:
                return str(value)
    page = ctx.get("page")
    if isinstance(page, dict) and page.get("title"):
        return str(page["title"])
    return None


def _coverage_count(featured, entities_by_event, events_by_entity) -> int:
    """How many distinct outlets reported on the same companies as the lead story."""
    company_ids = {
        ent.id for ent in entities_by_event.get(featured.id, []) if ent.kind == "company"
    }
    if not company_ids:
        return 1
    outlets = set()
    for cid in company_ids:
        for ev in events_by_entity.get(cid, []):
            outlets.add(ev.source_name)
    return max(1, len(outlets))


def _date_filter(value):
    if isinstance(value, datetime):
        return value.strftime("%b %d, %Y")
    return str(value or "")


def _default_title(settings: Settings) -> str:
    """The title used when `seo_title` is unset — one rule, two consumers.

    The homepage template and the WebPage node in JSON-LD have to agree: if they
    fall back differently, deleting `seo_title` would silently make the markup
    describe a title the page does not carry.
    """
    site = settings.site or {}
    return f"{site.get('name', '')} — {site.get('tagline', '')}"


def _site_jsonld(settings: Settings) -> str:
    """Who publishes this site, as one graph rather than three orphan nodes.

    The homepage previously carried no structured data at all: a crawler could
    read every page but had no machine-readable statement that "Signal Desk" is
    an organisation that publishes this site, with a logo that resolves.
    Organization and
    WebSite are joined by @id so a consumer of the graph resolves one entity
    instead of guessing that two same-named nodes are the same thing.

    `sameAs` is emitted only for profiles that actually exist and can be opened
    (config/site.yaml `site.same_as`). Padding the field with guessed handles
    would be a false claim about ownership, so it stays empty when unset.
    """
    base = settings.site_url.rstrip("/")
    site = settings.site or {}
    name = site.get("name", "")
    logo_path = site.get("logo") or "/logo-512.png"
    same_as = [u.strip() for u in (site.get("same_as") or []) if str(u).strip()]

    organization = {
        "@type": "Organization",
        "@id": f"{base}/#organization",
        "name": name,
        "url": f"{base}/",
        "logo": {
            "@type": "ImageObject",
            "@id": f"{base}/#logo",
            "url": f"{base}{logo_path}",
            "width": 512,
            "height": 512,
            "caption": name,
        },
    }
    if same_as:
        organization["sameAs"] = same_as

    website = {
        "@type": "WebSite",
        "@id": f"{base}/#website",
        "url": f"{base}/",
        "name": name,
        "description": re.sub(r"\s+", " ", site.get("description", "")).strip(),
        "inLanguage": site.get("language", "en-US"),
        "publisher": {"@id": f"{base}/#organization"},
    }

    webpage = {
        "@type": "WebPage",
        "@id": f"{base}/#webpage",
        "url": f"{base}/",
        "name": re.sub(r"\s+", " ", site.get("seo_title") or _default_title(settings)).strip(),
        "description": re.sub(
            r"\s+", " ", site.get("seo_description") or site.get("description", "")
        ).strip(),
        "isPartOf": {"@id": f"{base}/#website"},
        "about": {"@id": f"{base}/#organization"},
        "inLanguage": site.get("language", "en-US"),
    }

    return json.dumps(
        {"@context": "https://schema.org", "@graph": [organization, website, webpage]},
        ensure_ascii=False,
    )


def _event_jsonld(ev: Event, settings: Settings) -> str:
    data = {
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": ev.title,
        "datePublished": ev.published.isoformat() if ev.published else "",
        "description": ev.so_what or ev.summary,
        # A section is what the story is about, not which feed it arrived on:
        # the visible kicker already says the topic, and structured data that
        # disagreed with the page was the last place the source tag survived.
        "articleSection": getattr(ev, "topic_label", None) or ev.category,
        "publisher": {"@type": "Organization", "name": settings.site.get("name", "")},
        "mainEntityOfPage": f"{settings.site_url.rstrip('/')}{page_url('events', ev.id)}",
    }
    return json.dumps(data, ensure_ascii=False)


def _entity_jsonld(ent: Entity, settings: Settings) -> str:
    data = {
        "@context": "https://schema.org",
        "@type": "ProfilePage" if ent.kind == "person" else "CollectionPage",
        "name": ent.name,
        "description": ent.description,
    }
    return json.dumps(data, ensure_ascii=False)


def _dataset_jsonld(name: str, description: str, settings: Settings, rel: str) -> str:
    """Dataset markup: the honest signal for a page that publishes counts."""
    data = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": name,
        "description": description,
        "creator": {"@type": "Organization", "name": settings.site.get("name", "")},
        "isAccessibleForFree": True,
        "url": f"{settings.site_url.rstrip('/')}/{rel.strip('/')}",
        "temporalCoverage": datetime.utcnow().strftime("%Y-%m"),
    }
    return json.dumps(data, ensure_ascii=False)


_LEDGER_STOPWORDS = {
    "the", "and", "that", "this", "with", "from", "have", "has", "had", "was",
    "were", "are", "been", "being", "for", "but", "not", "its", "his", "her",
    "after", "before", "which", "what", "when", "while", "would", "could",
    "should", "into", "than", "then", "they", "their", "there", "these",
    "those", "such", "about", "over", "only", "also", "more", "most", "still",
    "even", "same", "both", "other", "because", "between", "under", "against",
    "through", "first", "second", "third", "says", "said", "now", "new", "last",
    "next", "per", "year", "years", "month", "months", "week", "day", "days",
    "billion", "million", "trillion", "percent", "report", "reported", "story",
}


def _sentence_around(text: str, start: int, end: int) -> str:
    """The clause a figure sits in — the scope a provenance claim must respect.

    `while` / `whereas` break it too: one sentence can carry two companies'
    numbers ("Samsung's $14.5B bid … while SpaceX won approval for 1 million
    satellites"), and attributing the second number to the first company is the
    same error as attributing it to the wrong dispatch.
    """
    breaks = (". ", ".\n", "\n", "? ", "! ", "; ", ": ", " while ", " whereas ")
    left = 0
    for mark in breaks:
        i = text.rfind(mark, 0, start)
        if i != -1:
            left = max(left, i + len(mark))
    right = len(text)
    for mark in breaks:
        i = text.find(mark, end)
        if i != -1:
            right = min(right, i)
    return text[left:right]


def _context_tokens(sentence: str) -> list[str]:
    """Distinctive words in a sentence, used to tell which dispatch it came from."""
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9&'\-]{2,}", sentence)
    out: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        low = tok.lower().strip("'-&")
        if len(low) < 4 or low in _LEDGER_STOPWORDS or low in seen:
            continue
        seen.add(low)
        out.append(low)
    return out


_MAGNITUDE_FORMS = {
    "trillion": "trillion|tn|t",
    "tn": "trillion|tn|t",
    "t": "trillion|tn|t",
    "billion": "billion|bn|b",
    "bn": "billion|bn|b",
    "b": "billion|bn|b",
    "million": "million|mn|m",
    "mn": "million|mn|m",
    "m": "million|mn|m",
    "k": "thousand|k",
}


def _figure_needle(raw: str) -> re.Pattern | None:
    """A pattern that matches the same figure written any of the usual ways.

    "$50 billion" and "$50B" are the same number and the same source; so are
    "48 percent" and "48%". Anything narrower than this rejects real support,
    and anything looser ("$17" matching "$170") invents it.
    """
    low = raw.lower()
    num = re.search(r"\d[\d,]*(?:\.\d+)?", low)
    if not num:
        return None
    value = re.escape(num.group(0))
    tail = r"(?![\d.,])"
    if "%" in low or "percent" in low:
        return re.compile(rf"{value}\s*(?:%|percent)", re.I)
    unit_word = next((w for w in _MAGNITUDE_FORMS if re.search(rf"\b{w}\b", low)), None)
    forms = _MAGNITUDE_FORMS[unit_word] if unit_word else r"(?:billion|million|trillion)"
    if "$" in low:
        if unit_word:
            return re.compile(rf"\$\s?{value}\s?(?:{forms}){tail}", re.I)
        return re.compile(rf"\$\s?{value}{tail}", re.I)
    return re.compile(rf"{value}\s?(?:{forms}){tail}", re.I)


def _figure_ledger(body: str, events: list) -> tuple[list[dict], list[str], set[str]]:
    """Trace every figure in a deep dive back to the dispatch that carries it.

    The deep dive is written from the whole record, but the page used to list
    only the eight newest dispatches and then claim every figure came from one
    of them. In a 412-event snapshot that claim was false for 45 of 120 figures.

    Two tests decide a link, in this order, and the order is the whole point:

    1. **The dispatch has to carry the figure.** Same number, same unit, any of
       the usual spellings ($50 billion / $50B / 48 percent / 48%). Only those
       dispatches are candidates at all.
    2. **Then the wording decides which one.** Candidates are scored by the
       distinctive words of the clause the figure sits in, weighted so a word
       in 148 dispatches counts for almost nothing and a word in two counts for
       a lot.

    Both halves exist because each alone produced a false citation. Digit-only
    matching pinned Nvidia's "50% of China chip sales" on a story about Enron's
    S&P 500 seat. Wording-only matching with a discount (the previous version)
    still did: a Fortune piece about mega-caps outscored the dispatch that
    actually printed "$3 trillion", and a $4 trillion figure with no holder
    anywhere in the record was reported as traced. No holder now means
    unlocated — the page says so — rather than a dispatch that happens to share
    the subject.

    Returns the ledger, the figures nothing in the record supports, and the set
    of events actually cited. `events` should be newest-first: ties go to the
    most recent report.
    """
    from ..pipeline.briefs import FIGURE_RE

    # Publisher text only — headline plus the feed's own summary, both written
    # by the outlet. `editor_note` and `so_what` are written by this project, so
    # a number that appears only there is our own claim; citing a dispatch for
    # it makes the page quote itself as its source. The OpenAI deep dive hit
    # exactly that loop: no publisher printed "$500B valuation", our own summary
    # of the $50B-revenue dispatch did, and the ledger still pointed the reader
    # at TechCrunch and called it "Reported by".
    texts = [
        f"{ev.title or ''} {ev.summary or ''}" for ev in events
    ]
    lowered = [t.lower() for t in texts]
    rows: list[dict] = []
    unlocated: list[str] = []
    cited: set[str] = set()

    # One entry per distinct surface form, with every clause it appears in. A
    # figure can be argued twice ("agents on $20 subscriptions" and "the Dots
    # agent … on $20-a-month accounts"), and the first mention is not always the
    # one with words specific enough to place it — so the clauses are pooled.
    occurrences: dict[str, dict] = {}
    for match in FIGURE_RE.finditer(body or ""):
        raw = match.group(0).strip().strip(".,;:)")
        needle = _figure_needle(raw)
        if needle is None:
            continue
        entry = occurrences.setdefault(raw.lower(), {"raw": raw, "needle": needle, "clauses": []})
        entry["clauses"].append(_sentence_around(body, match.start(), match.end()))

    for entry in occurrences.values():
        raw, needle = entry["raw"], entry["needle"]
        holders = [i for i, text in enumerate(texts) if needle.search(text)]
        if not holders:
            unlocated.append(raw)
            continue
        if len(holders) == 1:
            # Exactly one dispatch in the whole record prints this number. That
            # is the strongest placement available; wording is only needed to
            # choose among competing holders.
            best_i, best_score = holders[0], None
        else:
            tokens = []
            for clause in entry["clauses"]:
                tokens.extend(_context_tokens(clause))
            token_holders = [
                [i for i, text in enumerate(lowered) if tok in text] for tok in tokens
            ]
            best_i, best_score = -1, 0.0
            for i in holders:
                score = 0.0
                for in_this in token_holders:
                    if i in in_this:
                        # 1/df: "nvidia" in 148 dispatches adds ~0.01, a name in
                        # two dispatches adds 0.5, a word in one adds 1.0.
                        score += 1.0 / len(in_this)
                if score > best_score + 1e-9:
                    best_i, best_score = i, score
            if best_i < 0 or best_score < 0.5:
                unlocated.append(raw)
                continue
        rows.append({"figure": raw, "event": events[best_i]})
        cited.add(events[best_i].id)
    return rows, unlocated, cited


CORRECTION_LABEL = "correction"


def correction_url(
    site_url: str,
    path: str,
    page_title: str | None = None,
    issue_label: str = CORRECTION_LABEL,
) -> str:
    """A prefilled public issue — the only correction channel the site has.

    A form with no backend behind it would be worse than no form: it collects a
    reader's effort and silently discards it. This opens the tracker with the
    page URL already in the body, so reporting a mistake is one click and the
    report has somewhere to land.

    The issue carries the page's own title as well as its path: a tracker full
    of "Correction: /events/0036f12a16a40866" is unreadable by the person who
    has to triage it, and a bare path also fails GitHub's own search. The label
    puts reports in one queue instead of the general inbox.
    """
    from urllib.parse import quote

    head = (page_title or "").strip()
    if len(head) > 90:
        head = head[:89].rstrip() + "…"
    title = f"Correction: {head} — {path}" if head else f"Correction: {path}"
    body = (
        f"Page: {site_url.rstrip('/')}{path}\n"
        f"Path: {path}\n\n"
        "What is wrong:\n\n"
        "Which part of the record is affected (figure / date / company / link):\n\n"
        "What the linked source says instead:\n"
    )
    query = f"title={quote(title)}&body={quote(body)}"
    if issue_label:
        query += f"&labels={quote(issue_label)}"
    return f"https://github.com/caicai202/signal-desk/issues/new?{query}"


def correction_link_html(site_url: str) -> str:
    """The generic entry on /corrections/, prefilled like every page-level one.

    This string is injected into a paragraph rendered with `|safe`, so it skips
    the autoescaping that the per-page links get from Jinja. The query string's
    `&` separators therefore have to be escaped here, once: leaving them raw is
    tolerated by browsers but is not valid HTML, and encoding the whole URL
    would turn the separators into `%26` and break the form.
    """
    from urllib.parse import quote

    title = quote("Correction or source question")
    body = quote(
        f"Site: {site_url.rstrip('/')}\n\n"
        "Page URL (if this is about a specific dispatch, dossier or deep dive):\n\n"
        "What is wrong:\n\n"
        "What the linked source says instead:\n"
    )
    params = f"title={title}&body={body}&labels={quote(CORRECTION_LABEL)}"
    href = (
        "https://github.com/caicai202/signal-desk/issues/new?"
        + params.replace("&", "&amp;")
    )
    return f'<a href="{href}" rel="nofollow">{href}</a>'


def _parse_brief_body(body: str) -> list[dict]:
    """Turn generated text into heading/paragraph blocks for the template.

    Heading detection is shared with the generation gate (briefs.py) so a line
    the pipeline counts as a section head is the line that becomes an <h2>.
    """
    from ..pipeline.briefs import looks_like_heading

    blocks: list[dict] = []
    for chunk in re.split(r"\n\s*\n", body.strip()):
        text = chunk.strip()
        if not text:
            continue
        lines = [l.strip() for l in text.split("\n") if l.strip()]
        for line in lines:
            if looks_like_heading(line):
                blocks.append({"kind": "h2", "text": line.lstrip("#").strip()})
            else:
                blocks.append({"kind": "p", "text": line})
    return blocks


def _brief_jsonld(brief, ent: Entity, settings: Settings) -> str:
    data = {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": brief.title,
        "dateModified": brief.generated_at.isoformat() if brief.generated_at else "",
        "description": re.sub(r"\s+", " ", brief.body)[:160],
        "author": {"@type": "Organization", "name": settings.site.get("name", "")},
        "about": {"@type": "Thing", "name": ent.name},
        "publisher": {"@type": "Organization", "name": settings.site.get("name", "")},
        "mainEntityOfPage": f"{settings.site_url.rstrip('/')}{page_url('briefs', ent.slug)}",
    }
    return json.dumps(data, ensure_ascii=False)


# A wire of dispatches plus one signal dot — matches the newspaper masthead.
FAVICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<rect width="64" height="64" rx="11" fill="#14181e"/>
<path d="M14 18h36M14 29h36M14 40h20" fill="none" stroke="#fffefa" stroke-width="5" stroke-linecap="round"/>
<circle cx="47" cy="44" r="7" fill="#a8371c"/>
</svg>
"""


def _write_feeds(out_dir: Path, site_url: str, events: list, site: dict) -> None:
    """RSS 2.0 and Atom 1.0 feeds: absolute links, stable GUIDs, valid dates."""
    from datetime import timezone
    from email.utils import format_datetime
    from xml.sax.saxutils import escape, quoteattr

    root = site_url.rstrip("/")
    name = site.get("name", "Signal Desk")
    tagline = site.get("tagline", "")
    desc = re.sub(r"\s+", " ", site.get("description", "")).strip()
    title = f"{name} — {tagline}" if tagline else name
    lang = site.get("language", "en-US")
    items = [e for e in events if e.published][:60]
    last = items[0].published if items else datetime.utcnow()

    def rfc822(dt):
        d = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
        return format_datetime(d)

    def iso(dt):
        d = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
        return d.isoformat().replace("+00:00", "Z")

    def cdata(text):
        return "<![CDATA[" + (text or "").replace("]]>", "]]]]><![CDATA[>") + "]]>"

    rss = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">',
        "<channel>",
        f"<title>{escape(title)}</title>",
        f"<link>{escape(root + '/')}</link>",
        f"<description>{escape(desc)}</description>",
        f"<language>{escape(lang)}</language>",
        f"<lastBuildDate>{rfc822(last)}</lastBuildDate>",
        f'<atom:link href={quoteattr(root + "/feed.xml")} rel="self" type="application/rss+xml"/>',
    ]
    for e in items:
        link = root + page_url("events", e.id)
        note = e.editor_note or e.so_what or e.summary or ""
        html = f"<p>{note}</p>"
        if e.image_path:
            html += f'<p><img src="{root}{e.image_path}" alt=""></p>'
        html += f'<p>Filed by {e.source_name}. <a href="{link}">Full dispatch</a>.</p>'
        rss += [
            "<item>",
            f"<title>{escape(e.title)}</title>",
            f"<link>{escape(link)}</link>",
            f'<guid isPermaLink="true">{escape(link)}</guid>',
            f"<pubDate>{rfc822(e.published)}</pubDate>",
            f"<category>{escape(getattr(e, 'topic_label', None) or e.category or '')}</category>",
            f'<source url={quoteattr(e.url or root)}>{escape(e.source_name or "")}</source>',
            f"<description>{cdata(html)}</description>",
            "</item>",
        ]
    rss += ["</channel>", "</rss>"]
    (out_dir / "feed.xml").write_text("\n".join(rss), encoding="utf-8")

    atom = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<feed xmlns="http://www.w3.org/2005/Atom">',
        f"<title>{escape(title)}</title>",
        f"<subtitle>{escape(desc)}</subtitle>",
        f'<link href={quoteattr(root + "/")}/>',
        f'<link rel="self" href={quoteattr(root + "/atom.xml")}/>',
        f"<id>{escape(root + '/')}</id>",
        f"<updated>{iso(last)}</updated>",
        f"<author><name>{escape(name)}</name></author>",
    ]
    for e in items:
        link = root + page_url("events", e.id)
        note = e.editor_note or e.so_what or e.summary or ""
        atom += [
            "<entry>",
            f"<title>{escape(e.title)}</title>",
            f'<link href={quoteattr(link)}/>',
            f"<id>{escape(link)}</id>",
            f"<updated>{iso(e.published)}</updated>",
            f'<summary type="html">{escape(note)}</summary>',
            "</entry>",
        ]
    atom += ["</feed>"]
    (out_dir / "atom.xml").write_text("\n".join(atom), encoding="utf-8")
