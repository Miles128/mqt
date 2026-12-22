"""仓库体检（mqt doctor）：把"数据是否可信"变成可执行的检查清单。

覆盖：行情 OHLC 合法性、估值异常、财务公告日逻辑、股票池状态、
研究缓存死指纹、Parquet 同步、卡住的任务。输出分级（ok/warn/error）。
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from mqt.config import DATA_START


def _one(db: Session, sql: str, **params: Any) -> Any:
    return db.execute(text(sql), params).scalar()


def _cache_findings(db: Session) -> tuple[str, str, int | None, str]:
    """研究缓存死指纹检查（传入的是独立缓存库会话）。"""
    try:
        dead = _one(
            db, "SELECT COUNT(*) FROM factor_panel_cache WHERE start <> :s", s=DATA_START
        ) or 0
        fps = _one(db, "SELECT COUNT(DISTINCT params_fp) FROM factor_panel_cache") or 0
    except Exception as exc:  # noqa: BLE001
        return ("研究缓存死指纹", "warn", None, f"缓存库检查失败: {exc}")
    return (
        "研究缓存死指纹",
        "warn" if dead else "ok",
        int(dead),
        f"start != {DATA_START} 的行（当前 {fps} 个指纹）",
    )


def run_checks(
    db: Session,
    *,
    cache_db: Session | None = None,
    stale_days: int = 7,
    stuck_hours: int = 6,
) -> dict[str, Any]:
    """返回 {status, checked_at, findings:[{check,level,count,detail}]}。

    cache_db：研究缓存库会话（独立缓存库 mqt-cache.db）；缺省时只读巡检。
    """
    findings: list[dict[str, Any]] = []

    def add(check: str, level: str, count: int | None, detail: str = "") -> None:
        findings.append({"check": check, "level": level, "count": count, "detail": detail})

    # ── 行情 ──
    # close<=0：停牌/占位 bar（东财对无成交日给 0）——warn，非错误
    zero_close = _one(db, "SELECT COUNT(*) FROM bars WHERE close <= 0") or 0
    add("bars 零价（停牌/占位）", "warn" if zero_close else "ok", int(zero_close),
        "close<=0 的行（多为无成交日占位）" if zero_close else "")

    # 结构性非法：close 越出 [low, high]、high<low、量负——这些是真错误
    ohlc_bad = _one(
        db,
        """
        SELECT COUNT(*) FROM bars
        WHERE volume < 0 OR high < low
           OR (high > 0 AND close > high * 1.001)
           OR (low > 0 AND close < low * 0.999)
        """,
    ) or 0
    add("bars OHLC 结构性非法", "error" if ohlc_bad else "ok", int(ohlc_bad),
        "close 越界 / high<low / volume<0" if ohlc_bad else "")

    bars_max = _one(db, "SELECT MAX(date) FROM bars")
    pool_max = _one(db, "SELECT MAX(last_bar_date) FROM universe")
    if bars_max and pool_max:
        lag = (pool_max - bars_max).days if hasattr(pool_max, "__sub__") else 0
        add("bars 与股票池同步", "warn" if lag > stale_days else "ok", lag,
            f"库内最新 {bars_max}，池内最新 {pool_max}")

    no_bars = _one(
        db,
        """
        SELECT COUNT(*) FROM universe u
        WHERE u.market = 'A'
          AND NOT EXISTS (SELECT 1 FROM bars b WHERE b.symbol = u.symbol)
        """,
    ) or 0
    add("股票池有池无行情", "warn" if no_bars else "ok", int(no_bars), "")

    # change_pct 真值覆盖：sina 主源无「涨跌幅」列，仅东财降级路径落库；
    # 回测涨跌停判定用 qfq 近似兜底，真值随降级路径逐步积累
    pct_rows = _one(db, "SELECT COUNT(*) FROM bars WHERE change_pct IS NOT NULL") or 0
    pct_syms = _one(
        db, "SELECT COUNT(DISTINCT symbol) FROM bars WHERE change_pct IS NOT NULL"
    ) or 0
    total_syms = _one(db, "SELECT COUNT(DISTINCT symbol) FROM bars") or 0
    add(
        "bars 涨跌幅真值覆盖",
        "ok" if pct_rows else "warn",
        int(pct_rows),
        f"{pct_syms}/{total_syms} 只有真值；sina 主源无此列，回测用 qfq 近似兜底"
        if pct_rows
        else "全为 NULL（sina 主源无此列），回测涨跌停判定走 qfq 近似",
    )

    # ── 估值 ──
    # total_mv<=0 非法；pb<=0 属负净资产（困境公司），是合法值
    mv_bad = _one(db, "SELECT COUNT(*) FROM valuation_bars WHERE total_mv <= 0") or 0
    add("valuation 市值为 0", "error" if mv_bad else "ok", int(mv_bad), "total_mv<=0" if mv_bad else "")
    neg_pb = _one(db, "SELECT COUNT(*) FROM valuation_bars WHERE pb <= 0") or 0
    add("valuation 负 PB（合法）", "ok", int(neg_pb), "净资产为负，属正常财务状态")

    # ── 财务 ──
    fin_bad = _one(
        db, "SELECT COUNT(*) FROM financials WHERE announce_date < report_date"
    ) or 0
    add("financials 公告日逻辑", "error" if fin_bad else "ok", int(fin_bad),
        "announce_date 早于 report_date" if fin_bad else "")

    fin_cov = _one(db, "SELECT COUNT(DISTINCT symbol) FROM financials") or 0
    pool_a = _one(db, "SELECT COUNT(*) FROM universe WHERE market='A'") or 0
    miss = max(0, int(pool_a) - int(fin_cov))
    add("financials 覆盖", "warn" if miss > pool_a * 0.1 else "ok", miss,
        f"池内 {pool_a} 只，财务覆盖 {fin_cov} 只")

    # ── 股票池 ──
    delisted = _one(db, "SELECT COUNT(*) FROM universe WHERE status='delisted'") or 0
    add("股票池退市标记", "ok", int(delisted), f"已标记退市 {delisted} 只")

    # ── 研究缓存（独立缓存库 mqt-cache.db）──
    if cache_db is None:
        from mqt.db.cache import get_cache_session

        with get_cache_session() as cache_session:
            finding = _cache_findings(cache_session)
    else:
        finding = _cache_findings(cache_db)
    add(*finding)

    # ── Parquet 同步 ──
    try:
        from mqt.data.parquet_store import parquet_max_date

        pq = parquet_max_date("bars")
        if pq is None:
            add("Parquet 快照", "warn", None, "尚未导出（mqt export-parquet）")
        else:
            same = str(pq) >= str(bars_max) if bars_max else False
            add("Parquet 快照", "ok" if same else "warn",
                0 if same else 1, f"快照 {pq} vs 库内 {bars_max}")
    except Exception as exc:  # noqa: BLE001
        add("Parquet 快照", "warn", None, f"检查失败: {exc}")

    # ── schema / 研究池 ──
    from mqt.db.schema import SCHEMA_VERSION

    stored_version = _one(
        db, "SELECT value FROM schema_meta WHERE key='schema_version'"
    )
    if stored_version is None:
        add("schema 版本", "warn", None, f"缺少版本记录（代码 v{SCHEMA_VERSION}）")
    else:
        add(
            "schema 版本",
            "ok" if str(stored_version) == str(SCHEMA_VERSION) else "warn",
            0 if str(stored_version) == str(SCHEMA_VERSION) else 1,
            f"库内 v{stored_version} / 代码 v{SCHEMA_VERSION}",
        )

    snapshot = _one(db, "SELECT MAX(as_of) FROM index_constituents")
    if snapshot is None:
        add("指数成分股快照", "warn", None, "尚未积累（mqt constituents refresh）")
    else:
        snap_date = (
            date.fromisoformat(str(snapshot)[:10])
            if not hasattr(snapshot, "isoformat")
            else snapshot
        )
        age = (datetime.now(UTC).date() - snap_date).days
        add(
            "指数成分股快照",
            "warn" if age > 45 else "ok",
            age,
            f"最新 {snap_date}，{age} 天前",
        )

    # ── 任务 ──
    cutoff = datetime.now(UTC) - timedelta(hours=stuck_hours)
    stuck = _one(
        db,
        "SELECT COUNT(*) FROM market_tasks WHERE status='running' AND started_at < :c",
        c=cutoff.isoformat(),
    ) or 0
    add("卡住的下载任务", "warn" if stuck else "ok", int(stuck), f">{stuck_hours}h 仍 running")

    # ── 汇总 ──
    levels = {f["level"] for f in findings}
    status = "error" if "error" in levels else ("warn" if "warn" in levels else "ok")
    return {
        "status": status,
        "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "findings": findings,
    }
