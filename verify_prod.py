"""Regenerate the site from the exported production database, into a scratch
directory, to confirm the new gates remove the thin entity pages.

Read-only with respect to the production snapshot: it is opened as a copy.
"""

import dataclasses
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src.config import Settings  # noqa: E402
from src.site.generator import SiteGenerator  # noqa: E402
from src.storage.db import Database  # noqa: E402

SRC = ROOT / "database_backups" / "production_signals_20261201_1012.db"
work = ROOT / "database_backups" / "_verify_prod.db"
shutil.copy2(SRC, work)

base = Settings.load()
settings = dataclasses.replace(base, db_path=work, out_dir=ROOT / "out_prod")
db = Database(work)

pages = SiteGenerator(settings, db).generate()
print(f"pages generated: {pages}")

out = settings.out_dir
entity_pages = sorted(
    p.stem for p in (out / "companies").glob("*.html") if p.stem != "index"
) if (out / "companies").is_dir() else []
print(f"entity pages: {len(entity_pages)}")
print("  " + ", ".join(entity_pages))

JUNK = {"board", "mystery", "november", "valued", "malaysian", "information",
        "decoder", "merger", "marketwatch", "chip"}
left = [p for p in entity_pages if p in JUNK]
print(f"junk entity pages remaining: {len(left)} {left}")

c = sqlite3.connect(f"file:{work}?mode=ro", uri=True)
print("events in db:", c.execute("select count(*) from events").fetchone()[0])
c.close()

sitemap = (out / "sitemap.xml").read_text(encoding="utf-8")
print("sitemap urls:", sitemap.count("<loc>"))
for slug in sorted(JUNK):
    if f"/companies/{slug}.html" in sitemap:
        print(f"  STILL IN SITEMAP: /companies/{slug}.html")
