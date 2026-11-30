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
ALLOWLIST = {
    # wires & major business
    "reuters.com", "bloomberg.com", "apnews.com", "ft.com", "wsj.com",
    "nytimes.com", "thetimes.com", "economist.com", "fortune.com",
    "forbes.com", "cnbc.com", "marketwatch.com", "investors.com",
    "seekingalpha.com", "barrons.com", "morningstar.com", "finance.yahoo.com",
    "moneycontrol.com", "theglobeandmail.com", "abcnews.go.com",
    "abcnews.com", "cbsnews.com", "nbcnews.com", "usatoday.com",
    "aljazeera.com", "dw.com", "france24.com", "independent.co.uk",
    "timesofindia.indiatimes.com", "hindustantimes.com", "economictimes.indiatimes.com",
    # tech media
    "techcrunch.com", "theverge.com", "technologyreview.com",
    "news.crunchbase.com", "arstechnica.com", "wired.com",
    "theregister.com", "theinformation.com", "axios.com",
    "broadbandbreakfast.com", "the-decoder.com", "venturebeat.com",
    "zdnet.com", "cnet.com", "engadget.com", "gizmodo.com",
    "interestingengineering.com", "startuphub.ai", "aifundingtracker.com",
    "analyticsindiamag.com", "inc42.com", "bwdisrupt.com",
    "straitstimes.com", "koreatimes.co.kr", "theaustralian.com.au",
    "newsinfo.inquirer.net", "gulfbusiness.com", "ndtv.com",
    "bbc.com", "bbc.co.uk", "theguardian.com", "metro.co.uk",
    "politico.com", "npr.org", "statnews.com", "axios.com",
    # primary sources / research
    "arxiv.org", "nature.com", "science.org", "ieee.org",
    "nvidia.com", "openai.com", "anthropic.com", "google.com",
    "microsoft.com", "meta.com", "apple.com", "amazon.com",
    "sec.gov", "ftc.gov", "ec.europa.eu", "europa.eu",
    "medium.com",  # only when the byline itself names a credible outlet
}

# Known SEO farms / aggregators / low-signal sites seen in the feed.
BLOCKLIST = {
    "biggo.com", "finance.biggo.com", "wisevoter.com", "kalkinemedia.com",
    "neoteo.com", "superpowerdaily.com", "247wallst.com", "ppc.land",
    "cryptobriefing.com", "kucoin.com", "coinpaper.com",
    "karlobag.eu", "ceo.com.pl", "pasqualepillitteri.it", "eletsonline.com",
    "memeburn.com", "iolite.net", "legaldesire.com", "briefs.co",
    "globaladvisoryexperts.com", "green-keys.info", "waya.media",
    "bioengineer.org", "diplomacyandlaw.com", "en.fnnews.com",
    "ffnews.com", "tradingkey.com", "mlq.ai", "explainx.ai",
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


def is_credible(item: Item) -> bool:
    """True if the item should be kept.

    Only Google News items are gated: those are aggregated from thousands of
    unknown outlets. Direct-configured sources (TechCrunch, Crunchbase, MIT TR,
    CNBC, HN) were hand-picked in sources.yaml and bypass this gate.
    """
    domain = _domain(item)

    # Unresolved Google redirect — cannot judge the publisher; keep so the
    # event survives until a later run can decode and re-evaluate it.
    if domain in ("news.google.com", "google.com") and "/rss/articles/" in item.url:
        return True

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
