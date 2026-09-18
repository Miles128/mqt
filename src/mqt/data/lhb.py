"""龙虎榜数据管道：每日明细下载（东财）+ 月度因子聚合。

因子（月末截面）：
- lhb_count：当月上榜次数（活跃度，事件强度）
- lhb_net_log：当月净买入额（万元）log（资金流入强度）
- lhb_buy_pct：买入占比（买方力量）
"""

from __future__ import annotations

import logging
from datetime import date as date_type

import akshare as ak
import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from mqt.db.models import LhbDetail

logger = logging.getLogger(__name__)


def _parse_float(value: object) -> float | None:
    try:
        if value is None:
            return None
        result = float(value)
        return result if result == result else None
    except (TypeError, ValueError):
        return None


def fetch_lhb_daily(day: date_type) -> list[dict[str, object]]:
    """单日龙虎榜明细（东财 stock_lhb_detail_em），失败返回空列表。"""
    try:
        df = ak.stock_lhb_detail_em(start_date=day.strftime("%Y%m%d"), end_date=day.strftime("%Y%m%d"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("龙虎榜 %s 获取失败: %s", day, exc)
        return []
    if df is None or df.empty:
        return []
    rows: list[dict[str, object]] = []
    for _, row in df.iterrows():
        try:
            symbol = str(row.get("代码", "")).zfill(6)
            if len(symbol) != 6:
                continue
            rows.append(
                {
                    "date": day.isoformat(),
                    "symbol": symbol,
                    "name": str(row.get("名称", ""))[:64],
                    "reason": str(row.get("上榜原因", ""))[:128],
                    "close": _parse_float(row.get("收盘价")),
                    "change_pct": _parse_float(row.get("涨跌幅")),
                    "turnover_rate": _parse_float(row.get("换手率")),
                    "net_buy": _parse_float(row.get("龙虎榜净买额")),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    return rows


def upsert_lhb(db: Session, rows: list[dict[str, object]]) -> int:
    """按 (date, symbol) 幂等入库，返回插入条数。"""
    if not rows:
        return 0
    existing = {
        (r.date, r.symbol)
        for r in db.scalars(
            select(LhbDetail).where(LhbDetail.date == date_type.fromisoformat(rows[0]["date"]))
        ).all()
    }
    inserted = 0
    for raw in rows:
        day = date_type.fromisoformat(raw["date"])
        key = (day, raw["symbol"])
        if key in existing:
            continue
        db.add(
            LhbDetail(
                date=day,
                symbol=raw["symbol"],
                name=raw["name"],
                reason=raw["reason"],
                close=raw["close"],
                change_pct=raw["change_pct"],
                turnover_rate=raw["turnover_rate"],
                net_buy=raw["net_buy"],
            )
        )
        existing.add(key)
        inserted += 1
    if inserted:
        db.commit()
    return inserted


def _trading_days(start: str, end: str) -> list[date_type]:
    """工具：区间内交易日（用 ak.tool_trade_date_hist_sina，失败降级工作日）。"""
    from mqt.data.warehouse import _ymd_range

    lo, hi = _ymd_range(start, end)
    try:
        df = ak.tool_trade_date_hist_sina()
        days = [d for d in pd.to_datetime(df["trade_date"]).dt.date if lo <= str(d) <= hi]
        return sorted(days)
    except Exception as exc:  # noqa: BLE001
        logger.warning("交易日历获取失败，降级工作日: %s", exc)
        days = pd.bdate_range(lo, hi)
        return [d.date() for d in days]


def lhb_monthly_factors(db: Session, start: str, freq: str = "M") -> pd.DataFrame:
    """周期龙虎榜因子：每 (截面日, symbol) 一行。

    freq=M：按月归集；freq=W：按 W-FRI 周归集；freq=D：按自然日归集（日频面板）。
    组合/IC 按面板 date 再映射一次，这里先输出周期末日。
    """
    rows = db.scalars(
        select(LhbDetail).where(LhbDetail.date >= date_type.fromisoformat(start)).order_by(LhbDetail.date)
    ).all()
    if not rows:
        return pd.DataFrame(columns=["date", "symbol", "lhb_count", "lhb_net_log", "lhb_buy_pct"])
    df = pd.DataFrame([r.to_dict() for r in rows])
    df["date"] = pd.to_datetime(df["date"])
    period = {"W": "W-FRI", "D": "D"}.get(freq, "M")
    df["period"] = df["date"].dt.to_period(period)

    grouped = (
        df.groupby(["period", "symbol"], as_index=False)
        .agg(
            lhb_count=("date", "count"),
            net_buy_sum=("net_buy", lambda s: s.dropna().sum()),
        )
    )
    grouped["lhb_net_log"] = np.log1p(grouped["net_buy_sum"] / 1e4).replace(0.0, np.nan)
    grouped = grouped.drop(columns=["net_buy_sum"])

    grouped["date"] = grouped["period"].dt.end_time.dt.normalize()
    grouped = grouped.drop(columns=["period"])
    return grouped[["date", "symbol", "lhb_count", "lhb_net_log"]]
