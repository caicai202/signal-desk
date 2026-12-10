"""Publisher quality gate — keep only credible sources in the archive.

Google News aggregates thousands of outlets, many of them SEO content farms
that rewrite wire copy. Letting those into an "event database" destroys
credibility and gives the LLM low-grade material to work with.

Strategy: allowlist of known credible publishers, plus an explicit blocklist
for farms that occasionally slip through under a recognizable name.

- Unresolvable Google News links (still news.google.com) are judged by the
  publisher name Google reports, not waved through.
- Direct-source feeds (TechCrunch, MIT TR, Crunchbase, CNBC, Hacker News) are
  pre-vetted by config and bypass this gate. The synthetic ``archive`` probe
  used when re-checking stored rows does NOT bypass it.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from ..sources.base import Item

# Synthetic source id used by the site generator when re-validating rows that
# are already in the database. It must never be treated as a pre-vetted feed.
ARCHIVE_SOURCE_ID = "archive"

# Credible business/tech publishers — domains we are happy to cite.
#
# Deliberately narrow. This is an AI-business event database, not a general
# news aggregator: a relevant Google News query still surfaces stock-tip blogs,
# regional tabloids, consumer gadget reviews and SEO rewrites. Every domain
# below publishes original business/technology reporting. Anything not listed
# is rejected for Google News items.
ALLOWLIST = {
    # wires & major business press
    "reuters.com", "bloomberg.com", "apnews.com", "ft.com", "wsj.com",
    "nytimes.com", "thetimes.com", "economist.com", "fortune.com",
    "forbes.com", "cnbc.com", "barrons.com", "marketwatch.com",
    "theguardian.com", "politico.com", "npr.org", "bbc.com", "bbc.co.uk",
    # tech / AI trade press
    "techcrunch.com", "theverge.com", "technologyreview.com",
    "news.crunchbase.com", "arstechnica.com", "wired.com",
    "theinformation.com", "axios.com", "venturebeat.com",
    "theregister.com", "the-decoder.com", "businessinsider.com",
    "theatlantic.com", "semafor.com",
    # primary sources & research
    "arxiv.org", "nature.com", "science.org", "ieee.org",
    "nvidia.com", "openai.com", "anthropic.com", "google.com",
    "microsoft.com", "meta.com", "apple.com", "amazon.com",
    "sec.gov", "ftc.gov", "ec.europa.eu", "europa.eu",
    # Added 2026-12-10 after the content-supply audit: two of them are already
    # configured tier-1 direct feeds (siliconangle, infoq), so their stories were
    # being kept via the direct feed and dropped when the *same publisher*
    # arrived through a Google News query. The third (tech.eu) covers European
    # startup/funding news, a category the archive barely has. Each domain was
    # checked against the article that a live Google News query returned:
    # HTTP 200, publication date present, on-topic headline.
    "siliconangle.com", "infoq.com", "tech.eu",
}

# Publisher display names, as Google News reports them in <source>. Only used
# when a Google News redirect could not be decoded and the real domain is
# therefore unknown — in that case the name is the only signal we have, and an
# unrecognised name means the item is dropped rather than waved through.
TRUSTED_NAMES = {
    "cnbc", "cnbc technology", "bloomberg", "bloomberg.com", "reuters",
    "wsj", "the wall street journal", "techcrunch", "techcrunch ai",
    "the information", "fortune", "forbes", "axios", "the guardian",
    "the times", "the new york times", "new york times", "financial times",
    "ft", "wired", "the verge", "ars technica", "mit technology review",
    "the decoder", "venturebeat", "barrons", "marketwatch", "politico",
    "npr", "bbc", "bbc news", "the economist", "ap news",
    "associated press", "crunchbase news", "the register",
    "business insider", "axios tech", "the atlantic",
}

# Explicit denylist, kept as documentation and a second line of defence: these
# are outlets that slipped into earlier allowlists and produced low-grade
# content (stock tips, gadget reviews, wire rewrites, off-topic TV news).
BLOCKLIST = {
    # SEO farms / aggregators / crypto promos
    "biggo.com", "finance.biggo.com", "wisevoter.com", "kalkinemedia.com",
    "neoteo.com", "superpowerdaily.com", "247wallst.com", "ppc.land",
    "cryptobriefing.com", "kucoin.com", "coinpaper.com",
    "karlobag.eu", "ceo.com.pl", "pasqualepillitteri.it", "eletsonline.com",
    "memeburn.com", "iolite.net", "legaldesire.com", "briefs.co",
    "globaladvisoryexperts.com", "green-keys.info", "waya.media",
    "bioengineer.org", "diplomacyandlaw.com", "en.fnnews.com",
    "ffnews.com", "tradingkey.com", "mlq.ai", "explainx.ai",
    # investment-tip / stock-promo sites, not business reporting
    "seekingalpha.com", "investors.com", "morningstar.com",
    "finance.yahoo.com", "moneycontrol.com", "theglobeandmail.com",
    # regional tabloids, consumer gadget blogs, thin trade sites
    "timesofindia.indiatimes.com", "hindustantimes.com",
    "economictimes.indiatimes.com", "ndtv.com", "koreatimes.co.kr",
    "straitstimes.com", "theaustralian.com.au", "newsinfo.inquirer.net",
    "gulfbusiness.com", "inc42.com", "bwdisrupt.com", "startuphub.ai",
    "aifundingtracker.com", "analyticsindiamag.com",
    "interestingengineering.com", "zdnet.com", "cnet.com",
    "engadget.com", "gizmodo.com", "metro.co.uk", "independent.co.uk",
    "medium.com", "broadbandbreakfast.com", "statnews.com",
    # general-interest TV news that floods Google News with off-topic items
    "abcnews.go.com", "abcnews.com", "cbsnews.com", "nbcnews.com",
    "usatoday.com", "aljazeera.com", "dw.com", "france24.com",
}


def _domain(item: Item) -> str:
    try:
        return urlparse(item.url).netloc.lower().replace("www.", "")
    except Exception:
        return ""


def _matches(domain: str, candidates: set[str]) -> bool:
    """Exact match or subdomain of any candidate."""
    for base in candidates:
        if domain == base or domain.endswith("." + base):
            return True
    return False


# Vendor newsrooms are mostly product marketing. They are legitimate primary
# sources, but an Apple "(RED)" product launch is not an AI-business event —
# only items that actually concern AI or compute belong in the archive.
VENDOR_NEWSROOMS = {
    "apple.com", "microsoft.com", "meta.com", "nvidia.com", "openai.com",
    "anthropic.com", "google.com", "blog.google", "amazon.com",
}

AI_SIGNAL = re.compile(
    r"\b(ai|a\.i\.|artificial intelligence|intelligence|machine learning|"
    r"models?|llm|agents?|inference|training|"
    r"chips?|gpu|gpus|semiconductors?|data cent(?:er|re)|"
    r"copilot|gemini|claude|chatgpt|siri|neural|transformers?)\b",
    re.I,
)


def credibility_reason(item: Item) -> str | None:
    """Why the publisher gate rejects this item, or None when it passes.

    Same decision order and same predicates as `is_credible` below — that
    function is now a thin wrapper over this one, so the run report can name the
    reason without a second, drifting copy of the rules.
    """
    domain = _domain(item)
    name = (item.source_name or "").strip().lower()

    # 1) Unresolved Google redirect: the domain is hidden, so the allowlist
    # cannot decide. Google does report the publisher *name*, and an
    # unrecognised name is dropped — waving these through is exactly how
    # blacklisted farms used to reach the archive.
    if domain in ("news.google.com", "google.com") and "/rss/articles/" in item.url:
        return None if name in TRUSTED_NAMES else "gn_untrusted_name"

    # 2) Explicit denylist wins over everything, including a trusted name.
    if domain and _matches(domain, BLOCKLIST):
        return "blocklisted_domain"

    # 3) Vendor newsrooms are legitimate primary sources but mostly publish
    # product marketing; only AI/compute items belong here.
    if domain and _matches(domain, VENDOR_NEWSROOMS):
        if not AI_SIGNAL.search(f"{item.title} {item.summary}"):
            return "vendor_no_ai_signal"

    # 4) Allowlisted publisher domain.
    if domain and _matches(domain, ALLOWLIST):
        return None

    # 5) Publisher name we trust, even on a domain not in the allowlist
    # (e.g. Business Insider, The Atlantic).
    if name in TRUSTED_NAMES:
        return None

    # 6) Hand-picked direct feeds (TechCrunch, Crunchbase, MIT TR, CNBC, HN,
    # GDELT) are pre-vetted in config/sources.yaml. The archive probe is NOT
    # one of them — it must earn its place through 4) or 5).
    if (
        item.source_id
        and item.source_id != ARCHIVE_SOURCE_ID
        and not item.source_id.startswith("gn_")
    ):
        return None

    # 7) Unknown publisher.
    return "domain_not_allowlisted"


def is_credible(item: Item) -> bool:
    """True if the item should be kept.

    The decision is driven by the publisher DOMAIN first, not by the source id.
    That matters because the site generator re-checks archived rows using a
    synthetic probe item with ``source_id="archive"``: under the old
    "anything that is not a gn_ feed is pre-vetted" rule, every archived row
    skipped the allowlist entirely, so a blocked farm that had already been
    stored could never be filtered out again.

    Order of evaluation:
      1. Unresolved Google redirect -> judge by the publisher *name* only.
      2. Explicit blocklist -> always rejected.
      3. Vendor newsroom -> needs an AI/compute signal.
      4. Allowlisted domain -> accepted.
      5. Trusted publisher name -> accepted (covers outlets resolved to a
         domain we have not enumerated).
      6. Hand-picked direct feed from config/sources.yaml -> accepted.
      7. Anything else -> rejected.
    """
    return credibility_reason(item) is None


def low_quality_ratio(items: list[Item]) -> float:
    """Diagnostic: share of items from blocked domains."""
    if not items:
        return 0.0
    return sum(1 for i in items if not is_credible(i)) / len(items)
