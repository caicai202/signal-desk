#!/usr/bin/env python3
"""Verify the event archive is safe to cache, repairing a hot journal first.

Why this exists
---------------
``daily.yml`` caches ``data/signals.db`` (together with ``data/images``) as the
site's entire archive. The save step runs with ``always()`` so that a failed
*deploy* cannot throw away a run that already finished its work — but that also
means a run killed mid-write can now reach the save step, which the previous
"save only on success" behaviour made impossible.

This archive is in rollback-journal mode (``PRAGMA journal_mode`` returns
``delete``). While a write transaction is in flight, the original pages live in
``signals.db-journal`` — a path that is *not* cached. Caching the ``.db`` alone
would hand the next run a file whose pages no longer match its own history, and
the journal that could have undone the half-written transaction would be gone,
so nothing would detect the damage later. Copying the database while a journal
is hot is exactly the case this script exists to rule out.

Opening the database is itself the repair: SQLite notices the hot journal, rolls
the partial transaction back, and removes the journal, leaving a file that is
consistent with its last commit. So the sequence here is open → (checkpoint WAL
if a future change ever enables it) → assert soundness. A non-zero exit makes
the workflow skip the save, so a damaged archive never replaces the last
known-good snapshot.

Exit codes
----------
0  verified, or no archive yet (nothing to cache)
1  present but unusable: do not cache it
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

DEFAULT_DB = "data/signals.db"
REQUIRED_TABLES = ("events", "entities", "event_entities")


def sidecars(db: Path) -> list[Path]:
    """SQLite files that must not outlive the connection for the .db to stand alone."""
    return [p for p in (db.with_name(db.name + s) for s in ("-journal", "-wal", "-shm")) if p.exists()]


def verify(db: Path) -> tuple[bool, list[str]]:
    """Return (ok, notes). ok=False means: do not cache this file."""
    notes: list[str] = []
    if not db.exists():
        return True, [f"{db} 不存在：没有归档可校验，本次不保存缓存"]

    before = sidecars(db)
    if before:
        # Informational: a journal here means the previous process did not
        # finish cleanly. Reading it back is the recovery.
        notes.append(
            "打开前存在旁路文件：" + "、".join(p.name for p in before)
            + "（其中的未提交事务将随回滚丢弃）"
        )

    try:
        con = sqlite3.connect(db)
    except sqlite3.Error as exc:  # pragma: no cover - connect rarely raises
        return False, notes + [f"无法打开数据库：{type(exc).__name__}: {exc}"]

    try:
        mode = str(con.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        if mode == "wal":
            busy, log_pages, done = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            notes.append(
                f"journal_mode=wal，wal_checkpoint(TRUNCATE): busy={busy} log={log_pages} done={done}"
            )
            if busy:
                return False, notes + ["checkpoint 未完成：数据库仍被占用，拒绝缓存"]
        else:
            notes.append(f"journal_mode={mode}")

        integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
        if str(integrity).lower() != "ok":
            return False, notes + [f"integrity_check 未通过：{integrity}"]

        dangling = con.execute("PRAGMA foreign_key_check").fetchall()
        if dangling:
            preview = "; ".join(str(row) for row in dangling[:3])
            return False, notes + [f"foreign_key_check 发现 {len(dangling)} 处悬空引用：{preview}"]

        tables = {row[0] for row in con.execute("select name from sqlite_master where type='table'")}
        missing = [name for name in REQUIRED_TABLES if name not in tables]
        if missing:
            return False, notes + ["缺少数据表：" + "、".join(missing)]

        counts = con.execute(
            "select (select count(*) from events), (select count(*) from entities),"
            " (select count(*) from event_entities)"
        ).fetchone()
        notes.append(f"计数 事件/实体/关联 = {counts[0]}/{counts[1]}/{counts[2]}")
    except sqlite3.Error as exc:
        return False, notes + [f"校验过程中数据库报错：{type(exc).__name__}: {exc}"]
    finally:
        con.close()

    left = sidecars(db)
    if left:
        # Should be empty: recovery deletes the journal, and the last close
        # removes WAL sidecars. Anything left means the file is not standalone.
        return False, notes + ["关闭后仍有旁路文件：" + "、".join(p.name for p in left)]

    notes.append("integrity_check=ok，foreign_key_check 无悬空，无残留旁路文件")
    return True, notes


def main(argv: list[str] | None = None) -> int:
    args = (argv if argv is not None else sys.argv)[1:]
    path = Path(args[0]) if args else Path(DEFAULT_DB)
    ok, notes = verify(path)
    for line in notes:
        print(f"  {line}", flush=True)
    if ok:
        print(f"归档可安全缓存：{path}", flush=True)
        return 0
    print(f"::error::归档校验失败，拒绝写入缓存：{path}", flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
