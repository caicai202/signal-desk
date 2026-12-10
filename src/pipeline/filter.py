"""Editorial gate: keep only business-relevant AI/tech events.

Community feeds (Hacker News) contain a lot of noise — meme titles, consumer
gripes, personal blog posts. Letting those through destroys the editorial
positioning and gives the LLM garbage to 'add value' to. This filter is a cheap
deterministic pre-gate before paying for a model call.
"""
from __future__ import annotations

import re

from ..sources.base import Item

# Strong signals this is a business event worth recording.
BUSINESS_SIGNALS = re.compile(
    r"\b(rais es?|raised|funding|series [a-f]|financing|valuation|valued at|"
    r"acqui(re|res|sition)|merger|deal|ipo|earnings|revenue|profit|lays? off|"
    r"layoffs?|hires?|appoints?|ceo|cto|cfo|launches?|releases?|unveils?|"
    r"partnership|partners with|invest(s|ment)?|report(s|ed)?|regulat|"
    r"antitrust|lawsuit|ban(s|ned)?|policy|tariff|export controls?|"
    r"data center|datacenter|gpu|chip|semiconductor|infrastructure|"
    r"benchmark|model|agent|api|open[- ]source)\b",
    re.I,
)

# Clear noise: profanity, meta memes, consumer support questions.
NOISE_SIGNALS = re.compile(
    r"\b(holy shit|ask hn|show hn|launch hn|what are you|anyone else|"
    r"help me|how do i|does anyone|tldr|meme|thanksgiving|"
    r"happy birthday|weekly threads?|monthly threads?|who is hiring|"
    r"freelance|seeking advice|rate my)\b",
    re.I,
)

# Off-topic headlines that nevertheless come from credible outlets: consumer
# gadgets, stock tips, lifestyle clickbait and general-news digests. These are
# not AI-business events and would give the LLM the wrong material to work with.
OFF_TOPIC = re.compile(
    r"\b(foldable|iphone|smartphones?|headphones?|earbuds|wearables?|"
    r"best\s+(ai\s+)?stocks?|\d+\s+(stocks?|reasons?|dividend)|"
    r"buy and hold|price target|should you (buy|invest|sell)|"
    r"dividend|stock (forecast|picks?|market today)|"
    r"dating|secretly record|recipe|celebrity|horoscope|"
    r"weekend rundown|morning rundown|weekly roundup|newsletter|podcast|"
    r"deal of the day|black friday|gift guide|holiday gift|product lineup|"
    r"collection of products|world aids day|fight against aids|"
    r"analyst rating|buy rating|hold rating|"
    r"how is the [a-z ]{2,24} handling)\b",
    re.I,
)

# "(ASX:NXL)", "(NASDAQ:TSLA)" — ticker formatting used by investment blogs.
# Legitimate business reporting rarely puts the exchange inside a headline.
# Exchange codes run up to six letters (NASDAQ, LSE, TSE).
_TICKER = re.compile(r"\([A-Z]{2,6}:[A-Z0-9]{1,6}\)")

# Named companies/models that make a community post newsworthy.
ENTITY_SIGNALS = re.compile(
    r"\b(openai|anthropic|claude|gpt[- ]?\d|google|gemini|deepmind|meta|"
    r"nvidia|microsoft|apple|amazon|aws|tesla|mistral|xai|grok|"
    r"cursor|copilot|github|hugging ?face|stability|cohere|perplexity|"
    r"llama|qwen|deepseek|kimi|claude code|chatgpt|sora|"
    r"tsmc|amd|intel|oracle|salesforce|palantir)\b",
    re.I,
)


