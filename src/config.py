"""Configuration loading: .env + YAML files."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


PLACEHOLDER_PUB = "ca-pub-0000000000000000"


def _is_placeholder_pub(value: str) -> bool:
    """True for the "no account wired yet" ID, whatever the prefix."""
    bare = value[len("ca-"):] if value.startswith("ca-") else value
    return bare == PLACEHOLDER_PUB[len("ca-"):] or "0000000000000000" in bare


@dataclass
class Settings:
    root: Path = ROOT
    site: dict = field(default_factory=dict)
    navigation: list = field(default_factory=list)
    sources: list = field(default_factory=list)
    entities: dict = field(default_factory=dict)
    entity_rules: dict = field(default_factory=dict)
    adsense: dict = field(default_factory=dict)
    monetization: dict = field(default_factory=dict)
    publishing: dict = field(default_factory=dict)
    dossiers: dict = field(default_factory=dict)
    llm_provider: str = "none"
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = "gpt-4o-mini"
    cloud_endpoint: str = ""
    cloud_access_key: str = ""
    site_url: str = ""
    fetch_timeout: float = 20.0
    fetch_delay: float = 1.0
    db_path: Path = ROOT / "data" / "signals.db"
    out_dir: Path = ROOT / "out"

    @classmethod
    def load(cls, env_file: Path | None = None) -> "Settings":
        load_dotenv(env_file or ROOT / ".env")
        site_cfg = _yaml("site.yaml")
        src_cfg = _yaml("sources.yaml")
        site = site_cfg.get("site", {})
        adsense = dict(site_cfg.get("adsense", {}))
        # The publisher ID is account-bound and belongs to the operator, not to
        # the repository. CI passes it as ADSENSE_PUB_ID; a local .env may do
        # the same. YAML keeps the placeholder so a clone without the secret
        # cannot emit an ads.txt that claims inventory it does not own.
        #
        # A placeholder in the environment is not an instruction: it is the
        # default a CI secret inherits when nobody set one. Letting it win would
        # quietly strip ads.txt from a repo that does carry the real ID, so the
        # YAML value stays in charge until a real one appears.
        env_pub = os.getenv("ADSENSE_PUB_ID", "").strip()
        if env_pub and not _is_placeholder_pub(env_pub):
            adsense["publisher_id"] = env_pub
        return cls(
            site=site,
            navigation=site_cfg.get("navigation", []),
            sources=src_cfg.get("sources", []),
            entities=site_cfg.get("entities", {}),
            entity_rules=site_cfg.get("entity_rules", {}),
            adsense=adsense,
            monetization=site_cfg.get("monetization", {}),
            publishing=site_cfg.get("publishing", {}),
            dossiers=site_cfg.get("dossiers", {}),
            llm_provider=os.getenv("LLM_PROVIDER", "none").lower(),
            llm_api_key=os.getenv("LLM_API_KEY", ""),
            llm_base_url=os.getenv("LLM_BASE_URL", ""),
            llm_model=os.getenv("LLM_MODEL", "gpt-4o-mini"),
            cloud_endpoint=os.getenv("CLOUD_ENDPOINT", ""),
            cloud_access_key=os.getenv("CLOUD_ACCESS_KEY", ""),
            site_url=os.getenv("SITE_URL", site.get("url", "")),
            fetch_timeout=float(os.getenv("FETCH_TIMEOUT", "20")),
            fetch_delay=float(os.getenv("FETCH_DELAY", "1.0")),
        )


def _yaml(name: str) -> dict:
    path = ROOT / "config" / name
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


settings = Settings.load()
