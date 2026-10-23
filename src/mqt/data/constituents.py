"""指数成分股快照。

akshare 只提供"最新"成分股，无法回填历史。这里采用 merge-only 快照：
每次刷新写入当日（或数据源日期）名单，长期运行后即可按 as_of 查询历史池。
在历史快照不足时，研究侧必须显式标注代理口径，不能假装是历史成分股。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from datetime import date, datetime
from typing import Any

import akshare as ak
from sqlalchemy import select
from sqlalchemy.orm import Session

from mqt.db.models import IndexConstituent
from mqt.errors import UpstreamError

logger = logging.getLogger(__name__)

# 自动同步覆盖的宽基指数：沪深300 / 中证500 / 中证1000 / 上证50
AUTO_INDICES = ("000300", "000905", "000852", "000016")
DEFAULT_INDICES = AUTO_INDICES
AUTO_REFRESH_DAYS = 30
_CODE_COLS = ("成分券代码", "品种代码", "代码", "证券代码", "symbol", "code")
_NAME_COLS = ("成分券名称", "品种名称", "名称", "证券名称", "name")
_WEIGHT_COLS = ("权重", "weight", "权重(%)")
_DATE_COLS = ("日期", "date", "as_of")


def _pick(row: dict[str, Any], candidates: Iterable[str]) -> Any:
    for key in candidates:
        if key in row and row[key] is not None:
            return row[key]
    return None


def normalise_constituents(df: Any, *, as_of: date | None = None) -> tuple[date, list[dict[str, Any]]]:
    """数据源 DataFrame → (快照日, 成分股列表)。列名做多源兼容。"""
    if df is None or getattr(df, "empty", True):
        raise UpstreamError("成分股列表为空")
    rows: list[dict[str, Any]] = []
    snapshot = as_of
    for raw in df.to_dict("records"):
        code = _pick(raw, _CODE_COLS)
        if code is None:
            continue
        symbol = str(code).strip().split(".")[0].zfill(6)
        if not symbol.isdigit() or len(symbol) != 6:
            continue
        raw_date = _pick(raw, _DATE_COLS)
        if snapshot is None and raw_date is not None:
            try:
                snapshot = datetime.fromisoformat(str(raw_date)[:10]).date()
            except ValueError:
                snapshot = None
        weight = _pick(raw, _WEIGHT_COLS)
        try:
            weight_value = float(weight) if weight is not None else None
        except (TypeError, ValueError):
            weight_value = None
        rows.append(
            {
                "symbol": symbol,
                "name": str(_pick(raw, _NAME_COLS) or "").strip(),
                "weight": weight_value,
            }
        )
    if not rows:
        raise UpstreamError("成分股列表无有效代码")
    return snapshot or date.today(), rows


def fetch_index_constituents(index_code: str = "000300") -> Any:
    """中证指数官网最新成分股（带权重）。失败时降级到无权重接口。"""
    try:
        return ak.index_stock_cons_weight_csindex(symbol=index_code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("成分股权重接口失败，降级目录接口: %s", exc)
        return ak.index_stock_cons_csindex(symbol=index_code)


def refresh_index_constituents(
    db: Session,
    index_codes: Iterable[str] | None = None,
    *,
    as_of: date | None = None,
    fetcher: Callable[[str], Any] = fetch_index_constituents,
) -> dict[str, Any]:
    """刷新并 upsert 指数成分股快照；同一 (index_code, as_of, symbol) 覆盖名称/权重。"""
    codes = list(index_codes or DEFAULT_INDICES)
    out: dict[str, Any] = {"snapshots": {}, "indices": codes}
    for index_code in codes:
        snapshot_date, rows = normalise_constituents(fetcher(index_code), as_of=as_of)
        existing = {
            row.symbol: row
            for row in db.scalars(
                select(IndexConstituent).where(
                    IndexConstituent.index_code == index_code,
                    IndexConstituent.as_of == snapshot_date,
                )
            )
        }
        added = updated = 0
        for row in rows:
            current = existing.get(row["symbol"])
            if current is None:
                db.add(
                    IndexConstituent(
                        index_code=index_code,
                        as_of=snapshot_date,
                        symbol=row["symbol"],
                        name=row["name"],
                        weight=row["weight"],
                    )
                )
                added += 1
            else:
                current.name = row["name"] or current.name
                current.weight = row["weight"] if row["weight"] is not None else current.weight
                updated += 1
        db.commit()
        out["snapshots"][index_code] = {
            "as_of": snapshot_date.isoformat(),
            "rows": len(rows),
            "added": added,
            "updated": updated,
        }
    return out


def constituents_as_of(
    db: Session, index_code: str, as_of: date | None = None
) -> dict[str, Any]:
    """取 <= as_of 的最近一份快照；没有快照时返回空列表并标明代理缺口。"""
    query = select(IndexConstituent).where(IndexConstituent.index_code == index_code)
    if as_of is not None:
        query = query.where(IndexConstituent.as_of <= as_of)
    latest = db.scalar(
        query.order_by(IndexConstituent.as_of.desc()).limit(1)
    )
    if latest is None:
        return {"index_code": index_code, "as_of": None, "symbols": [], "proxy": False}
    snapshot_date = latest.as_of
    rows = list(
        db.scalars(
            select(IndexConstituent)
            .where(
                IndexConstituent.index_code == index_code,
                IndexConstituent.as_of == snapshot_date,
            )
            .order_by(IndexConstituent.symbol)
        )
    )
    return {
        "index_code": index_code,
        "as_of": snapshot_date.isoformat(),
        "symbols": [row.symbol for row in rows],
        "proxy": as_of is not None and snapshot_date < as_of,
        "count": len(rows),
    }


def constituents_refresh_due(
    last_as_of: date | None, today: date, *, days: int = AUTO_REFRESH_DAYS
) -> bool:
    """快照是否到期：无快照或距上次快照 >= days。"""
    return last_as_of is None or (today - last_as_of).days >= days


def constituent_status(db: Session) -> list[dict[str, Any]]:
    """每个指数的快照数、起止日与最新行数。"""
    from sqlalchemy import func

    rows = db.execute(
        select(
            IndexConstituent.index_code,
            func.count(func.distinct(IndexConstituent.as_of)),
            func.min(IndexConstituent.as_of),
            func.max(IndexConstituent.as_of),
        ).group_by(IndexConstituent.index_code)
    ).all()
    out: list[dict[str, Any]] = []
    for code, snapshots, first, last in rows:
        count = db.scalar(
            select(func.count())
            .select_from(IndexConstituent)
            .where(IndexConstituent.index_code == code, IndexConstituent.as_of == last)
        )
        out.append(
            {
                "index_code": code,
                "snapshots": int(snapshots),
                "first_as_of": first.isoformat() if first else None,
                "last_as_of": last.isoformat() if last else None,
                "latest_rows": int(count or 0),
            }
        )
    return out
