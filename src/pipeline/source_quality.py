"""Publisher quality gate — keep only credible sources in the archive.

Google News aggregates thousands of outlets, many of them SEO content farms
that rewrite wire copy. Letting those into an "event database" destroys
credibility and gives the LLM low-grade material to work with.

Strategy: allowlist of known credible publishers, plus an explicit blocklist
for farms that occasionally slip through under a recognizable name.

- Unresolvable Google News links (still news.google.com) are KEPT — we cannot
  judge the publisher, and many are legitimate.
- Direct-source feeds (TechCrunch, MIT TR, Crunchbase, CNBC, Hacker News) are
  pre-vetted by config and bypass this gate.
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

from ..sources.base import Item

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
    "theregister.com", "the-decoder.com",
    # primary sources & research
    "arxiv.org", "nature.com", "science.org", "ieee.org",
    "nvidia.com", "openai.com", "anthropic.com", "google.com",
    "microsoft.com", "meta.com", "apple.com", "amazon.com",
    "sec.gov", "ftc.gov", "ec.europa.eu", "europa.eu",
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


def is_credible(item: Item) -> bool:
    """True if the item should be kept.

    Direct-configured sources (TechCrunch, Crunchbase, MIT TR, CNBC, HN) were
    hand-picked in sources.yaml and bypass the publisher allowlist — but vendor
    newsrooms still need an AI/compute signal, otherwise consumer product
    marketing floods the archive.
    """
    domain = _domain(item)

    # Unresolved Google redirect — cannot judge the publisher; keep so the
    # event survives until a later run can decode and re-evaluate it.
    if domain in ("news.google.com", "google.com") and "/rss/articles/" in item.url:
        return True

    # Vendor newsroom gate: require an AI/compute signal in title or summary.
    if _matches(domain, VENDOR_NEWSROOMS):
        return bool(AI_SIGNAL.search(f"{item.title} {item.summary}"))

    # Only gate items whose source_id is a Google News feed.
    if not item.source_id.startswith("gn_"):
        return True

    if _matches(domain, BLOCKLIST):
        return False
    # For Google News items, require the publisher to be on the allowlist.
    return _matches(domain, ALLOWLIST)


def low_quality_ratio(items: list[Item]) -> float:
    """Diagnostic: share of items from blocked domains."""
    if not items:
        return 0.0
    return sum(1 for i in items if not is_credible(i)) / len(items)
