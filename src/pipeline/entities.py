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
    # Words that reached production from real headlines on 2026-12-01.
    # "Israel to Install 200,000 Nvidia Chips..." — an ordinary verb that is
    # only capitalised because the whole headline is in title case, so the
    # lower-case-occurrence heuristic cannot see it.
    # "$4.7 Billion Acquisition of ..." / "Acquisition Interest" — an ordinary
    # noun in the same family as the deal words below.
    "install", "acquisition",
    # generic deal / legal / market nouns — events, not organisations
    "merger", "buyout", "spinoff", "stake", "bid", "pact", "antitrust",
    "probe", "ruling", "verdict", "hearing", "testimony", "shutdown",
    "outage", "layoffs", "earnings", "guidance", "forecast", "rollout",
    "partnership", "lawsuit", "settlement", "appeal", "trial", "subpoena",
    # Nouns and adjectives that kept slipping through auto-discovery. Every
    # entry here was observed on a real thin page (Board, Mystery, November,
    # Valued) before being added — this list is evidence, not speculation.
    "board", "committee", "council", "panel", "division", "group", "team",
    "mystery", "valued", "value", "worth", "stake", "share", "equity",
    "analysis", "opinion", "outlook", "preview", "explainer", "column",
    "feature", "video", "podcast", "newsletter", "roundup", "briefing",
    "digest", "scoop", "story", "stories", "piece", "take", "look", "view",
    "update", "updates", "breaking", "exclusive", "editorial", "comment",
    "alert", "thread", "live", "blog", "section", "topic", "topics", "tag",
    "index", "list", "guide", "tips", "advice", "worst", "thing", "things",
    "way", "ways", "reason", "reasons", "sign", "signs", "signal", "signals",
    "trend", "trends", "shift", "move", "moves", "step", "steps", "path",
    "plan", "plans", "push", "bet", "bets", "race", "wave", "boom", "bust",
    "surge", "slump", "rally", "plunge", "selloff", "correction", "bubble",
    "cycle", "pause", "halt", "freeze", "ban", "curb", "curbs", "cap", "caps",
    "rule", "rules", "law", "laws", "act", "bill", "policy", "policies",
    "reform", "standard", "standards", "framework", "draft", "proposal",
    "audit", "inquiry", "investigation", "complaint", "fine", "penalty",
    "tariff", "tariffs", "sanction", "sanctions", "embargo", "quota",
    "subsidy", "subsidies", "incentive", "tax", "taxes", "budget", "deficit",
    "debt", "credit", "loan", "loans", "yield", "inflation", "recession",
    "slowdown", "recovery", "output", "supply", "inventory", "backlog",
    "pipeline", "throughput", "latency", "bandwidth", "storage", "memory",
    "compute", "workforce", "headcount", "hiring", "talent", "staff",
    # "Chip" is the singular of the curated topic "chips" and was published as
    # a company page; the topic already covers the concept.
    "chip",
    # time words: a month name is never a company
    "january", "february", "march", "april", "may", "june", "july",
    "august", "september", "october", "november", "december",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
    "sunday", "month", "months", "weekend", "morning", "evening", "night",
    "quarter", "half", "decade", "holiday", "season", "edition", "issue",
    # nationality / region adjectives
    "malaysian", "japanese", "korean", "taiwanese", "israeli", "british",
    "german", "french", "dutch", "canadian", "australian", "singaporean",
    "vietnamese", "indonesian", "thai", "saudi", "emirati", "russian",
    "ukrainian", "brazilian", "mexican", "african", "asian", "western",
    "eastern", "northern", "southern", "domestic", "foreign", "national",
    "regional", "municipal",
    # outlet names and their domain fragments
    "information", "decoder", "marketwatch", "benzinga", "zacks",
    "investopedia", "thestreet", "motley fool", "seeking alpha",
    "yahoo finance", "business insider", "the atlantic", "semafor",
}

SUFFIXES = ("AI", "Labs", "Systems", "Technologies", "Tech", "Capital", "Ventures", "Ltd", "Inc")

# Geography is not a company. The site only routes three kinds
# (company -> /companies/, person -> /people/, topic -> /topics/), so a
# country or region dossier is filed as a topic rather than inventing a fourth
# directory and leaving it unlinked from every listing page.
GEOGRAPHY = {
    "beijing", "israel", "malaysia", "singapore", "japan", "korea",
    "taiwan", "india", "china", "hong kong", "vietnam", "indonesia",
    "thailand", "saudi arabia", "uae", "qatar", "germany", "france",
    "britain", "united kingdom", "ireland", "netherlands", "sweden",
    "canada", "mexico", "brazil", "australia", "washington", "brussels",
    "silicon valley", "europe", "asia", "africa", "middle east",
}

# Terms that name a concept or a rule, never a company.
TOPIC_TERMS = {
    "gpus", "gpu", "ai act", "ai regulation", "export controls",
    "data center", "data centres", "semiconductors", "inference",
}


def classify_kind(name: str) -> str:
    """Best guess at what kind of thing a discovered name is."""
    key = (name or "").strip().lower()
    if key in GEOGRAPHY:
        return "topic"
    if key in TOPIC_TERMS:
        return "topic"
    if key.endswith((" act", " bill", " policy", " regulation")):
        return "topic"
    return "company"


