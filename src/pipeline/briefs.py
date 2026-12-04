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
from ..storage import Brief, Database, Entity, Event, EventEntity

SYSTEM = (
    "You are a senior business analyst writing for AI-industry professionals. "
    "Write original synthesis from the supplied facts. Never invent numbers or "
    "events. Return only the requested JSON."
)

PROMPT = """You are writing a deep-dive profile for a daily AI-business intelligence site.

Entity: {name} ({kind})
This archive has {count} discrete events about this entity. Below are their
headlines and our editors' one-line judgments.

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
- Synthesize; do not walk the events in order. One event per paragraph is a
  summary, not analysis.
- Write like an analyst with a position, not a press release. No marketing
  language, no filler, no "remains a key signal" / "highlights the importance".
- No bullet lists — flowing paragraphs under headings.
- The title must be the judgment itself, under 90 characters, not a label
  like "Nvidia: an overview". Example: "Nvidia's risk has moved from demand
  to Washington — and to one person."

EVENTS:
{events}

Return ONLY valid JSON: {{"title": "...", "body": "..."}}
Use \\n for paragraph breaks and \\n\\n before each heading.
"""

MIN_EVENTS = 3          # only brief entities with enough substance
REGEN_THRESHOLD = 3     # regenerate after this many new events
MAX_ENTITIES = 12       # cap per run to control cost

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
        for ent, evs in candidates:
            old = existing.get(ent.key)
            # Skip if fresh enough and not enough new events since last brief.
            if not force and old and old.event_count:
                if len(evs) - old.event_count < REGEN_THRESHOLD:
                    result[ent.key] = "current"
                    continue

            evs_sorted = sorted(evs, key=lambda e: e.published or datetime.min, reverse=True)
            lines = []
            for ev in evs_sorted[:40]:
                judgment = ev.editor_note or ev.so_what or ""
                lines.append(
                    f"- {ev.published.strftime('%Y-%m-%d') if ev.published else 'n/a'}: "
                    f"{ev.title}" + (f" — {judgment}" if judgment else "")
                )
            prompt = PROMPT.format(
                name=ent.name, kind=ent.kind, count=len(evs), events="\n".join(lines)
            )
            generated = self._call_llm(prompt)
            if not generated:
                result[ent.key] = "failed"
                continue

            with self.db.session() as s:
                brief = s.get(Brief, ent.key)
                if brief is None:
                    brief = Brief(entity_key=ent.key)
                    s.add(brief)
                brief.title = generated["title"]
                brief.body = generated["body"]
                brief.event_count = len(evs)
                brief.generated_at = datetime.now(timezone.utc)
                brief.model = self.settings.llm_model or "auto"
                s.commit()
            result[ent.key] = "generated"

        return result
