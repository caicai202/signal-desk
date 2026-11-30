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
    r"deal of the day|black friday)\b",
    re.I,
)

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


def _score(item: Item) -> int:
    text = f"{item.title} {item.summary}"
    if NOISE_SIGNALS.search(text):
        return -1
    # Consumer gadgets, stock tips and lifestyle clickbait are not AI-business
    # events, even when they originate from an otherwise credible outlet.
    if OFF_TOPIC.search(item.title):
        return -1
    # Newsletter/digest wrappers and competition promos are not discrete events.
    if re.match(r"^(the download|weekly|daily brief|roundup|podcast|listen|"
                r"our \d{4} .*competition|innovators under \d+)", item.title, re.I):
        return -1
    # Google News / GDELT pull in non-English headlines; the site targets
    # US/UK readers, so drop anything that is not predominantly Latin script.
    if _latin_ratio(item.title) < 0.85:
        return -1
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
        return -1
    return score


def filter_items(items: list[Item], enabled: bool = True) -> tuple[list[Item], int]:
    """Return (kept items, number dropped)."""
    if not enabled:
        return items, 0

    from .source_quality import is_credible

    kept = [
        item for item in items
        if _score(item) >= 0 and is_credible(item)
    ]
    return kept, len(items) - len(kept)
