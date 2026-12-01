"""Safe snapshot of the Signal Desk SQLite database.

Uses sqlite3's online backup API instead of copying the file, so a snapshot
taken while the database is being written never comes out half-written.
Read-only with respect to the source: nothing is deleted, altered or moved.
"""

import hashlib
import sqlite3
from datetime import datetime
from pathlib import Path

source = Path("data/signals.db")
if not source.exists():
    raise FileNotFoundError(f"找不到数据库：{source.resolve()}")

backup_dir = Path("database_backups")
backup_dir.mkdir(exist_ok=True)
backup = backup_dir / (
    "signals_backup_" + datetime.now().strftime("%Y%m%d_%H%M%S") + ".db"
)

src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
dst = sqlite3.connect(str(backup))
try:
    src.backup(dst)
    result = dst.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        raise RuntimeError(f"数据库检查失败：{result}")
    fk = dst.execute("PRAGMA foreign_key_check").fetchall()
    print("备份成功！")
    print("备份文件：", backup.resolve())
    print("完整性检查：", result)
    print("外键违规：", len(fk))
    print("文件大小：", f"{backup.stat().st_size:,} 字节")
    digest = hashlib.sha256(backup.read_bytes()).hexdigest()
    print("SHA256：", digest)
finally:
    dst.close()
    src.close()

print()
print("源数据库未做任何修改。")
