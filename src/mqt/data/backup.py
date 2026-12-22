"""仓库备份与恢复。

备份用 SQLite `VACUUM INTO`（一致性快照，自动处理 WAL，无需停服），
比直接拷贝文件安全。恢复前会先给当前库留一份 pre-restore 备份。
"""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

_REQUIRED_TABLES = {"bars", "universe", "valuation_bars", "financials"}


def _default_backup_dir(db_path: Path) -> Path:
    d = db_path.parent / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def rotate_backups(backup_dir: Path, *, keep: int) -> list[str]:
    """滚动保留最近 keep 份 mqt-<时间戳>.db，返回被删除的文件名。

    只动自动命名的主库备份；pre-restore-*.db 是恢复现场，不参与滚动。
    缓存库（mqt-cache.db）不备份——它是可重建的派生数据。
    """
    files = sorted(backup_dir.glob("mqt-*.db"), key=lambda p: p.name, reverse=True)
    removed: list[str] = []
    for old in files[max(keep, 1):]:
        old.unlink()
        removed.append(old.name)
    return removed


def backup(
    db: Session, db_path: str, out: str | None = None, *, keep: int | None = None
) -> dict[str, Any]:
    """生成一致性备份（VACUUM INTO），自动命名时按 keep 滚动清理旧备份。

    返回 {path, mb, created_at, removed}。
    """
    src = Path(db_path)
    if out:
        target = Path(out)
        auto_named = False
    else:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = _default_backup_dir(src) / f"mqt-{stamp}.db"
        auto_named = True
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    # checkpoint 把 WAL 并回主库，再 VACUUM INTO 生成快照
    db.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    db.commit()
    # VACUUM INTO 目标不接受参数占位 → 用 sqlsafe.literal 生成受控字面量
    from mqt.db.sqlsafe import literal

    db.execute(text(f"VACUUM INTO {literal(str(target))}"))
    db.commit()
    removed: list[str] = []
    if auto_named:
        from mqt.config import backup_keep

        removed = rotate_backups(target.parent, keep=keep if keep is not None else backup_keep())
    return {
        "path": str(target),
        "mb": round(target.stat().st_size / 1e6, 1),
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "removed": removed,
    }


def verify(src: str) -> dict[str, Any]:
    """校验候选备份：可打开且含必需表。"""
    import sqlite3

    p = Path(src)
    if not p.exists():
        raise FileNotFoundError(f"备份文件不存在: {src}")
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    try:
        names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        con.close()
    missing = _REQUIRED_TABLES - names
    return {"path": str(p), "tables": len(names), "missing": sorted(missing)}


def restore(db_path: str, src: str) -> dict[str, Any]:
    """用 src 覆盖当前库；覆盖前自动留一份 pre-restore 备份。"""
    info = verify(src)
    if info["missing"]:
        raise ValueError(f"备份缺少必需表: {info['missing']}")
    cur = Path(db_path)
    safety: str | None = None
    if cur.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        safety_path = _default_backup_dir(cur) / f"pre-restore-{stamp}.db"
        shutil.copy2(cur, safety_path)
        safety = str(safety_path)
    # 覆盖前清掉 WAL/SHM，避免旧日志污染新库
    for suffix in ("-wal", "-shm"):
        side = Path(str(cur) + suffix)
        if side.exists():
            side.unlink()
    shutil.copy2(src, cur)
    return {"restored_from": src, "db": str(cur), "safety_backup": safety}
