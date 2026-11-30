"""Entity extraction: known gazetteer match + automatic discovery of new orgs."""
from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select

from ..config import Settings
from ..storage import Database, Entity

STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for", "of",
    "with", "from", "by", "as", "is", "are", "was", "were", "be", "been",
    "new", "newly", "after", "before", "over", "into", "its", "their", "this",
    "that", "these", "those", "has", "have", "had", "will", "would", "could",
    "says", "said", "reports", "report", "tech", "ai", "first", "last", "week",
    "day", "year", "ceo", "cto", "cfo", "startup", "company", "companies",
    "inc", "corp", "series", "funding", "valuation", "enterprise", "demand",
    "revenue", "cloud", "model", "models", "focused", "according", "people",
    "matter", "talks", "newly", "fresh", "questions", "industry", "deal",
    "missed", "how", "what", "why", "when", "where", "who", "which", "this",
    "that", "these", "those", "there", "their", "them", "then", "than",
    "but", "yet", "still", "also", "just", "only", "even", "more", "most",
    "less", "least", "much", "many", "some", "any", "all", "both", "each",
    "other", "another", "same", "different", "both", "every", "none", "one",
    "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
}

BLOCKLIST = {
    "companies", "series", "funding", "valuation", "enterprise", "demand",
    "revenue", "cloud", "model", "models", "according", "people", "matter",
    "questions", "industry", "talks", "expansion", "presence", "unit",
    "infrastructure", "behavior", "workflows", "capacity", "spending",
    "growth", "compliance", "deadlines", "investors", "customers", "cost",
    "first", "last", "week", "day", "year", "series", "round", "api",
    "funding", "chinese", "american", "european", "indian", "global", "local",
    "president", "minister", "senator", "court", "federal", "state", "city",
    "technology", "software", "hardware", "internet", "mobile", "digital",
    "security", "privacy", "research", "science", "health", "energy",
    "billion", "million", "trillion", "dollar", "percent", "quarter",
    "stocks", "stock", "shares", "own", "ownership", "close", "closing",
    "off", "open", "high", "low", "rise", "fall", "gain", "loss",
    "market", "markets", "trading", "price", "prices", "investor",
    "investors", "fund", "funds", "etf", "bond", "bonds", "crypto",
    "globe", "mail", "post", "times", "news", "daily", "journal",
    "answer", "future", "report", "brief", "review", "mirror",
    "guardian", "herald", "tribune", "sentinel", "register",
    # media brands that show up as the reporter, not the subject of an event
    "bloomberg", "reuters", "cnbc", "financial times", "wall street journal",
    "new york times", "the guardian", "bbc", "forbes", "morningstar",
    "crunchbase", "nasdaq", "washington post", "the times", "politico",
    "axios", "techcrunch", "the verge", "wired", "arstechnica",
    # geography and institutions, not companies
    "china", "taiwan", "washington", "abilene", "india", "korea",
    "khanna", "congress", "senate", "white house", "silicon valley",
}

# Ordinary English words that early auto-discovery runs promoted to company
# entities ("Follow", "Whether", "Today"...). Worse, those rows were loaded
# back from the database on every run, so the mistake reinforced itself.
# Keeping them out of extraction AND out of the rendered site is essential:
# these pages are thin content that hurts SEO and AdSense review.
COMMON_WORDS = {
    "about", "above", "across", "after", "again", "ahead", "all", "also",
    "another", "any", "around", "backed", "because", "before", "being",
    "below", "best", "big", "both", "bought", "buy", "close", "congressional",
    "could", "day", "days", "deals", "down", "each", "even", "every",
    "first", "follow", "fortune", "from", "here", "house", "how", "into",
    "its", "jury", "just", "last", "led", "less", "like", "many", "may",
    "more", "most", "much", "new", "next", "not", "off", "only", "other",
    "own", "partners", "percent", "raises", "recap", "refusal", "rocket",
    "said", "sell", "since", "some", "space", "still", "stocks", "such",
    "than", "that", "their", "them", "then", "there", "these", "they",
    "this", "those", "times", "today", "top", "tracker", "under", "until",
    "up", "videos", "was", "were", "what", "when", "where", "whether",
    "which", "while", "who", "will", "with", "would", "your", "wednesday",
    "globe", "mail", "investor", "avi", "says", "reports", "report",
    # generic deal / legal / market nouns — events, not organisations
    "merger", "buyout", "spinoff", "stake", "bid", "pact", "antitrust",
    "probe", "ruling", "verdict", "hearing", "testimony", "shutdown",
    "outage", "layoffs", "earnings", "guidance", "forecast", "rollout",
    "partnership", "lawsuit", "settlement", "appeal", "trial", "subpoena",
}