def is_generic_word(name: str) -> bool:
    """True if the name is an ordinary word rather than a proper name.

    Shape alone cannot separate "Nuvacore" from "Mystery" — both are single
    capitalised tokens. This is the vocabulary half of the judgement; the
    caller supplies the contextual half (does the word also appear in lower
    case in the source text, how many distinct events mention it).
    """
    key = (name or "").strip().lower()
    if not key:
        return True
    if key in BLOCKLIST or key in COMMON_WORDS or key in STOPWORDS:
        return True
    if len(key) < 3 or len(key) > 40:
        return True
    # Domain fragments accidentally promoted to entities ("Bloomberg.com" ->
    # "bloomberg-com") are never real companies.
    if re.search(r"[.\-](com|ai|io|net|org|co|tech|news|inc|ltd)$", key):
        return True
    # A compound whose parts are ordinary words ("the-decoder", "board-of-
    # directors") is a fragment, not a name.
    segments = [seg for seg in re.split(r"[.\-\s]+", key) if seg]
    if len(segments) > 1 and any(
        seg in COMMON_WORDS or seg in BLOCKLIST or seg in STOPWORDS for seg in segments
    ):
        return True
    return False


def is_publishable_entity(
    name: str, derived: int | bool, event_count: int = 0, *, curated: bool = True
) -> bool:
    """Whether an entity deserves an indexable dossier page.

    Curated gazetteer entries (derived=0) are hand-vetted and allowed, but
    only while their entry still exists in the gazetteer: `curated=False`
    marks an orphan row left behind after an entry was removed. Rendering or
    keeping such a row would resurrect a thin page on every build.

    Auto-discovered entities come in two grades:
      derived=1  confident — multi-word name, corporate suffix, or acronym.
      derived=2  ambiguous single token with no corporate shape. Stored so the
                 mention is not lost, but only published once it shows up in at
                 least two distinct events; a one-off capitalised word is far
                 more likely to be a sentence-initial noun ("Board", "Valued")
                 than a company.

    Old rows for ordinary words, outlet names and places still live in the
    database, and rendering them would recreate meaningless thin pages on every
    build.
    """
    if not derived:
        return curated
    grade = 2 if derived is True else int(derived)
    if grade >= 2 and event_count < 2:
        return False
    return not is_generic_word(name)


@dataclass
class Mention:
    name: str
    slug: str
    kind: str
    description: str = ""
    # 0 = curated gazetteer, 1 = confident auto-discovery, 2 = pending review
    derived: int = 0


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
                description=entity.description, derived=int(entity.derived or 0),
            )

    @staticmethod
    def _also_lowercase(token: str, text: str) -> bool:
        """True if `token` also occurs in the text without its capital.

        "Nuvacore" only ever appears capitalised — it is a name. "Board" and
        "Valued" usually appear in lower case elsewhere in the same headline
        ("board seat", "valued at"), which is what an ordinary noun looks like.
        This catches generic words that no hand-maintained list would predict.
        """
        exact = re.findall(r"(?<![A-Za-z])" + re.escape(token) + r"(?![A-Za-z])", text)
        anycase = re.findall(
            r"(?<![A-Za-z])" + re.escape(token) + r"(?![A-Za-z])", text, re.IGNORECASE
        )
        return len(anycase) > len(exact)

    def extract(self, text: str) -> list[Mention]:
        """Find entities in text and persist any new ones. Returns unique mentions."""
        found: dict[str, Mention] = {}

        # 1) exact matches from gazetteer (longest names first).
        # Legacy junk rows loaded from the DB must not re-enter the results --
        # otherwise one bad extraction keeps reinforcing itself forever. The
        # guard therefore applies to derived entries only: a curated topic is
        # hand-vetted even when its name also reads like an ordinary word
        # ("funding" is a legitimate topic, not a company).
        for key in sorted(self.known, key=len, reverse=True):
            mention = self.known[key]
            if mention.derived and is_generic_word(key):
                continue
            if re.search(r"(?<![a-z])" + re.escape(key) + r"(?![a-z])", text, re.IGNORECASE):
                found[key] = mention

        # 2) discover unknown capitalized sequences (e.g. "Anthropic", "CoreWeave")
        candidates = re.findall(r"\b([A-Z][A-Za-z0-9&.]+(?:\s+[A-Z][A-Za-z0-9&.]+){0,2})\b", text)
        for raw in candidates:
            raw_parts = raw.split()
            parts = [p for p in raw_parts if p.lower() not in STOPWORDS]
            if not parts:
                continue
            # A stopword inside the capitalised sequence means what is left is
            # a truncated fragment, not a name: "The New York" -> "York".
            # That exact truncation created a "York" company dossier from the
            # "- The New York Times" publisher tail. Do not blacklist "York"
            # itself (it is a real place name) — fix the truncation instead.
            if len(parts) < len(raw_parts):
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
            if is_generic_word(name):
                continue
            # Any generic token inside a longer candidate ("Board of Directors",
            # "November Data") disqualifies the whole phrase.
            if any(p.lower() in COMMON_WORDS or p.lower() in BLOCKLIST for p in parts):
                continue
            # A single capitalised word that also appears in lower case in the
            # same text is an ordinary noun, not a name.
            if len(parts) == 1 and self._also_lowercase(name, text):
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
            # Grade the discovery instead of trusting capitalisation:
            #   1 = multi-word, corporate suffix, or an acronym (IBM, TSMC, AWS)
            #   2 = bare single token -> stored, but held back from publication
            #       until it appears in at least two distinct events.
            confident = (
                len(parts) >= 2
                or any(name.lower().endswith(s.lower()) for s in SUFFIXES)
                or (name.isupper() and 2 <= len(name) <= 6)
            )
            mention = Mention(
                name=name, slug=slugify(name), kind=classify_kind(name),
                derived=1 if confident else 2,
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
