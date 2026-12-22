"""Deep-dive briefs for the most-covered entities.

A brief synthesizes everything the archive knows about one company/person/topic
into an 800-1200 word original analysis. It is regenerated only when the
underlying event count grows meaningfully, so daily runs don't burn tokens.

These pages are the real SEO asset: original analysis that cannot be found
anywhere else, unlike aggregated event summaries.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

import httpx
from sqlalchemy import select

from ..config import Settings
from .entities import is_publishable_entity
from ..storage import Brief, Database, Entity, Event, EventEntity

SYSTEM = (
    "You are a senior business analyst writing for AI-industry professionals. "
    "Write original synthesis from the supplied facts. Never invent numbers or "
    "events. Return only the requested JSON."
)

PROMPT = """You are writing a deep-dive profile for a daily AI-business intelligence site.

Entity: {name} ({kind})
This archive has {count} discrete events about this entity. Each line in the
EVENTS list below is one dispatch: its date, the outlet that reported it, the
headline we recorded, and our editor's one-line judgment.

The page has to earn a search visit on its own: a reader arriving from Google
should get an argument they cannot assemble by reading the dispatches one by one.

Write a 1100-1500 word original analysis in plain English with:
1. An opening paragraph that states the single most important thing to
   understand about {name} right now — a falsifiable judgment, carrying at
   least one concrete number or date from the events. Not a summary of what
   happened, and never a sentence that would still be true of another company.
2. Four to six short sections with plain-text headings on separate lines, each
   tracing a theme visible in the events (capital, competition, regulatory
   exposure, product strategy, distribution, cost structure). Every claim must
   be traceable to a listed event or to arithmetic on them.
3. A closing "What to watch" section naming two or three specific, checkable
   signals — a filing, a number in an earnings report, a ruling, a hiring
   pattern — that would change the conclusion above.

Rules:
- Open on the claim itself. Never use meta-framing such as "the single most
  important thing to understand is", "this analysis will show" or "in this
  piece" — those sentences are about the essay, not the company, and they read
  as machine-written.
- Use concrete numbers, dates and named parties from the EVENTS list. Do not
  invent facts, quotes or figures that are not derivable from them.
- Attribute what you cite. The first time a section leans on a figure, a filing
  or a document, name the outlet and the date that carried it, in the sentence —
  "Bloomberg reported on December 3 that the round closed at $2.1 billion". One
  attribution per section is enough; do not stack outlets into a list, and never
  cite an outlet that is not in the EVENTS list.
