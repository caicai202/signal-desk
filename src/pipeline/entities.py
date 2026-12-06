"""Entity extraction: known gazetteer match + automatic discovery of new orgs."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml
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
    # --- evidence from the 2026-12-01 audit of 64 single-link entities ---
    # Every word below actually reached production as a "company" because it
    # was capitalised inside a title-case headline ("Who Dropped The Ball",
    # "Room for 1 Winner"). No capitalisation rule can separate these from a
    # real name — `Now` and `Nuvacore` have identical case profiles — so the
    # vocabulary is the only honest gate. Each entry is a recorded event.
    "administration", "ball", "complicating", "democrats", "dropped",
    "empire", "founders", "interest", "irish", "need", "now", "per",
    "probably", "room", "sheet", "stealth", "unclear", "unicorns",
    "unpacking", "winner",
    # "Work" survived only as the left half of the cross-sentence join
    # "Chat and Work. OpenAI" — an ordinary noun in every reading.
    "work",
    # --- evidence from the 2026-12-06 audit of the 195 stored entities ---
    # A second wave of sentence-initial or title-case words that reached the
    # database as "companies" and would publish as soon as a second event
    # mentioned them ("Enterprises" and "AWS's" both had two). The plural form
    # is listed separately because the plural gate below only knows singular
    # stems that are themselves listed.
    "among", "asked", "bottom", "current", "during", "explaining", "get",
    "his", "quick", "running", "revealed", "starting", "you", "sen",
    "invent", "export", "insights", "method", "takeaways", "fears", "woes",
    "troubling", "exceeding", "inside",
    # generic collective nouns, singular and plural
    "firm", "firms", "agent", "agents", "service", "services", "customer",
    "customers", "competitor", "competitors", "developer", "developers",
    "worker", "workers", "user", "users",
}

# Contraction stems, not words: a candidate immediately followed by 't/'s/'re
# and whose stem is listed here is the fragment of a contraction ("Doesn't" ->
# "Doesn"), never a name. Kept separate from COMMON_WORDS because the stem
# alone ("doesn") is not an English word and must not be treated as one.
CONTRACTION_STEMS = {
    "doesn", "isn", "don", "won", "can", "didn", "hasn", "haven", "aren",
    "wasn", "weren", "couldn", "wouldn", "shouldn", "ain", "mustn", "needn",
}

# One capitalised token, optionally dotted ("Ripik.ai"), never ending on the
# sentence period. The old pattern let a trailing "." join two sentences into
# one candidate ("Chat and Work. OpenAI" -> "Work OpenAI").
_NAME_TOKEN = r"[A-Z][A-Za-z0-9&]*(?:\.[A-Za-z0-9&]+)*"
_NAME_SEQ = re.compile(rf"\b({_NAME_TOKEN}(?:\s+{_NAME_TOKEN}){{0,2}})\b")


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
    # Reached production as "companies" on 2026-12-01: places, states and one
    # university. A dossier is still useful here, so they are re-filed as
    # topics rather than deleted — the fix is the kind, not the entity.
    "belgium", "iran", "texas", "virginia", "sydney", "yale",
}

# Terms that name a concept or a rule, never a company.
TOPIC_TERMS = {
    "gpus", "gpu", "ai act", "ai regulation", "export controls",
    "data center", "data centres", "semiconductors", "inference",
}


@dataclass(frozen=True)
class EntityVocab:
    """Vocabulary that comes from config, never from a second list in Python."""

    products: frozenset[str]
    categories: frozenset[str]
    hold: dict[str, str]  # entity key -> why it is withheld from publication
    aliases: dict[str, str]  # name -> the entity that name belongs to


SITE_YAML = Path(__file__).resolve().parents[2] / "config" / "site.yaml"
_VOCAB: EntityVocab | None = None
_VOCAB_STAMP: float | None = None


def _read_vocab() -> EntityVocab:
    try:
        raw = yaml.safe_load(SITE_YAML.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        raw = {}
    rules = raw.get("entity_rules") or {}
    products = (raw.get("entities") or {}).get("products") or {}
    return EntityVocab(
        products=frozenset(str(k).strip().lower() for k in products),
        categories=frozenset(
            str(v).strip().lower() for v in (rules.get("categories") or [])
        ),
        hold={
            str(k).strip().lower(): str(v or "")
            for k, v in (rules.get("hold") or {}).items()
        },
        aliases={
            str(k).strip().lower(): str(v).strip()
            for k, v in (rules.get("aliases") or {}).items()
        },
    )


def entity_vocab(force: bool = False) -> EntityVocab:
    """`config/site.yaml` as a vocabulary, cached until the file changes.

    `site.yaml` is the single source of truth for which names are products,
    which words are category topics, and which entities are on editorial hold.
    Keeping the list here as well would drift; the mtime check makes an edit to
    the YAML take effect immediately, including inside a running test suite.
    """
    global _VOCAB, _VOCAB_STAMP
    try:
        stamp = SITE_YAML.stat().st_mtime
    except OSError:
        stamp = -1.0
    if force or _VOCAB is None or stamp != _VOCAB_STAMP:
        _VOCAB = _read_vocab()
        _VOCAB_STAMP = stamp
    return _VOCAB


def classify_kind(name: str, vocab: EntityVocab | None = None) -> str:
    """Best guess at what kind of thing a discovered name is."""
    key = (name or "").strip().lower()
    v = vocab or entity_vocab()
    # Products first: a product is not a company, and the distinction is what
    # keeps /companies/ from slowly filling with software names.
    if key in v.products:
        return "product"
    if key in v.categories:
        return "topic"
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
    # A possessive is grammar, not a name: "AWS's dominance" is the subject
    # "AWS". The extractor skips the possessive when the bare form is already
    # known, and cleanup merges rows written before that fix. It is not decided
    # here, because a real brand can be written only possessively ("Denny's").
    # A plural of an ordinary noun is still that noun: "Firms", "Enterprises",
    # "Services". Only the singular stem needs to be listed.
    if key.endswith("s") and (
        key[:-1] in COMMON_WORDS or key[:-1] in BLOCKLIST or key[:-1] in STOPWORDS
    ):
        return True
    # A name that still carries an entity reference is a decoding artifact,
    # not a name: "S&amp" was created when `&` terminated the token regex.
    if re.search(r"&(?:amp|lt|gt|quot|nbsp|#\d{1,6});?", key):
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
    name: str,
    derived: int | bool,
    event_count: int = 0,
    *,
    curated: bool = True,
    vocab: EntityVocab | None = None,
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

    `entity_rules.hold` in site.yaml withholds an entity regardless of grade.
    It is a review queue, not a blacklist: the row keeps its `kind` and links,
    and removing the entry restores publication. Every check that decides
    whether a page exists goes through this function, so a held entity cannot
    leak in through a second code path.
    """
    v = vocab or entity_vocab()
    if (name or "").strip().lower() in v.hold:
        return False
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
    # "Denny's" -> "dennys", not "denny-s": an apostrophe is orthography, not
    # a word boundary, and a published dossier should not carry it in the URL.
    cleaned = (value or "").lower().replace("'", "").replace("\u2019", "")
    return re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")


