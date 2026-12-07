#!/usr/bin/env python3
"""从 R2 取回的归档，是否真的是那次备份写出去的东西。

为什么需要这一步
----------------
上传成功只证明了写入链路通。备份能不能用，要等它被取回来才知道——而在这次演练之前，
桶里的对象一次都没有被读过。``manifest.txt`` 里记着上传当时的 ``db_sha256`` 与
``db_bytes``，比对它们是最直接的自证：取回来的字节，和写进去的字节是否同一份。

但哈希一致不能单独作为结论。manifest 和 .db 是同一个 run 写出来的，一个坏掉的 run
也会写出一对自洽的坏文件——哈希完全吻合，数据库却打不开。所以第二步把文件交给
``verify_archive.verify()``：完整性检查、外键检查、必需数据表、行数，也就是真实恢复
时要过的那几关。两次检查都过，才算可以把"备份可用"说出口。

用法：verify_restore.py <signals.db> <manifest.txt>
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from verify_archive import verify


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_manifest(path: Path) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def main(argv: list[str] | None = None) -> int:
    args = (argv if argv is not None else sys.argv)[1:]
    if len(args) != 2:
        print("用法：verify_restore.py <signals.db> <manifest.txt>", flush=True)
        return 2

    db, manifest_path = Path(args[0]), Path(args[1])
    for path in (db, manifest_path):
        if not path.is_file():
            print(f"::error::缺少文件：{path}", flush=True)
            return 1

    manifest = read_manifest(manifest_path)
    print(
        "  manifest："
        f"day={manifest.get('day', '?')} "
        f"run={manifest.get('run', '?')} "
        f"commit={manifest.get('commit', '?')}",
        flush=True,
    )

    expected = manifest.get("db_sha256", "")
    if not expected:
        print("::error::manifest 里没有 db_sha256，无法自证", flush=True)
        return 1

    actual = sha256(db)
    if actual != expected:
        print(
            f"::error::哈希与 manifest 不一致：manifest {expected}，取回 {actual}",
            flush=True,
        )
        return 1

    size = db.stat().st_size
    declared = manifest.get("db_bytes", "")
    if declared and declared != str(size):
        print(
            f"::error::字节数不一致：manifest {declared}，取回 {size}",
            flush=True,
        )
        return 1
    print(f"  哈希与 manifest 一致：{actual}（{size} 字节）", flush=True)

    # 第二关：把它当数据库打开。这才是真实恢复时真正会失败的那一步。
    ok, notes = verify(db)
    for line in notes:
        print(f"  {line}", flush=True)
    if not ok:
        print(f"::error::取回的归档不可用，备份等于没做：{db}", flush=True)
        return 1

    print(f"取回的归档可用：{db}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())