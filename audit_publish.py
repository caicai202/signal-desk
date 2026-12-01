"""Replicate the site generator's publish gate against a snapshot, read-only."""

import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from src.pipeline.filter import NOISE_SIGNALS, OFF_TOPIC, clean_title  # noqa: E402
from src.pipeline.source_quality import _matches, _domain, ALLOWLIST, BLOCKLIST, TRUSTED_NAMES  # noqa: E402
from src.sources.base import Item  # noqa: E402
from src.pipeline.source_quality import is_credible  # noqa: E402

db = sys.argv[1]
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
rows = c.execute(
    "select id, title, url, summary, source_name, image_path, published from events order by published desc"
).fetchall()

print("=" * 66)
print("A. 按当前生成器门禁，实际会被发布的事件")
print("=" * 66)
published, dropped = [], []
for eid, title, url, summary, src, img, pub in rows:
    t = title or ""
    if NOISE_SIGNALS.search(f"{t} {summary or ''}"):
        dropped.append((eid, t, src, "噪声信号"))
        continue
    if OFF_TOPIC.search(t):
        dropped.append((eid, t, src, "跑题"))
        continue
    probe = Item(source_id="archive", source_name=src or "", title=t, url=url or "", summary=summary or "")
    if not is_credible(probe):
        dropped.append((eid, t, src, "发布商不可信"))
        continue
    published.append((eid, t, src, img, url))

print(f"  总计 {len(rows)} 条 → 发布 {len(published)} / 丢弃 {len(dropped)}")
print(f"  已发布中带图的: {sum(1 for x in published if x[3])}")

print()
print("=" * 66)
print("B. 真正该被拦下、但门禁漏掉的事件（source_id=archive 绕过白名单）")
print("=" * 66)
leak = []
for eid, title, src, img, url in published:
    d = _domain(Item(source_id="gn_x", source_name=src or "", title=title or "", url=url or ""))
    if _matches(d, BLOCKLIST) or (d and not _matches(d, ALLOWLIST) and d not in ("",) and src not in TRUSTED_NAMES):
        # skip domains of hand-picked direct feeds
        if d in ("techcrunch.com", "cnbc.com", "news.crunchbase.com", "technologyreview.com"):
            continue
        leak.append((src, d, title))
print(f"  漏网 {len(leak)} 条：")
for src, d, t in leak:
    print(f"    [{src:26s}] {d:32s} {t[:44]}")

print()
print("=" * 66)
print("C. 已发布内容的来源分布")
print("=" * 66)
for s, n in Counter(x[2] for x in published).most_common():
    print(f"  {s or '(空)':28s} {n:>3}")

print()
print("=" * 66)
print("D. 重复（按清洗后标题判定）")
print("=" * 66)
seen = {}
for eid, title, url, summary, src, img, pub in rows:
    key = " ".join(clean_title(title or "", src or "").lower().split()[:9])
    seen.setdefault(key, []).append((eid, clean_title(title or "", src or ""), src, url))
dups = {k: v for k, v in seen.items() if len(v) > 1}
print(f"  清洗后仍重复: {len(dups)} 组")
for k, v in dups.items():
    print(f"    --- {k[:58]}")
    for eid, t, s, u in v:
        print(f"        {eid[:8]} [{s}] {u[:70]}")
c.close()