class EntityExtractor:
    def __init__(self, settings: Settings, db: Database):
        self.settings = settings
        self.db = db
        self.vocab = entity_vocab()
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
    def _bare_form_occurs(token: str, text: str) -> bool:
        """True if `token` appears on its own, not as the possessive "token's".

        "Rival, a startup… Rival's challenge" uses the name both bare and as a
        possessive. Writing the possessive as a separate entity produces a row
        keyed `rival's` with slug `rivals` — and, when the possessive comes
        first in the text, it swallows the bare mention entirely. A brand that
        is *only* ever written possessively ("Denny’s welcomes…") has no bare
        form, so the apostrophe there is part of the name and must be kept.
        """
        pattern = (
            r"(?<![A-Za-z])" + re.escape(token) + r"(?![A-Za-z])(?![’']s\b)"
        )
        return bool(re.search(pattern, text))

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

    def extract(self, text: str, source_name: str = "") -> list[Mention]:
        """Find entities in text and persist any new ones. Returns unique mentions.

        `source_name` is the outlet that published the text. A candidate that
        is just the outlet's own name is the publisher, not the subject.
        """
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
            if not re.search(
                r"(?<![a-z])" + re.escape(key) + r"(?![a-z])", text, re.IGNORECASE
            ):
                continue
            # Stored rows skipped this check entirely, which is exactly how
            # "Now" / "York" kept growing: a row that entered once matched
            # forever, in any casing. The same-document lower-case evidence is
            # the only reliable signal left, because a title-case headline
            # capitalises ordinary words and real names identically.
            if mention.derived and self._also_lowercase(mention.name, text):
                continue
            found[key] = mention

        # 2) discover unknown capitalized sequences (e.g. "Anthropic", "CoreWeave")
        # finditer, not findall: the apostrophe rules below need to know what
        # immediately follows the match in the source text.
        for match in _NAME_SEQ.finditer(text):
            raw = match.group(1)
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
            # The outlet's own name is never the subject of its own story:
            # "FlipItMoney" was created exactly this way.
            if source_name and slugify(name) == slugify(source_name):
                continue

            # An apostrophe straight after the token means the match stopped
            # inside a longer word. Three different cases, three fates:
            #   "Doesn't"  -> the stem of a contraction: not a name at all
            #   "Rival's"  -> a possessive of a name the text also uses bare:
            #                 keep the bare form (see _bare_form_occurs)
            #   "Denny's"  -> a brand written only possessively: keep it whole,
            #                 but hold it back until a second outlet mentions it
            possessive = False
            apos = re.match(r"['\u2019]([a-z]{1,2})\b", text[match.end():])
            if apos and len(parts) == 1:
                suffix = apos.group(1).lower()
                if suffix == "t" and name.lower() in CONTRACTION_STEMS:
                    continue
                if suffix == "s":
                    if name.lower() in found or name.lower() in self.known:
                        # The bare name is already a subject in this article or
                        # in the vocabulary: "AWS's share" is the same subject
                        # as "AWS", not a company of its own.
                        continue
                    if self._bare_form_occurs(name, text):
                        name = raw
                    else:
                        possessive = True
                        name = raw + apos.group(0)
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
            # A possessive brand ("Denny's") is always grade 2: the possessive
            # itself is evidence that the headline is using the name
            # attributively ("Denny's welcomes…"), which is weaker than a
            # company appearing as the subject of a deal.
            confident = not possessive and (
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
            # An alias is a name that belongs to another subject: Starlink is a
            # SpaceX division, so a second dossier under its own name would be a
            # two-story stub split off the page that already tells the story.
            # The mention itself is rewritten too, so the rewrite prompt and the
            # event's entity links both name the subject, not the division.
            target_name = self.vocab.aliases.get(mention.name.lower())
            if target_name and target_name.lower() != mention.name.lower():
                target = self.known.get(target_name.lower())
                mention.name = target_name
                mention.slug = target.slug if target else slugify(target_name)
                mention.kind = target.kind if target else mention.kind
                mention.derived = 0
            entity = self.db.ensure_entity(
                mention.name, mention.slug, mention.kind,
                mention.description, int(mention.derived),
            )
            mention.db_id = entity.id  # type: ignore[attr-defined]
            result.append(mention)
        # An article that names both the division and the company ("SpaceX
        # denied a report that Iran used Starlink…") must not list the subject
        # twice, once per spelling.
        unique: list[Mention] = []
        seen: set[int] = set()
        for mention in result:
            eid = getattr(mention, "db_id", None)
            if eid is not None and eid in seen:
                continue
            if eid is not None:
                seen.add(eid)
            unique.append(mention)
        return unique
