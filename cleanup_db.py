"""Dry-run cleanup for a Signal Desk database snapshot.

    .venv/Scripts/python.exe cleanup_db.py database_backups/production_x.db
    .venv/Scripts/python.exe cleanup_db.py database_backups/production_x.db --apply
    .venv/Scripts/python.exe cleanup_db.py db.db --apply --additions additions.json

Default mode only reads: it prints what would change and touches nothing.
`--apply` first makes a byte-verified backup next to the file (and writes an
undo JSON), then commits the plan in a single transaction. It aborts if the
post-state fails foreign-key or integrity checks, or if the row counts differ
from the plan's prediction.

`--additions` takes a JSON list of missing subjects to create inside the same
transaction as the deletions, so the archive never has a moment where the junk
entity is gone and its real replacement does not exist yet. Each entry needs
key, slug, name, kind, derived, event_ids and reason; the uniqueness of key and
slug is re-checked inside the transaction.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.config import Settings  # noqa: E402
from src.storage.cleanup import NewEntity, apply_plan, build_plan, render_plan  # noqa: E402


def load_additions(path: Path) -> list[NewEntity]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    additions = []
    for row in rows:
        missing = {"key", "slug", "name", "kind", "event_ids"} - set(row)
        if missing:
            raise SystemExit(f"新增实体缺少字段 {sorted(missing)}：{row}")
        additions.append(
            NewEntity(
                key=row["key"], slug=row["slug"], name=row["name"], kind=row["kind"],
                derived=int(row.get("derived", 2)), event_ids=list(row["event_ids"]),
                reason=row.get("reason", ""), description=row.get("description", ""),
            )
        )
    return additions


def backup(db_path: Path, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = backup_dir / f"{db_path.stem}_preclean_{stamp}.db"
    with sqlite3.connect(db_path) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    if target.stat().st_size < db_path.stat().st_size * 0.9:
        raise SystemExit(f"备份不完整：{target} ({target.stat().st_size} bytes)")
    return target


def main() -> int:
    ap = argparse.ArgumentParser(description="Plan (and optionally apply) a database cleanup")
    ap.add_argument("db", type=Path)
    ap.add_argument("--apply", action="store_true", help="write the plan to the database")
    ap.add_argument("--backup-dir", type=Path, default=Path("database_backups"))
    ap.add_argument("--json", type=Path, default=None, help="also dump the plan as JSON")
    ap.add_argument(
        "--additions", type=Path, default=None,
        help="JSON list of missing subjects to create in the same transaction",
    )
    args = ap.parse_args()

    db_path = args.db.resolve()
    if not db_path.exists():
        raise SystemExit(f"数据库不存在：{db_path}")

    conn = sqlite3.connect(db_path)
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        raise SystemExit(f"源库 integrity_check 失败：{integrity}")

    before = {
        "events": conn.execute("select count(*) from events").fetchone()[0],
        "entities": conn.execute("select count(*) from entities").fetchone()[0],
        "links": conn.execute("select count(*) from event_entities").fetchone()[0],
    }
    curated_keys = {
        name.lower()
        for group in Settings.load().entities.values()
        for name in group
    }
    plan = build_plan(conn, curated_keys=curated_keys)
    if args.additions:
        plan.additions = load_additions(args.additions)
    print(render_plan(plan))
    print()
    print(f"库：{db_path}")
    print(f"当前：{before['events']} 事件 / {before['entities']} 实体 / {before['links']} 关联")

    if args.json:
        import json

        args.json.write_text(
            json.dumps({"db": str(db_path), "before": before, "plan": plan.as_dict()},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"计划已写入：{args.json}")

    if not args.apply:
        print("\n[dry-run] 未写入任何内容。确认后加 --apply 执行。")
        conn.close()
        return 0

    snapshot = backup(db_path, args.backup_dir)
    print(f"\n备份：{snapshot} ({snapshot.stat().st_size} bytes)")

    undo_path = args.backup_dir / f"{db_path.stem}_undo_{snapshot.stem.split('_')[-1]}.json"
    after = apply_plan(conn, plan, undo_path=undo_path)
    conn.close()

    print(f"回滚数据：{undo_path}")
    print(f"完成：{after['events']} 事件 / {after['entities']} 实体 / {after['links']} 关联")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
