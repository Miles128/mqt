"""仓库维护：数据裁剪（保留起点之后）+ 空间回收 + 研究缓存淘汰。

背景（审计 #4）：SQLite 单文件在 4GB 量级开始出现连接池耗尽/写锁竞争；
其中约 1.6GB 是 factor_panel_cache（研究缓存，同因子集因 start 不同重复
存了 5 份）。本模块提供显式维护入口（CLI: mqt prune / mqt compact）。

缓存库拆分后：cache_stats / cache_report / prune_panel_cache /
prune_legacy_cache / maintain_panel_cache 接收的是「缓存库会话」
（mqt.db.cache.get_cache_session），主库 compact 只处理行情表。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# 可裁剪表：(模型, 日期列名)
_PRUNABLE = (
    ("bars", "Bar", "date"),
    ("valuation_bars", "ValuationBar", "date"),
    ("financials", "Financial", "report_date"),
    ("board_bars", "BoardBar", "date"),
    ("lhb_details", "LhbDetail", "date"),
    ("learned_factor_values", "LearnedFactorValue", "date"),
    ("ml_predictions", "MlPrediction", "date"),
)


def prune_before(db: Session, cutoff: str) -> dict[str, int]:
    """删除 cutoff（YYYYMMDD）之前的数据，返回各表删除行数。

    仅删数据表，不动股票池/任务/策略等元数据；调用后建议 VACUUM 回收空间。
    """
    from mqt.db import models

    iso = f"{cutoff[:4]}-{cutoff[4:6]}-{cutoff[6:8]}"
    removed: dict[str, int] = {}
    for table, model_name, date_col in _PRUNABLE:
        model = getattr(models, model_name, None)
        if model is None:
            continue
        column = getattr(model, date_col)
        result = db.execute(delete(model).where(column < iso))
        removed[table] = int(result.rowcount or 0)
    db.commit()
    logger.info("裁剪 %s 之前数据: %s", iso, removed)
    return removed


def compact(db: Session, *, vacuum: bool = True) -> dict[str, Any]:
    """WAL 截断 + VACUUM 回收空间（VACUUM 不能在事务内执行）。"""
    out: dict[str, Any] = {}
    # 先 checkpoint 把 WAL 并回主库，再 VACUUM 才能真正缩容
    db.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    db.commit()
    out["wal_checkpoint"] = "truncate"
    if vacuum:
        db.commit()  # 确保无活动事务
        db.execute(text("VACUUM"))
        out["vacuum"] = "done"
    return out


def cache_stats(db: Session) -> dict[str, Any]:
    """研究缓存概况：指纹数、行数、BLOB 字节量。"""
    from mqt.db.models import FactorPanelCache

    rows = db.execute(
        select(
            func.count(func.distinct(FactorPanelCache.params_fp)),
            func.count(),
            func.sum(func.length(FactorPanelCache.values_blob)),
        )
    ).one()
    return {
        "fingerprints": int(rows[0] or 0),
        "rows": int(rows[1] or 0),
        "blob_mb": round(float(rows[2] or 0) / 1e6, 1),
    }


def cache_report(db: Session, *, limit: int = 20) -> list[dict[str, Any]]:
    """按指纹列出缓存明细：行数、体积、因子数、覆盖期、写入时间。

    用于判断哪些指纹该保留：优先看 computed_at 与 max_bar_date，而不是
    只盯总 BLOB 大小。limit 只影响展示，不改变保留策略。
    """
    import json

    from mqt.db.models import FactorPanelCache

    rows = db.execute(
        select(
            FactorPanelCache.params_fp,
            func.count(),
            func.sum(
                func.length(FactorPanelCache.values_blob)
                + func.length(FactorPanelCache.forward_blob)
            ),
            func.min(FactorPanelCache.max_bar_date),
            func.max(FactorPanelCache.max_bar_date),
            func.max(FactorPanelCache.computed_at),
            func.max(FactorPanelCache.factor_keys_json),
            func.max(FactorPanelCache.start),
        )
        .group_by(FactorPanelCache.params_fp)
        .order_by(func.max(FactorPanelCache.computed_at).desc())
        .limit(limit)
    ).all()
    out: list[dict[str, Any]] = []
    for fp, count, blob, first, last, computed, keys_json, start in rows:
        try:
            factor_count = len(json.loads(keys_json or "[]"))
        except (TypeError, ValueError):
            factor_count = 0
        out.append(
            {
                "params_fp": fp,
                "rows": int(count),
                "mb": round(float(blob or 0) / 1e6, 1),
                "factors": factor_count,
                "start": start,
                "last_bar_min": first.isoformat() if first else None,
                "last_bar_max": last.isoformat() if last else None,
                "computed_at": computed.isoformat() if computed else None,
            }
        )
    return out


def prune_panel_cache(db: Session, *, keep: int = 4) -> dict[str, Any]:
    """研究缓存淘汰：按最近写入时间保留 keep 个指纹，其余整体删除。

    配合「start-agnostic 缓存」（同一因子集只存一份全量面板），正常情况
    指纹数应稳定在个位数；本函数用于清理历史遗留的冗余指纹。
    """
    from mqt.db.models import FactorPanelCache

    fingerprints = db.execute(
        select(
            FactorPanelCache.params_fp,
            func.max(FactorPanelCache.computed_at),
        )
        .group_by(FactorPanelCache.params_fp)
        .order_by(func.max(FactorPanelCache.computed_at).desc())
    ).all()
    if len(fingerprints) <= keep:
        return {"removed_fingerprints": 0, "removed_rows": 0, "kept": len(fingerprints)}
    drop = [fp for fp, _ in fingerprints[keep:]]
    result = db.execute(
        delete(FactorPanelCache).where(FactorPanelCache.params_fp.in_(drop))
    )
    db.commit()
    return {
        "removed_fingerprints": len(drop),
        "removed_rows": int(result.rowcount or 0),
        "kept": keep,
    }


def count_legacy_cache(db: Session, *, current_start: str) -> dict[str, Any]:
    """统计"旧方案"缓存（start != 当前全局起点），只计数不删除。

    自动流程调用此函数上报，由用户决定是否显式执行 `mqt compact` 清理。
    """
    from sqlalchemy import func

    from mqt.db.models import FactorPanelCache

    row = db.execute(
        select(func.count(), func.count(func.distinct(FactorPanelCache.params_fp))).where(
            FactorPanelCache.start != current_start
        )
    ).one()
    return {"legacy_rows": int(row[0] or 0), "legacy_fingerprints": int(row[1] or 0)}


def prune_legacy_cache(db: Session, *, current_start: str) -> dict[str, Any]:
    """删除"旧方案"缓存指纹——判定标准：start != 当前全局起点。

    start-agnostic 缓存恒以 DATA_START 计算并记录 start，因此 start 不等于
    当前起点的条目必然是旧指纹（含 start 的旧方案，或裁剪前的更长起点），
    新方案下永不命中 → 属死缓存，可安全删除。

    注意：仅由用户显式执行 `mqt compact` 调用；自动流程只计数不上报删除。
    """
    from mqt.db.models import FactorPanelCache

    result = db.execute(
        delete(FactorPanelCache).where(FactorPanelCache.start != current_start)
    )
    db.commit()
    removed = int(result.rowcount or 0)
    if removed:
        logger.info("清理旧方案缓存 %d 行（start != %s）", removed, current_start)
    return {"removed_rows": removed, "current_start": current_start}


def maintain_panel_cache(db: Session, *, current_start: str, keep: int) -> dict[str, Any]:
    """自动维护：删旧方案死缓存 + 按写入时间保留最近 keep 个指纹。"""
    legacy = prune_legacy_cache(db, current_start=current_start)
    evicted = prune_panel_cache(db, keep=keep)
    return {
        "legacy": legacy,
        "evicted": evicted,
        "removed_rows": legacy["removed_rows"] + evicted["removed_rows"],
    }


def freelist_ratio(db: Session) -> float:
    """空闲页占比（判断是否需要 VACUUM 的廉价指标）。"""
    page_count = db.execute(text("PRAGMA page_count")).scalar() or 0
    free = db.execute(text("PRAGMA freelist_count")).scalar() or 0
    return round(free / page_count, 4) if page_count else 0.0


def post_download_maintenance(
    db_path: str, *, current_start: str, do_vacuum: bool = False, do_backup: bool = True
) -> dict[str, Any]:
    """下载完成后的自动维护：淘汰旧研究缓存 + 重导 Parquet + 滚动备份（可选 VACUUM）。

    - 缓存：在独立缓存库（mqt-cache.db）删旧方案死缓存，并按写入时间保留
      最近 `panel_cache_keep()` 个指纹；
    - Parquet 重导保证分析层与仓库同步（读取路径据此切 Parquet/SQLite）；
    - 备份主库（仅行情）并按 `backup_keep()` 滚动保留；
    - VACUUM 默认关闭（需独占锁，运行期可能阻塞 API），仅显式开启时执行，
      且仅在空闲页占比 > 15% 时才做，避免无谓的全库重写。
    """
    from mqt.config import panel_cache_keep

    out: dict[str, Any] = {}
    # 缓存淘汰走独立缓存库会话（缓存表不在主库）
    from mqt.db.cache import get_cache_session

    cache = get_cache_session()
    try:
        out["cache_prune"] = maintain_panel_cache(
            cache, current_start=current_start, keep=panel_cache_keep()
        )
        out["cache"] = cache_stats(cache)
    finally:
        cache.close()
    if do_vacuum:
        from mqt.db.session import SessionLocal

        session = SessionLocal()
        try:
            ratio = freelist_ratio(session)
            out["freelist_ratio"] = ratio
            if ratio > 0.15:
                out["compact"] = compact(session, vacuum=True)
        finally:
            session.close()
    try:
        from mqt.data.parquet_store import export_all

        out["parquet"] = export_all(db_path, start=current_start)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Parquet 重导失败（不影响下载结果）: %s", exc)
        out["parquet"] = {"error": str(exc)[:200]}
    if do_backup:
        try:
            from mqt.data.backup import backup
            from mqt.db.session import SessionLocal

            session = SessionLocal()
            try:
                out["backup"] = backup(session, db_path)
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning("自动备份失败（不影响下载结果）: %s", exc)
            out["backup"] = {"error": str(exc)[:200]}
    return out