- Vary the attribution. "X reported on <date> that" is a fine sentence once. Used
  to open eight sections in a row it is as visible as any other machine tell:
  fold the outlet into the clause ("the round closed at $2.1 billion, per
  Bloomberg's December 3 report"), or keep it at the end of the sentence. No
  outlet should be named more than twice in the whole piece.
- Synthesize; do not walk the events in order. One event per paragraph is a
  summary, not analysis.
- Write like an analyst with a position, not a press release. No marketing
  language, no filler, no "remains a key signal" / "highlights the importance".
- No bullet lists — flowing paragraphs under headings.
- Write every date as prose: "December 3, 2026". Never 2026-12-03, 12/03, or
  a bare month name; the archive's ISO stamps are for machines, not readers.
- Refer to the subject by name each time a sentence changes subject. Never
  open a paragraph with "It", "Its", "They" or "The company" — the reader
  arrived mid-thought and has no antecedent to attach it to.
- The title must be the judgment itself, under 90 characters, not a label
  like "Nvidia: an overview". Example: "Nvidia's risk has moved from demand
  to Washington — and to one person."

EVENTS:
{events}

Return ONLY valid JSON: {{"title": "...", "body": "..."}}
Use \\n for paragraph breaks and \\n\\n before each heading.
"""

# Fed in when the draft comes back as one continuous block. The spec asks for
# sections; the model still occasionally hands back 15 paragraphs of prose,
# which reads as a wall on a 1300-word page and gives search engines no
# structure to work with.
REHEAD_HINT = """

The draft you just wrote has no section headings — it is {paragraphs} paragraphs
of continuous prose. Rewrite it with the same argument and the same facts, but
in sections: a standalone heading line of at most eight words, then two or
three paragraphs under it. No trailing period on heading lines. Keep the
opening verdict paragraph as it is. Return the full article again as JSON.
"""

# Second pass when the draft comes back short. Expansion has to add analysis,
# not adjectives: the events are the only facts the model may use.
EXPAND_HINT = """

The draft you just wrote is {words} words, below the 1100-word floor. Rewrite it
longer by deepening the existing sections — more arithmetic on the same events,
sharper counter-arguments, the specific mechanism behind each claim. Do not pad
with adjectives, do not repeat the opening, and do not introduce any fact that
is not in the EVENTS list. Return the full article again as JSON.
"""

# Fed in when a companion dossier already covers some of the same dispatches.
# Without it the model happily writes the same governance story twice, once
# under the company name and once under the CEO's — two pages, one argument.
DIFFERENTIATE_HINT = """

A companion deep dive already exists in this archive: "{other_title}" ({other_key}).
It is built on partly overlapping dispatches. Do not restate that thesis. Write
the piece that is only true of {name}: the decisions, incentives and constraints
specific to this subject, using the dispatches the companion does not lean on.
If the archive genuinely supports only one argument, open by naming the
mechanism the companion leaves out, rather than repeating its conclusion.
"""

# Fed in when a published dossier is being refreshed. The headline is the URL's
# identity in search results and in every citation that already points here; a
# rewrite that rephrases it turns a stable asset into a page that looks new every
# month without being better.
TITLE_LOCK_HINT = """

This dossier is already published under this headline:

"{previous_title}"

Keep that headline word for word, and keep the argument it states, unless the
dispatches now listed actually contradict it — in which case open the piece by
naming the specific event that broke the old claim, and change the headline only
as far as that event requires. Growth in the count of dispatches is not by
itself a reason to move the thesis.
"""

MIN_EVENTS = 5          # evidence floor: a dossier needs five dispatches to stand
# A published dossier is an argument, not a feed. It was being rebuilt every
# morning because three new dispatches cleared the old bar, so the same URL
# carried a different headline three days running — which is worse for search
# than a week-old analysis. Twenty new dispatches is roughly a month at current
# volume: the point where the argument is genuinely out of date.
REGEN_THRESHOLD = 20
MAX_ENTITIES = 18       # cap per run to control cost

# Raised from 12 on 2026-12-06: the archive now carries seventeen subjects with
# five or more dispatches, and the twelfth-place cut was silently deciding which
# of them never got an analysis page. Eighteen still bounds a run's cost while
# leaving room for the archive to keep growing between raises.
MIN_WORDS = 900         # below this the page cannot carry an argument
MIN_HEADINGS = 3        # fewer section headings than this reads as one block
# Two dossiers built on mostly the same dispatches are one page published
# twice. A company and its CEO routinely trip this: the model writes the same
# governance story under both names.
DUPLICATE_OVERLAP = 0.7
# Below the hard limit but above this, the two pieces share a story — enough to
# require an explicit "write the different angle" instruction, not enough to
# throw one away.
PARTIAL_OVERLAP = 0.3

# The model reaches for these openers whatever the prompt says. They are
# sentences about the essay, not about the company, and they are the clearest
# "a machine wrote this" tell on the page — so they are unwrapped in code
# rather than requested away.
META_OPENERS = (
    r"the single most important thing to understand(?: about [^.]{0,90}?)? is that ",
    r"the most important thing to understand(?: about [^.]{0,90}?)? is that ",
    r"the key thing to understand(?: about [^.]{0,90}?)? is that ",
    r"what matters most(?: about [^.]{0,90}?)? is that ",
)


def word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9'\u2019-]+", text or ""))


def strip_meta_framing(body: str) -> str:
    """Drop a 'the most important thing to understand is that' wrapper.

    Only the opening paragraph is touched, and only one wrapper: the sentence
    after it is usually the real judgment, so unwrapping keeps the argument and
    deletes the throat-clearing.
    """
    if not body:
        return body
    parts = re.split(r"(\n\s*\n)", body, maxsplit=1)
    first = parts[0]
    for pattern in META_OPENERS:
        replaced = re.sub(pattern, "", first, count=1, flags=re.I)
        if replaced != first:
            replaced = replaced[:1].upper() + replaced[1:] if replaced else replaced
            parts[0] = replaced
            return "".join(parts)
    return body


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


_MONTHS = ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December")
_ISO_DATE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")


def normalize_dates(body: str) -> str:
    """Rewrite ISO dates as prose dates.

    The model alternates between "December 3, 2026" and "2026-12-03" inside the
    same paragraph, which reads as machine output. One form, applied in code,
    so it cannot drift back.
    """
    def swap(m: re.Match) -> str:
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if not 1 <= month <= 12 or not 1 <= day <= 31:
            return m.group(0)
        return f"{_MONTHS[month - 1]} {day}, {year}"

    return _ISO_DATE.sub(swap, body or "")


def is_duplicate_angle(event_ids: set, accepted: list[tuple[str, set, str]]) -> str | None:
    """Return the key this candidate duplicates, or None if the angle is new.

    `accepted` is ordered by evidence volume, so the richer dossier wins and
    the thinner retelling is the one that gets skipped.
    """
    for key, other_ids, _title in accepted:
        if jaccard(event_ids, other_ids) >= DUPLICATE_OVERLAP:
            return key
    return None


def companion_for(event_ids: set, accepted: list[tuple[str, set, str]]) -> tuple[str, str] | None:
    """The closest already-written dossier that shares part of this story."""
    best: tuple[float, str, str] | None = None
    for key, other_ids, title in accepted:
        overlap = jaccard(event_ids, other_ids)
        if PARTIAL_OVERLAP <= overlap < DUPLICATE_OVERLAP:
            if best is None or overlap > best[0]:
                best = (overlap, key, title)
    return (best[1], best[2]) if best else None


def is_current(brief, event_count: int) -> bool:
    """True when a stored dossier should be left exactly as it is.

    Two questions, in this order: does the body still pass today's gates (a
    broken page is rebuilt whenever it is found broken), and has the archive
    moved enough to make the argument stale. Growth below REGEN_THRESHOLD is
    news, not revision — the dispatches carry it, the dossier does not.
    """
    if brief is None or not getattr(brief, "event_count", 0):
        return False
    if needs_rebuild(brief):
        return False
    return event_count - brief.event_count < REGEN_THRESHOLD


def needs_rebuild(brief) -> bool:
    """True for a stored brief that would fail today's gates.

    Dossiers written before the quality gates existed sit in the archive with
    567-850 words and a meta opener; the "enough new events" rule would leave
    them in place for weeks, on the most-linked pages of the site. Rebuild them
    once, on the same floor the generator itself enforces.
    """
    body = getattr(brief, "body", "") or ""
    if word_count(body) < MIN_WORDS:
        return True
    if count_headings(body) < MIN_HEADINGS:
        return True
    return strip_meta_framing(body) != body


def looks_like_heading(line: str) -> bool:
    """A section heading as the template will render it.

    Kept here so the generator and the brief gate agree: a line the gate counts
    as a heading must be a line the page turns into an <h2>, otherwise the gate
    guarantees structure that never appears.
    """
    text = line.strip()
    if text.startswith("#"):
        text = text.lstrip("#").strip()
    if not text:
        return False
    if text.startswith(("-", "*", ">")):
        return False
    return len(text) < 70 and not text.endswith((".", "!", "?", ":", ";"))


def count_headings(body: str) -> int:
    """How many section headings a body carries."""
    return sum(
        1
        for line in (body or "").splitlines()
        if line.strip() and looks_like_heading(line)
    )


# A dossier is only as trustworthy as its numbers. Every figure in the body
# should trace back to a dispatch the dossier was built from; one that does not
# is either arithmetic on them (fine) or invented (not fine), and from the
# outside there is no way to tell which. So the count is reported every run
# rather than assumed: a page whose figures all trace is a page a reader can
# check, which is the only kind worth citing.
FIGURE_RE = re.compile(
    r"\$\s?\d[\d,.]*\s?(?:bn|billion|m\b|million|trillion|k\b)?"
    r"|\d[\d,.]*\s?(?:%|percent|bps\b|basis points)"
    r"|\d[\d,.]*\s?(?:bn|billion|million|trillion)\b",
    re.IGNORECASE,
)


def _digits(token: str) -> str:
    return re.sub(r"[^\d.]", "", token).strip(".")


def figure_corpus(events) -> str:
    """Every dispatch behind a page, as publisher text, for the figure check.

    Deliberately not the prompt lines: the prompt carries the 40 newest events,
    and a figure backed by the 60th is still sourced. Calling it stray because it
    fell outside the prompt window is a false alarm, and a false alarm repeated
    every run is how a real one gets ignored.

    Publisher text only — `editor_note` / `so_what` are written by this project,
    so a number that appears solely there is our own claim, not a citation.
    """
    rows = []
    for ev in events:
        outlet = (ev.source_name or "unattributed").strip()
        title = ev.title or ""
        summary = ev.summary or ""
        rows.append(f"- {outlet}: {title}" + (f" — {summary}" if summary else ""))
    return "\n".join(rows)


def untraced_figures(body: str, corpus: str) -> list[str]:
    """Figures in `body` whose digits appear nowhere in `corpus`."""
    haystack = _digits(corpus or "")
    stray: list[str] = []
    for match in FIGURE_RE.finditer(body or ""):
        raw = match.group(0).strip()
        digits = _digits(raw)
        if digits and digits not in haystack and raw not in stray:
            stray.append(raw)
    return stray


# Names that are real entities but too vague to anchor a deep dive, or are
# news outlets mentioned as the reporter rather than the subject of events.
STOP_ENTITY_NAMES = {
    "china", "us", "united states", "europe", "india",
    "bloomberg", "reuters", "cnbc", "financial times", "wall street journal",
    "new york times", "the guardian", "bbc", "morningstar", "forbes",
    "globe", "mail", "post", "times", "news", "daily", "journal",
}


# Topics are allowed to anchor a deep dive (chips, AI regulation, data centers
# are exactly the long-tail queries worth owning) — except for the ones whose
# name is a category rather than a subject. A "funding" brief argues nothing.
GENERIC_TOPIC_KEYS = {
    "funding", "ai", "tech", "technology", "business", "policy", "startups",
    "venture", "regulation", "markets", "industry",
}

class BriefGenerator:
    def __init__(self, settings: Settings, db: Database):
        self.settings = settings
        self.db = db

    def _call_llm(self, prompt: str) -> dict | None:
        if not self.settings.cloud_endpoint or not self.settings.cloud_access_key:
            return None
        url = self.settings.cloud_endpoint.rstrip("/") + "/.cloud/llm/chat/completions"
        payload = {
            "model": self.settings.llm_model or "auto",
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": prompt},
            ],
            "stream": True,
            "temperature": 0.6,
            "response_format": {"type": "json_object"},
        }
        headers = {
            "Content-Type": "application/json",
            "x-wb-webapp-access-key": self.settings.cloud_access_key,
        }
        try:
            with httpx.stream("POST", url, json=payload, headers=headers, timeout=120) as resp:
                if resp.status_code != 200:
                    return None
                chunks: list[str] = []
                for line in resp.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    delta = (obj.get("choices") or [{}])[0].get("delta") or {}
                    if delta.get("content"):
                        chunks.append(delta["content"])
            raw = "".join(chunks)
            raw = re.sub(r"^```(?:json)?|```$", "", raw.strip())
            data = json.loads(raw)
            return data if data.get("title") and data.get("body") else None
        except Exception:
            return None

    def generate(self, force: bool = False) -> dict:
        """Generate/refresh briefs. Returns {entity_key: status}."""
        # Candidate entities: companies and people with enough events.
        with self.db.session() as s:
            entities = list(s.scalars(select(Entity)).all())
            links = list(s.scalars(select(EventEntity)).all())
            events = {e.id: e for e in s.scalars(select(Event)).all()}
            existing = {b.entity_key: b for b in s.scalars(select(Brief)).all()}

        by_entity: dict[int, list[Event]] = {}
        for link in links:
            ev = events.get(link.event_id)
            if ev and ev.status == "published":
                by_entity.setdefault(link.entity_id, []).append(ev)

        from .entities import BLOCKLIST

        id_to_entity = {e.id: e for e in entities}

        def _briefable(ent: Entity, evs: list[Event]) -> bool:
            key = ent.key.lower()
            if len(evs) < MIN_EVENTS:
                return False
            if key in BLOCKLIST or key in STOP_ENTITY_NAMES:
                return False
            # Spend no LLM call on an entity that will not get a page: the hold
            # queue and the generic-word gate decide publication, and a dossier
            # written for a held entity is a page the site never serves.
            if not is_publishable_entity(
                ent.name,
                int(ent.derived or 1),
                len(evs),
                curated=int(ent.derived or 1) == 0,
            ):
                return False
            if ent.kind in ("company", "person"):
                return True
            # Topics: real subjects only, never a category noun.
            return ent.kind == "topic" and key not in GENERIC_TOPIC_KEYS

        candidates = [
            (id_to_entity[eid], evs)
            for eid, evs in by_entity.items()
            if eid in id_to_entity and _briefable(id_to_entity[eid], evs)
        ]
        candidates.sort(key=lambda x: len(x[1]), reverse=True)
        candidates = candidates[:MAX_ENTITIES]

        result: dict[str, str] = {}
        # Ordered by evidence volume (candidates are sorted above), so when two
        # dossiers cover the same dispatches the richer one is the one built.
        accepted: list[tuple[str, set, str]] = []
        for ent, evs in candidates:
            ids = {e.id for e in evs}
            duplicate_of = is_duplicate_angle(ids, accepted)
            if duplicate_of:
                result[ent.key] = f"duplicate of {duplicate_of}"
                continue
            old = existing.get(ent.key)
            # Frozen while the archive has not moved much and the body still
            # passes the gates; a stale thin dossier is rebuilt here instead.
            if not force and is_current(old, len(evs)):
                result[ent.key] = "current"
                accepted.append((ent.key, ids, old.title or ent.name))
                continue

            evs_sorted = sorted(evs, key=lambda e: e.published or datetime.min, reverse=True)
            lines = []
            for ev in evs_sorted[:40]:
                judgment = ev.editor_note or ev.so_what or ""
                outlet = (ev.source_name or "unattributed").strip()
                lines.append(
                    f"- {ev.published.strftime('%Y-%m-%d') if ev.published else 'n/a'} · "
                    f"{outlet}: {ev.title}" + (f" — {judgment}" if judgment else "")
                )
            prompt = PROMPT.format(
                name=ent.name, kind=ent.kind, count=len(evs), events="\n".join(lines)
            )
            companion = companion_for(ids, accepted)
            if companion:
                prompt += DIFFERENTIATE_HINT.format(
                    other_title=companion[1], other_key=companion[0], name=ent.name
                )
            # A refresh, not a first draft: hold the published headline.
            if old and old.title and old.body:
                prompt += TITLE_LOCK_HINT.format(previous_title=old.title)
            generated = self._call_llm(prompt)
            if not generated:
                result[ent.key] = "failed"
                continue

            title = generated["title"]
            body = strip_meta_framing(generated["body"])
            # One expansion pass. A short page cannot carry an argument, but a
            # second failure is accepted rather than silently dropped: a thin
            # deep dive is still better than none, and the shortfall is visible
            # in the log.
            if word_count(body) < MIN_WORDS:
                expanded = self._call_llm(prompt + EXPAND_HINT.format(words=word_count(body)))
                if expanded and word_count(expanded["body"]) > word_count(body):
                    title = expanded.get("title") or title
                    body = strip_meta_framing(expanded["body"])
                if word_count(body) < MIN_WORDS:
                    result[f"{ent.key}:short"] = str(word_count(body))

            # One structure pass: a 1300-word page with no section headings is a
            # wall of text, and the template has nothing to hang an <h2> on.
            if count_headings(body) < MIN_HEADINGS:
                reheaded = self._call_llm(prompt + REHEAD_HINT.format(
                    paragraphs=len([p for p in re.split(r"\n\s*\n", body) if p.strip()])
                ))
                if reheaded and count_headings(reheaded["body"]) > count_headings(body):
                    title = reheaded.get("title") or title
                    body = strip_meta_framing(reheaded["body"])
                if count_headings(body) < MIN_HEADINGS:
                    result[f"{ent.key}:flat"] = str(count_headings(body))

            body = normalize_dates(body)

            # Report, do not gate: a figure missing from the source text is worth
            # a human look, but arithmetic on two cited numbers also lands here,
            # and dropping a finished dossier over it would lose real analysis.
            #
            # The corpus is every dispatch behind the page, not the 40 newest that
            # the prompt carries: a figure backed by an older dispatch is sourced,
            # and calling it stray because it fell outside the prompt window is a
            # false alarm that teaches people to ignore this line. Publisher text
            # again — our own editorial lines are not sources either.
            stray = untraced_figures(body, figure_corpus(evs_sorted))
            if stray:
                result[f"{ent.key}:figures"] = ", ".join(stray[:4])

            # The headline is held by instruction, not by force: a model that
            # rephrases anyway is recorded rather than overruled, so a real
            # thesis change stays possible and a cosmetic one is visible in the
            # run report instead of silently resetting the page's identity.
            if old and old.title and old.title.strip() != title.strip():
                result[f"{ent.key}:retitled"] = title

            with self.db.session() as s:
                brief = s.get(Brief, ent.key)
                if brief is None:
                    brief = Brief(entity_key=ent.key)
                    s.add(brief)
                brief.title = title
                brief.body = body
                brief.event_count = len(evs)
                brief.generated_at = datetime.now(timezone.utc)
                brief.model = self.settings.llm_model or "auto"
                s.commit()
            accepted.append((ent.key, ids, title))
            result[ent.key] = "generated"

        return result
