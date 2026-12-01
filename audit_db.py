"""Read-only audit of a Signal Desk SQLite snapshot. Never writes."""

import re
import sqlite3
import sys
from collections import Counter

db = sys.argv[1] if len(sys.argv) > 1 else "database_backups/signals_backup_20261201_101528.db"
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
q = lambda s, *a: c.execute(s, a).fetchall()
one = lambda s, *a: c.execute(s, a).fetchone()[0]

print("=" * 62)
print("1. 规模")
print("=" * 62)
for t in ("events", "entities", "event_entities", "briefs"):
    print(f"  {t:16s} {one(f'select count(*) from {t}'):>6}")
n_img = one("select count(*) from events where image_path is not null and image_path <> ''")
print(f"  {'有配图事件':14s} {n_img:>6}")
print(f"  {'有实体关联':14s} {one('select count(distinct event_id) from event_entities'):>6}")
print(f"  {'已 LLM 重写':14s} {one('select count(*) from events where rewritten=1'):>6}")

print()
print("=" * 62)
print("2. 时间分布 / 来源分布")
print("=" * 62)
print("  最早:", one("select min(published) from events"))
print("  最新:", one("select max(published) from events"))
for d, n in q("select substr(published,1,10) d, count(*) from events group by d order by d desc limit 8"):
    print(f"    {d}  {n:>3}")
print("  --- 来源 ---")
for s, n in q("select source_name, count(*) n from events group by source_name order by n desc"):
    print(f"    {s or '(空)':28s} {n:>3}")

print()
print("=" * 62)
print("3. 疑似错误实体（媒体名 / 普通词 / 地名）")
print("=" * 62)
SUSPECT = re.compile(
    r"^(malaysian|information|decoder|the information|bloomberg|reuters|forbes|"
    r"cnbc|techcrunch|fortune|guardian|wired|axios|verge|yahoo|marketwatch|"
    r"follow|not|whether|globe|mail|merger|china|today|top|stocks|about|deals|"
    r"close|off|down|recap|tracker|videos|house|jury|partners|investor|"
    r"funding|chips|ai|tech|news|report|says|company|business)$",
    re.I,
)
rows = q("""select e.name, e.kind, count(ee.event_id) n
            from entities e left join event_entities ee on ee.entity_id=e.id
            group by e.id order by n desc""")
bad, good = [], []
for name, kind, n in rows:
    (bad if SUSPECT.match((name or "").strip()) else good).append((name, kind, n))
print(f"  实体总数 {len(rows)}｜可疑 {len(bad)}｜正常 {len(good)}")
for name, kind, n in bad:
    print(f"    [可疑] {name!r:26s} kind={kind or '-':10s} 关联 {n} 条")
print("  --- 关联最多且合规的前 12 ---")
for name, kind, n in good[:12]:
    print(f"    {name:28s} {kind or '-':10s} {n:>3}")

print()
print("=" * 62)
print("4. 重复新闻")
print("=" * 62)
dup_url = q("select url, count(*) n from events group by url having n>1")
print(f"  同 URL 重复: {len(dup_url)} 组")
for u, n in dup_url[:5]:
    print(f"    x{n}  {u[:80]}")
norm = lambda t: re.sub(r"[^a-z0-9 ]", "", (t or "").lower()).split()
seen = {}
for i, t in q("select id, title from events"):
    k = " ".join(norm(t)[:9])
    seen.setdefault(k, []).append((i, t))
dups = {k: v for k, v in seen.items() if len(v) > 1}
print(f"  标题高度相似: {len(dups)} 组")
for k, v in list(dups.items())[:5]:
    print(f"    --- {k[:60]}")
    for i, t in v:
        print(f"        {i[:8]} {t[:70]}")

print()
print("=" * 62)
print("5. 事件↔实体关联是否合理")
print("=" * 62)
mism = []
for eid, title, ent in q("""select ev.id, ev.title, en.name from event_entities ee
                              join events ev on ev.id=ee.event_id
                              join entities en on en.id=ee.entity_id"""):
    if (ent or "").lower() not in (title or "").lower():
        mism.append((title, ent))
print(f"  关联总数 {one('select count(*) from event_entities')}｜实体名不在标题中出现: {len(mism)}")
for title, ent in mism[:8]:
    print(f"    [{ent}]  ←  {title[:62]}")
orphan = one("select count(*) from events where id not in (select event_id from event_entities)")
print(f"  无任何实体的事件: {orphan}")

print()
print("=" * 62)
print("6. 表结构 / 清理安全性")
print("=" * 62)
for t in ("events", "entities", "event_entities", "briefs"):
    cols = [r[1] for r in q(f"PRAGMA table_info({t})")]
    print(f"  {t}: {', '.join(cols)}")
for (name, sql) in q("select name, sql from sqlite_master where type in ('index','trigger') and sql is not null"):
    print(f"  索引/触发器: {name}")
print("  foreign_keys pragma:", one("PRAGMA foreign_keys"))
print("  page_count / freelist:", q("PRAGMA page_count")[0][0], "/", q("PRAGMA freelist_count")[0][0])
print("  integrity_check:", one("PRAGMA integrity_check"))
c.close()
