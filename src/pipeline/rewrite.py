"""AI value-add layer: rewrite each item with context + an opinionated 'so what'.

Three engines, in priority order:
  1. cloud  — WorkBuddy keyless LLM (streaming SSE, no API key needed)
  2. openai — any OpenAI-compatible endpoint with a key
  3. offline — deterministic composer, so the pipeline still runs with no network

A hand-written editor_note always wins over any generated output.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

import httpx

from ..config import Settings
from ..sources.base import Item


@dataclass
class Rewrite:
    body: str
    so_what: str
    engine: str


PROMPT = """You are the business editor of a daily brief for AI-industry professionals in the US and UK.
Your voice is like a sharp independent analyst: concrete, opinionated, willing to say what a number actually means.

Given a raw news item, write:
1. `body`: a 120-170 word original brief. Open with the single most important fact. Add concrete context — numbers, prior events, competitive framing, what to watch next. Do NOT just restate the headline. Never invent facts: use only the source material plus widely-known context. Plain English, no marketing language, no throat-clearing.
2. `so_what`: ONE sentence, max 30 words, that makes a judgment rather than a generalization. Name the specific stake: what changes for whom, what to watch, what is being bet. Never use filler like "remains a key signal", "highlights the importance of", "is an important development".

Good so_what example:
"At $61.5B, Anthropic is priced above most public software companies — the bet is that enterprise spend has only started, and the next quarter has to prove it."
Bad so_what example:
"The financing environment for AI companies remains a key signal of investor appetite and runway."

Return ONLY valid JSON with keys "body" and "so_what".

RAW ITEM:
Title: {title}
Source: {source}
Category: {category}
Summary: {summary}
Content excerpt: {content}
"""

SYSTEM = "You are a precise business editor. Return only the requested JSON, no commentary."


def _clean_json(raw: str) -> dict:
    raw = re.sub(r"^```(?:json)?|```$", "", raw.strip())
    return json.loads(raw)


def _cloud_rewrite(item: Item, settings: Settings) -> Rewrite | None:
    """Call WorkBuddy's keyless LLM over streaming SSE."""
    if not settings.cloud_endpoint or not settings.cloud_access_key:
        return None
    url = settings.cloud_endpoint.rstrip("/") + "/.cloud/llm/chat/completions"
    payload = {
        "model": settings.llm_model or "auto",
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": PROMPT.format(
                title=item.title,
                source=item.source_name,
                category=item.category,
                summary=item.summary[:800],
                content=item.content[:1500],
            )},
        ],
        "stream": True,
        "temperature": 0.5,
        "response_format": {"type": "json_object"},
    }
    headers = {
        "Content-Type": "application/json",
        "x-wb-webapp-access-key": settings.cloud_access_key,
    }
    try:
        with httpx.stream("POST", url, json=payload, headers=headers, timeout=90) as resp:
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
        data = _clean_json("".join(chunks))
        body = str(data.get("body", "")).strip()
        note = str(data.get("so_what", "")).strip()
        if not body or not note:
            return None
        return Rewrite(body=body, so_what=note, engine="cloud")
    except Exception:  # noqa: BLE001 - one bad item must not kill the run
        return None


def _openai_rewrite(item: Item, settings: Settings) -> Rewrite | None:
    if settings.llm_provider not in ("openai", "deepseek") or not settings.llm_api_key:
        return None
    try:
        from openai import OpenAI

        client = OpenAI(api_key=settings.llm_api_key, base_url=settings.llm_base_url or None)
        resp = client.chat.completions.create(
            model=settings.llm_model,
            messages=[
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": PROMPT.format(
                    title=item.title,
                    source=item.source_name,
                    category=item.category,
                    summary=item.summary[:800],
                    content=item.content[:1500],
                )},
            ],
            temperature=0.5,
        )
        data = _clean_json(resp.choices[0].message.content or "")
        body = str(data.get("body", "")).strip()
        note = str(data.get("so_what", "")).strip()
        if not body or not note:
            return None
        return Rewrite(body=body, so_what=note, engine=settings.llm_provider)
    except Exception:  # noqa: BLE001
        return None


CATEGORY_FRAME = {
    "venture": "The financing environment for AI companies remains a key signal of investor appetite and runway.",
    "ai": "Product and model shifts tend to cascade quickly through the competitive landscape.",
    "policy": "Regulatory moves change the compliance cost and speed of market entry.",
    "business": "Large-company decisions here ripple through partners, suppliers and customers.",
    "tech": "Infrastructure and tooling changes set the ceiling for what products can ship next.",
}

# Any of these frames is *true* and worth nothing: it would fit a thousand
# other stories unchanged. They are the exact sentences an ad reviewer quotes
# when rejecting a site for low-value content, so an event carrying only this
# line is held back from publication (see `publishing.require_judgment`) and
# marked noindex if it somehow reaches the archive.
BOILERPLATE_NOTES = frozenset(CATEGORY_FRAME.values())


def is_boilerplate_note(note: str | None) -> bool:
    """True when a note says nothing story-specific.

    Empty, whitespace-only, or one of the category frames above. Deliberately
    exact-match: a real judgment that happens to be short must never be
    mistaken for filler.
    """
    text = (note or "").strip()
    return not text or text in BOILERPLATE_NOTES



def _offline_rewrite(item: Item, entities: list[str]) -> Rewrite:
    """Deterministic, readable value-add without an LLM."""
    title = item.title.strip().rstrip(".")
    source = item.source_name
    context_bits = []
    if entities:
        context_bits.append("Key parties: " + ", ".join(entities[:4]) + ".")
    if item.summary:
        first_sentence = re.split(r"(?<=[.!?])\s+", item.summary)[0]
        if first_sentence and first_sentence.lower() not in title.lower():
            context_bits.append(first_sentence.strip())
    context = " ".join(context_bits)
    frame = CATEGORY_FRAME.get(item.category, CATEGORY_FRAME["tech"])

    body = (
        f"{title}. Reported by {source}"
        + (f" ({item.category})." if item.category else ".")
        + (f" {context}" if context else "")
        + f" {frame} Signal Desk tracks this story on its company and topic pages, "
        "where related events are collected in chronological order."
    )
    return Rewrite(body=body.strip(), so_what=frame, engine="offline")


def rewrite_item(item: Item, settings: Settings, entities: list[str]) -> Rewrite:
    if settings.llm_provider == "cloud":
        cloud = _cloud_rewrite(item, settings)
        if cloud:
            return cloud
    openai = _openai_rewrite(item, settings)
    return openai or _offline_rewrite(item, entities)
