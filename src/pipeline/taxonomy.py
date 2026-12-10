"""Content-level topic taxonomy.

`events.category` is inherited from the *source* config, so it answers "which
feed did this arrive on", not "what is this story about". Every semiconductor
story that arrives through `gn_chips` is stored as `tech`; the whole archive
holds four rows labelled `chips`. Coverage reporting built on that field is
actively misleading.

This module classifies an item by its title and summary instead. It is
deliberately deterministic (regex, no model call): the point is to have one
reproducible definition of "infrastructure coverage" that can be recomputed over
the existing archive and compared with future runs. A story that matches
nothing is `unknown` rather than forced into the nearest bucket — an honest
unknown is a measurement, a guessed label is not.
"""
from __future__ import annotations

import re

# Order matters: the first match becomes the primary label. The order runs from
# the most specific supply-chain fact to the most generic qualifying context, so
# "US curbs Nvidia chip exports" is counted as chips (a supply fact) while
# still reporting regulation in `matches`.
RULES: tuple[tuple[str, str, str], ...] = (
    (
        "chips",
        "Semiconductors / GPUs / networking",
        r"\b(chips?|semiconductors?|gpus?|hbm|wafers?|foundr(?:y|ies)|tsmc|asml|"
        r"nvidia|amd|broadcom|micron|sk hynix|samsung electronics|"
        r"lithography|advanced packaging|cowos|networking silicon|optical interconnect)\b",
    ),
    (
        "data_center",
        "Data centers / power / cooling",
        r"\b(data cent(?:er|re)s?|datacenters?|hyperscal\w*|cooling|immersion|"
        r"megawatts?|gigawatts?|power purchase|electricity|grid connection|"
        r"colocation|rack density|pue)\b",
    ),
    (
        "ai_infra",
        "AI infrastructure / inference / cloud",
        r"\b(inference|gpu cloud|neoclouds?|model serving|compute cluster|"
        r"supercomputers?|training cluster|accelerated computing|"
        r"coreweave|lambda labs|together ai|baseten|fireworks ai|cerebras|"
        r"groq|sambanova|vultr|fluidstack)\b",
    ),
    (
        "models",
        "Foundation models / model releases",
        r"\b(foundation models?|frontier models?|llms?|gpt[-\s]?\d|gemini|claude|"
        r"llama|qwen|deepseek|grok|mistral|nano banana|sora|veo|"
        r"open[- ]weights?|benchmarks?|context window|multimodal)\b",
    ),
    (
        "enterprise_ai",
        "Enterprise AI / SaaS / deployment",
        r"\b(enterprise (?:ai|software|deployment)|copilots?|saas|"
        r"ai agents?|agentic|deployments?|rollouts?|customers? win|"
        r"contracts? worth|seats|salesforce|servicenow|snowflake|databricks|"
        r"sap|workday|palantir|zscaler)\b",
    ),
    (
        "funding",
        "Funding / venture capital",
        r"\b(raises?|raised|funding round|series [a-f]\b|seed round|"
        r"valuation|valued at|venture capital|vc firm|investors?|"
        r"pre-seed|growth round|unicorn)\b",
    ),
    (
        "ma",
        "M&A / strategic partnerships",
        r"\b(acqui(?:re|res|red|sition)|merger|merges?|takeover|buyout|"
        r"stake|joint venture|partnership|partners with|strategic investment)\b",
    ),
    (
        "earnings",
        "Big Tech earnings / capex",
        r"\b(earnings|quarterly results|fiscal (?:q\d|year)|revenue|"
        r"profit|guidance|capex|capital expenditure|operating margin|"
        r"free cash flow)\b",
    ),
    (
        "regulation",
        "AI regulation / policy / antitrust",
        r"\b(regulat\w+|antitrust|export controls?|export curbs?|exports?|curbs?|"
        r"tariffs?|lawsuit|sues?|charged|indictment|probe|investigation|"
        r"ftc|doj|justice department|european commission|eu ai act|"
        r"congress|senate|house bill|sanctions?|smuggl\w+|diversion)\b",
    ),
    (
        "robotics",
        "Robotics / autonomous systems",
        r"\b(robots?|robotics|humanoids?|autonomous (?:vehicles?|driving)|"
        r"self-driving|waymo|robotaxi|drones?|warehouse automation)\b",
    ),
    (
        "talent",
        "Talent / executive moves",
        r"\b(appoints?|appointed|hires?|hired|steps? down|resigns?|"
        r"departs?|joins as|ceo|cto|cfo|coo|board seat|succession)\b",
    ),
    (
        "international",
        "International AI business",
        r"\b(china|chinese|beijing|eu\b|europe|european|uk\b|britain|"
        r"japan|japanese|korea|korean|india|indian|taiwan|saudi|uae|"
        r"germany|france|israel|singapore|asia)\b",
    ),
)

COMPILED = tuple((slug, label, re.compile(pattern, re.I)) for slug, label, pattern in RULES)

UNKNOWN = "unknown"

LABELS = {slug: label for slug, label, _ in RULES}
LABELS[UNKNOWN] = "Unclassified"


def classify(title: str, summary: str = "") -> tuple[str, list[str]]:
    """Return (primary slug, every matching slug).

    `primary` is the first rule hit; `matches` keeps the full set so a story can
    count as both chips and regulation without being silently assigned to one.
    No match returns `("unknown", [])`.
    """
    text = f"{title or ''} {summary or ''}"
    matches = [slug for slug, _, pattern in COMPILED if pattern.search(text)]
    return (matches[0] if matches else UNKNOWN), matches


def classify_item(item) -> tuple[str, list[str]]:
    return classify(getattr(item, "title", ""), getattr(item, "summary", ""))