SUFFIXES = ("AI", "Labs", "Systems", "Technologies", "Tech", "Capital", "Ventures", "Ltd", "Inc")


def is_publishable_entity(name: str, derived: bool) -> bool:
    """Whether an entity deserves an indexable dossier page.

    Curated gazetteer entries (derived=0) are hand-vetted and always allowed.
    Auto-discovered entities must clear a naming sanity check: old rows for
    ordinary words, outlet names and places still live in the database, and
    rendering them would recreate meaningless thin pages on every build.
    """
    if not derived:
        return True
    key = (name or "").strip().lower()
    if len(key) < 3 or len(key) > 40:
        return False
    if key in BLOCKLIST or key in COMMON_WORDS or key in STOPWORDS:
        return False
    # Domain fragments accidentally promoted to entities ("Bloomberg.com" ->
    # "bloomberg-com") are never real companies.
    if re.search(r"[.\-](com|ai|io|net|org|co|tech|news|inc|ltd)$", key):
        return False
    return True


@dataclass
class Mention:
    name: str
    slug: str
    kind: str
    description: str = ""
    derived: bool = False


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


class EntityExtractor:
    def __init__(self, settings: Settings, db: Database):
        self.settings = settings
        self.db = db
        self.known: dict[str, Mention] = {}
        for kind, group in settings.entities.items():
            for name, meta in group.items():
                self.known[name.lower()] = Mention(
                    name=name,
                    slug=meta.get("slug", slugify(name)),
                    kind=meta.get("kind", kind.rstrip("s") if kind.endswith("s") else kind),
                    description=meta.get("desc", ""),
                )
        with db.session() as s:
            stored = s.scalars(select(Entity)).all()
        for entity in stored:
            self.known[entity.key] = Mention(
                name=entity.name, slug=entity.slug, kind=entity.kind,
                description=entity.description, derived=bool(entity.derived),
            )

    def extract(self, text: str) -> list[Mention]:
        """Find entities in text and persist any new ones. Returns unique mentions."""
        found: dict[str, Mention] = {}

        # 1) exact matches from gazetteer (longest names first).
        # Legacy junk rows loaded from the DB must not re-enter the results —
        # otherwise one bad extraction keeps reinforcing itself forever.
        for key in sorted(self.known, key=len, reverse=True):
            if key in BLOCKLIST or key in COMMON_WORDS or key in STOPWORDS:
                continue
            if re.search(r"[.\-](com|ai|io|net|org|co|tech|news|inc|ltd)$", key):
                continue
            if re.search(r"(?<![a-z])" + re.escape(key) + r"(?![a-z])", text, re.IGNORECASE):
                found[key] = self.known[key]

        # 2) discover unknown capitalized sequences (e.g. "Anthropic", "CoreWeave")
        candidates = re.findall(r"\b([A-Z][A-Za-z0-9&.]+(?:\s+[A-Z][A-Za-z0-9&.]+){0,2})\b", text)
        for raw in candidates:
            parts = [p for p in raw.split() if p.lower() not in STOPWORDS]
            if not parts:
                continue
            name = " ".join(parts)
            if name.lower() in found:
                continue
            # Must look like an org: single proper noun or ends with a known suffix
            looks_like_org = (
                len(parts) == 1 and len(name) >= 3 and not name.isupper()
                and name.lower() not in COMMON_WORDS
            ) or any(name.lower().endswith(s.lower()) for s in SUFFIXES)
            if not looks_like_org:
                continue
            if re.search(r"[.\-](com|ai|io|net|org|co|tech|news|inc|ltd)$", name.lower()):
                continue
            if (name.lower() in BLOCKLIST or name.lower() in COMMON_WORDS
                    or name.lower() in {k.split()[0] for k in BLOCKLIST}):
                continue
            # Skip fragments of an already-known multi-word entity (e.g. "Scale" from "Scale AI")
            if any(
                name.lower() != key and re.search(
                    r"(?<![a-z])" + re.escape(name.lower()) + r"(?![a-z])", key
                )
                for key in self.known
            ):
                continue
            if len(name) > 60:
                continue
            mention = Mention(
                name=name, slug=slugify(name), kind="company", derived=True
            )
            found[name.lower()] = mention
            self.known[name.lower()] = mention

        # persist & return DB-backed mentions with ids
        result: list[Mention] = []
        for mention in found.values():
            entity = self.db.ensure_entity(
                mention.name, mention.slug, mention.kind,
                mention.description, int(mention.derived),
            )
            mention.db_id = entity.id  # type: ignore[attr-defined]
            result.append(mention)
        return result
