"""基准指数：提供含分红的**全收益指数**，修正基准低估。

问题：个股行情是 qfq 前复权（收益已含分红再投资），但基准用的是
`ak.stock_zh_index_daily('sh000300')` 即**沪深300 价格指数**（不含分红）。
两边口径不对称 → "超额"被系统性高估。

实测（2014-01 ~ 2026-09，12.7 年）：
    价格指数 年化 +5.35%  vs  全收益指数 年化 +7.80%  →  差 +2.45 pp/年

本模块从中证指数官网（csindex）拉取全收益指数（如 H00300），按年分块
（长区间会被服务端断开），落库到 bars（symbol=H00300，adjust=none），
供回测基准使用。
"""

from __future__ import annotations

import logging
from datetime import date

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mqt.db.models import Bar

logger = logging.getLogger(__name__)

# 全收益指数代码（中证）：沪深300 全收益
TOTAL_RETURN_SYMBOLS = {"000300": "H00300"}
PRICE_INDEX_FALLBACK = "000300"


def fetch_csi_total_return(symbol: str = "H00300", start: str = "20140101") -> list[dict[str, object]]:
    """中证全收益指数日线（按年分块，规避长区间断连）。"""
    import akshare as ak

    start_year, end_year = int(start[:4]), date.today().year
    parts: list[pd.DataFrame] = []
    for year in range(start_year, end_year + 1):
        for attempt in range(3):
            try:
                df = ak.stock_zh_index_hist_csindex(
                    symbol=symbol, start_date=f"{year}0101", end_date=f"{year}1231"
                )
                if df is not None and len(df):
                    parts.append(df)
                break
            except Exception as exc:  # noqa: BLE001
                if attempt == 2:
                    logger.warning("全收益指数 %s %d 年拉取失败: %s", symbol, year, exc)
    if not parts:
        raise RuntimeError(f"全收益指数 {symbol} 拉取为空")
    df = pd.concat(parts, ignore_index=True)
    close_col = next((c for c in df.columns if "收盘" in c), None)
    if close_col is None:
        raise RuntimeError(f"全收益指数 {symbol} 缺少收盘列: {list(df.columns)[:8]}")
    df = df[["日期", close_col]].rename(columns={"日期": "date", close_col: "close"})
    df["date"] = pd.to_datetime(df["date"])
    df = df.drop_duplicates("date").sort_values("date")
    bars: list[dict[str, object]] = []
    for _, row in df.iterrows():
        close = float(row["close"])
        bars.append(
            {
                "date": str(row["date"])[:10],
                "open": close, "high": close, "low": close, "close": close,
                "volume": 0.0, "amount": None, "change_pct": None,
            }
        )
    return bars


def refresh_total_return_benchmark(
    db: Session, *, start: str = "20140101", price_symbol: str = "000300"
) -> dict[str, object]:
    """拉取并落库全收益指数（symbol=H00300，adjust=none）。

    只合并（merge-only）：按 (date) 插入缺失、原地修正变化值；不删除已有行。
    """
    tr_symbol = TOTAL_RETURN_SYMBOLS.get(price_symbol, "H00300")
    bars = fetch_csi_total_return(tr_symbol, start=start)
    existing = {
        r.date: r
        for r in db.scalars(
            select(Bar).where(Bar.symbol == tr_symbol, Bar.adjust == "none")
        )
    }
    inserted = updated = 0
    for b in bars:
        day = date.fromisoformat(str(b["date"]))
        close = float(b["close"])
        row = existing.get(day)
        if row is None:
            db.add(
                Bar(
                    symbol=tr_symbol,
                    date=day,
                    open=float(b["open"]), high=float(b["high"]),
                    low=float(b["low"]), close=close,
                    volume=float(b["volume"] or 0.0), amount=None, change_pct=None,
                    adjust="none", source="csindex",
                )
            )
            inserted += 1
        elif row.close != close:
            row.open = float(b["open"])
            row.high = float(b["high"])
            row.low = float(b["low"])
            row.close = close
            updated += 1
    db.commit()
    last = db.scalar(select(func.max(Bar.date)).where(Bar.symbol == tr_symbol))
    logger.info("全收益指数 %s: 拉取 %d 根，新增 %d，修正 %d，最新 %s",
                tr_symbol, len(bars), inserted, updated, last)
    return {"symbol": tr_symbol, "rows": len(bars), "inserted": inserted,
            "updated": updated, "last_date": str(last), "start": start}


def benchmark_symbol(db: Session, price_symbol: str = "000300") -> tuple[str, str]:
    """回测基准代码：优先全收益指数（含分红），缺失则回退价格指数。

    返回 (symbol, kind)，kind ∈ {"total_return", "price"}。
    """
    tr_symbol = TOTAL_RETURN_SYMBOLS.get(price_symbol, "H00300")
    has_tr = db.scalar(select(Bar.date).where(Bar.symbol == tr_symbol).limit(1))
    if has_tr is not None:
        return tr_symbol, "total_return"
    return price_symbol, "price"
