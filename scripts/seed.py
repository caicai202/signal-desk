"""Offline seed data — realistic sample items to demo the whole pipeline."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src.sources.base import Item

SAMPLES = [
    dict(
        source_id="techcrunch", source_name="TechCrunch", category="venture",
        title="Anthropic raises $3.5B at a $61.5B valuation as enterprise demand accelerates",
        url="https://techcrunch.com/2026/11/26/anthropic-raises-3-5b-valuation/",
        summary="Anthropic has closed a funding round that pushes its valuation above $60B, with participation from existing investors. The company said enterprise API usage has grown sharply this year.",
        editor_note="At $61.5B, Anthropic is now valued above most public software companies. The number matters less than what it buys: another two years of compute without a single quarter of profitability pressure. Watch whether enterprise revenue actually doubles from here — that's the bet being underwritten.",
        published=datetime.now(timezone.utc) - timedelta(hours=6),
    ),
    dict(
        source_id="venturebeat_ai", source_name="VentureBeat AI", category="ai",
        title="OpenAI launches new reasoning model aimed at enterprise workflows",
        url="https://venturebeat.com/ai/openai-new-reasoning-model-enterprise/",
        summary="OpenAI unveiled a new model it says is faster and cheaper for multi-step enterprise tasks, available immediately through its API.",
        editor_note='Cheaper reasoning is a distribution play, not a research one. OpenAI is moving downmarket to defend the API default against models that cost a fraction as much. If developers move, the moat moves with them.',
        published=datetime.now(timezone.utc) - timedelta(hours=9),
    ),
    dict(
        source_id="gn_chips", source_name="Reuters", category="tech",
        title="Nvidia and TSMC expand advanced chip capacity amid AI demand",
        url="https://www.reuters.com/technology/nvidia-tsmc-chip-capacity-2026-11-26/",
        summary="The companies are adding packaging capacity for AI accelerators, according to people familiar with the matter, as demand for data center compute continues to outstrip supply.",
        editor_note='The bottleneck has shifted from chips to packaging. Capacity announcements are easy; the constraint is advanced packaging and the power to run it. Anyone claiming a near-term supply fix should be asked where the electricity comes from.',
        published=datetime.now(timezone.utc) - timedelta(hours=14),
    ),
    dict(
        source_id="gn_ai_regulation", source_name="Financial Times", category="policy",
        title="EU AI Act enforcement timeline faces fresh questions from industry",
        url="https://www.ft.com/content/eu-ai-act-enforcement-timeline-2026",
        summary="Companies are urging regulators to clarify compliance deadlines for high-risk AI systems, arguing the current timeline is unrealistic for smaller firms.",
        editor_note='The real story is not the deadline but the ambiguity. When rules are unclear, the cost falls hardest on small teams — which quietly consolidates the market in favor of the incumbents who wrote the compliance briefs.',
        published=datetime.now(timezone.utc) - timedelta(days=1),
    ),
    dict(
        source_id="crunchbase_news", source_name="Crunchbase News", category="venture",
        title="Mistral AI closes Series C to expand enterprise presence in the US",
        url="https://news.crunchbase.com/venture/mistral-ai-series-c-us-expansion/",
        summary="The French AI lab has raised a new round to fund its push into enterprise customers, competing with OpenAI and Anthropic on cost and data residency.",
        editor_note="Mistral is raising on sovereignty, not scale. That's a real niche in Europe, but the US enterprise market it's chasing is won on distribution and partnerships, not model benchmarks. This round buys time, not a beachhead.",
        published=datetime.now(timezone.utc) - timedelta(days=1, hours=4),
    ),
    dict(
        source_id="gn_exec", source_name="Bloomberg", category="business",
        title="Meta hires former Scale AI executive to lead new infrastructure unit",
        url="https://www.bloomberg.com/news/articles/2026-11-25/meta-hires-scale-ai-executive",
        summary="Meta has appointed a senior executive from Scale AI to lead a newly formed infrastructure group focused on model training and data operations.",
        editor_note='Meta keeps buying the people who actually know how to train at scale. The hire says less about a new org chart and more about a talent market where infra expertise is now worth more than model research.',
        published=datetime.now(timezone.utc) - timedelta(days=2),
    ),
    dict(
        source_id="gn_ma", source_name="Wall Street Journal", category="venture",
        title="Microsoft in talks to acquire AI monitoring startup",
        url="https://www.wsj.com/tech/microsoft-acquisition-ai-monitoring-startup-2026",
        summary="Microsoft is exploring an acquisition of a startup that monitors AI model behavior, according to people familiar with the discussions.",
        editor_note="If this closes, Microsoft isn't buying a product — it's buying the right to define how customers measure model risk. Control the monitoring layer and you control the procurement conversation.",
        published=datetime.now(timezone.utc) - timedelta(days=2, hours=6),
    ),
    dict(
        source_id="techcrunch", source_name="TechCrunch", category="business",
        title="Alphabet cloud revenue jumps as AI workloads drive enterprise spending",
        url="https://techcrunch.com/2026/11/24/alphabet-cloud-revenue-ai-workloads/",
        summary="Google Cloud reported stronger-than-expected growth, with the company citing increased demand for AI infrastructure and model hosting.",
        editor_note='The growth number is real; the margin is the question. Cloud AI revenue looks great until you price the GPUs depreciating underneath it. The next two quarters will show whether this is a business or a very expensive land grab.',
        published=datetime.now(timezone.utc) - timedelta(days=3),
    ),
]


def seed_items() -> list[Item]:
    return [Item(**sample) for sample in SAMPLES]