def _latin_ratio(text: str) -> float:
    """Share of alphabetic chars that are basic Latin — keeps the site English."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if ord(c) < 128) / len(letters)


def _score_detail(item: Item) -> tuple[int, str]:
    """Return (score, reason). A negative score carries the rejection reason.

    The reason is part of the return value rather than a side effect so the run
    report can say *why* a source lost its items. The old `_score` contract
    (`-1` for everything) made "noise", "off-topic" and "weak business signal"
    indistinguishable in the only place anyone ever looked: the run log.
    """
    text = f"{item.title} {item.summary}"
    if NOISE_SIGNALS.search(text):
        return -1, "noise"
    # Consumer gadgets, stock tips and lifestyle clickbait are not AI-business
    # events, even when they originate from an otherwise credible outlet.
    if OFF_TOPIC.search(item.title) or _TICKER.search(item.title):
        return -1, "off_topic"
    # Newsletter/digest wrappers and competition promos are not discrete events.
    if re.match(r"^(the download|weekly|daily brief|roundup|podcast|listen|"
                r"our \d{4} .*competition|innovators under \d+)", item.title, re.I):
        return -1, "digest_wrapper"
    # Google News / GDELT pull in non-English headlines; the site targets
    # US/UK readers, so drop anything that is not predominantly Latin script.
    if _latin_ratio(item.title) < 0.85:
        return -1, "non_latin"
    score = len(BUSINESS_SIGNALS.findall(text))
    if BUSINESS_SIGNALS.search(item.title):
        score += 2
    has_entity = bool(ENTITY_SIGNALS.search(item.title))
    if has_entity:
        score += 2
    # Every published item must be anchored in a named AI/tech company or in a
    # strong business event. Generic headlines and community chatter stay out —
    # previously this rule only applied to Hacker News / GDELT, which let a lot
    # of off-topic wire copy through.
    if not has_entity and score < 3:
        return -1, "weak_business_signal"
    return score, ""


def _score(item: Item) -> int:
    return _score_detail(item)[0]


def reject_reason(item: Item) -> tuple[str, str] | None:
    """Why this item will not be kept, as (stage, reason). None means kept.

    Stages are the two distinct questions the gate answers, and they are kept
    apart because they call for opposite fixes:

      filtered         the story is not a business event (relevance/shape)
      quality_rejected the publisher is not acceptable (allowlist/blocklist)

    The order matches `_score` then `is_credible`, so attributing reasons never
    changes which items survive.
    """
    score, reason = _score_detail(item)
    if score < 0:
        return "filtered", reason

    from .source_quality import credibility_reason

    bad = credibility_reason(item)
    if bad:
        return "quality_rejected", bad
    return None


def attribute(items: list[Item], enabled: bool = True) -> tuple[list[Item], list[tuple[Item, str, str]]]:
    """Split items into (kept, rejected) where each rejection carries its reason.

    `rejected` entries are `(item, stage, reason)`. The kept list is identical to
    the one `filter_items` returns, in the same order — the attribution is a
    by-product of the same decision, not a second pass that could disagree.
    """
    if not enabled:
        return items, []

    kept: list[Item] = []
    rejected: list[tuple[Item, str, str]] = []
    for item in items:
        why = reject_reason(item)
        if why is None:
            kept.append(item)
        else:
            rejected.append((item, why[0], why[1]))
    return kept, rejected


def filter_items(items: list[Item], enabled: bool = True) -> tuple[list[Item], int]:
    """Return (kept items, number dropped)."""
    kept, rejected = attribute(items, enabled=enabled)
    return kept, len(rejected)


# ---------------------------------------------------------------------------
# Headline hygiene
# ---------------------------------------------------------------------------
# Aggregated feeds arrive with publication furniture still attached:
#   "… - Apple"                              (Google News publisher suffix)
#   "… | Markets P.M. for November 30 - WSJ" (WSJ daily section wrapper)
# Left in place it damages every page title, breaks entity matching and makes
# the archive read like a scrape. Strip *known* suffixes only — an unknown
# " - <words>" tail is usually part of the headline itself.

PUBLISHER_TAILS = {
    "apple", "wsj", "the wall street journal", "reuters", "bloomberg",
    "bloomberg.com", "cnbc", "cnbc technology", "the guardian", "guardian",
    "the times", "techcrunch", "techcrunch ai", "forbes", "fortune",
    "axios", "the information", "the decoder", "nvidia", "openai",
    "anthropic", "google", "microsoft", "meta", "amazon", "tesla",
    "wired", "the verge", "ars technica", "mit technology review",
    "financial times", "ft", "business insider", "the register",
    "venturebeat", "engadget", "bbc", "cnn", "npr", "the economist",
    "politico", "marketwatch", "barrons", "ap", "associated press",
    "yahoo finance", "seeking alpha", "zdnet", "cnet", "the new york times",
    "new york times", "the washington post", "washington post",
    "the telegraph", "telegraph", "nikkei", "nikkei asia", "scmp",
    "south china morning post", "the straits times", "crunchbase news",
}

_SECTION_PREFIX = re.compile(
    r"(markets?\s+[ap]\.?\s?m\.?|markets?\s+wrap|markets?\s+live|"
    r"live\s+updates?|what\s+to\s+know|morning\s+brief|evening\s+brief)",
    re.I,
)
_PUB_TAIL = re.compile(r"\s+[-\u2013\u2014|]\s+([^-\u2013\u2014|]{2,40})\s*$")


def _pub_key(text: str) -> str:
    """Comparison key for publisher names: "Barron's" == "barrons" == "Barron".

    Aggregators spell the same outlet several ways. Stripping the apostrophe
    (not the plural s) and every non-letter makes the tail comparison robust
    without any second list of spellings.
    """
    return re.sub(r"[^a-z]", "", (text or "").strip().lower().replace("'", "").replace("\u2019", ""))


_PUBLISHER_KEYS = {_pub_key(name) for name in PUBLISHER_TAILS}


def _strip_section(text: str) -> str:
    """Drop a trailing '| Markets P.M. for November 30' style wrapper."""
    m = re.search(r"\s+\|\s+", text)
    if m and _SECTION_PREFIX.match(text[m.end():]):
        return text[: m.start()].strip()
    return text


def clean_title(title: str, source_name: str = "") -> str:
    """Remove publisher and section furniture from a headline."""
    original = (title or "").strip()
    text = original
    src = (source_name or "").strip().lower()

    # The section wrapper sits before the publisher tail, and removing the
    # publisher can expose another suffix, so alternate the two passes.
    for _ in range(3):
        before = text
        text = _strip_section(text)
        m = _PUB_TAIL.search(text)
        if m:
            raw_tail = m.group(1).strip()
            # A known publisher, the feed's own name, or a ticker-formatted
            # company tail ("… - Tesla (NASDAQ:TSLA)") is publication furniture.
            # Tickers are upper-case, so test the raw tail, not the lowered one.
            # The comparison goes through _pub_key so "… - Barron's" matches
            # the configured "barrons" without hard-coding the apostrophe.
            if (
                _pub_key(raw_tail) in _PUBLISHER_KEYS
                or (src and _pub_key(raw_tail) == _pub_key(src))
                or _TICKER.search(raw_tail)
            ):
                text = text[: m.start()].rstrip(" -\u2013\u2014|:,")
        if text == before:
            break

    text = _strip_section(text).strip()
    return text or original
