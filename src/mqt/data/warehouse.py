"""本地日线 OHLCV 仓库：下载、落库、补齐、查询。

数据源策略继承 StockResearch：
- 全量历史下载直接走 akshare 东方财富（可回溯 1990 年，供回测使用）；
- 实时/近况行情复用 stockresearch.data.providers（sina 主 / akshare 备 / efinance 三级降级）。
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime

import akshare as ak
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mqt.data.markets import is_hk, to_vendor
from mqt.db.models import Bar
from mqt.errors import UpstreamError

logger = logging.getLogger(__name__)

_RENAME_COLS = {
    "日期": "date",
    "开盘": "open",
    "收盘": "close",
    "最高": "high",
    "最低": "low",
    "成交量": "volume",
    "成交额": "amount",
    "涨跌幅": "change_pct",
}

_SH_INDEX_SYMBOLS = frozenset({"000001", "000300"})


def _sina_symbol(symbol: str) -> str:
    """新浪代码：指数 000001/000300 挂 sh 前缀，其余按数字规则。

    北交所规则（关键）：
    - 920xxx（2024 起新代码段）、4xxxxx、8xxxxx → bj 前缀；
    - 否则 5/6/9 开头（基金/沪主板/B 股 900xxx）→ sh；
    - 其余（深主板/创业板 0/3 开头）→ sz。
    """
    if symbol in _SH_INDEX_SYMBOLS:
        return f"sh{symbol}"
    if symbol.startswith(("4", "8", "92")):
        return f"bj{symbol}"
    if symbol.startswith(("5", "6", "9")):
        return f"sh{symbol}"
    return f"sz{symbol}"


def _to_float(value: object) -> float | None:
    try:
        if value is None:
            return None
        result = float(value)
        return result if result == result else None  # NaN → None
    except (TypeError, ValueError):
        return None


def _ymd_range(start: str, end: str) -> tuple[str, str]:
    """YYYYMMDD → YYYY-MM-DD（8 位转 10 位，保证与 bars 的 date 字符串可比较）。

    关键：8 位数字串与带连字符的日期直接比较会错位——'-'（0x2D）小于任何
    数字，导致 '2018-01-02' >= '20180101' 为 False，把整个早于 start 年份的
    数据过滤掉（历史 bug：默认 start=20200101 实际只留下 2021 起全市场）。
    """
    return (
        f"{start[:4]}-{start[4:6]}-{start[6:8]}",
        f"{end[:4]}-{end[4:6]}-{end[6:8]}",
    )


def _normalize_rows(df, fallback_rename: bool = False) -> list[dict[str, object]]:
    """DataFrame 归一化为 bars 列表（新浪/东财两种列名）。"""
    if df is None or df.empty:
        return []
    if fallback_rename:
        df = df.rename(columns=_RENAME_COLS)
    bars: list[dict[str, object]] = []
    for _, row in df.iterrows():
        try:
            volume = _to_float(row["volume"])
            if volume is None:
                continue
            bars.append(
                {
                    "date": str(row["date"])[:10],
                    "open": _to_float(row["open"]) or 0.0,
                    "high": _to_float(row["high"]) or 0.0,
                    "low": _to_float(row["low"]) or 0.0,
                    "close": _to_float(row["close"]) or 0.0,
                    "volume": volume,
                    "amount": _to_float(row["amount"]) if "amount" in row else None,
                    "change_pct": _to_float(row["change_pct"]) if "change_pct" in row else None,
                }
            )
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning("跳过异常行情行: %s", exc)
            continue
    return bars


def download_full_history(
    symbol: str,
    start: str = "19900101",
    end: str | None = None,
    adjust: str = "qfq",
    fallback: bool = True,
) -> list[dict[str, object]]:
    """全量日线下载，与 StockResearch 同哲学：新浪主 / 东方财富备。

    - 主：ak.stock_zh_a_daily（新浪，可回溯至上市日——深市 1991、沪市
      2001 起均可用，start 参数在后端过滤）；
    - 备：ak.stock_zh_a_hist（东方财富，start 起；内部用 mini_racer JS 引擎，
      多线程并发调用会崩溃，并发场景（全市场下载）请置 fallback=False）。
    """
    end_date = end or datetime.now(UTC).strftime("%Y%m%d")
    if is_hk(symbol):
        return _download_hk_history(symbol, start=start, end=end_date, adjust=adjust, fallback=fallback)
    errors: list[str] = []
    try:
        if symbol in _SH_INDEX_SYMBOLS:
            df = ak.stock_zh_index_daily(symbol=_sina_symbol(symbol))
        else:
            df = ak.stock_zh_a_daily(symbol=_sina_symbol(symbol), adjust=adjust)
        bars = _normalize_rows(df)
        if bars:
            # start/end 为 YYYYMMDD（8 位），bars 的 date 为 YYYY-MM-DD（10 位）：
            # 转成 10 位再比较，否则字符串字典序错位（'-' < 数字）。
            lo, hi = _ymd_range(start, end_date)
            bars = [b for b in bars if lo <= b["date"] <= hi]
            logger.info("Sina 全量历史 %s: %d 根", symbol, len(bars))
            return bars
        errors.append("sina 返回空")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"sina 失败: {exc}")
    if not fallback:
        raise UpstreamError(f"全量历史下载失败 {symbol}: {'; '.join(errors)}（已禁用东财降级）")
    try:
        df = ak.stock_zh_a_hist(
            symbol=symbol, period="daily", start_date=start, end_date=end_date, adjust=adjust
        )
        bars = _normalize_rows(df, fallback_rename=True)
        if bars:
            logger.info("Eastmoney 全量历史 %s: %d 根（降级）", symbol, len(bars))
            return bars
        errors.append("eastmoney 返回空")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"eastmoney 失败: {exc}")
    raise UpstreamError(f"全量历史下载失败 {symbol}: {'; '.join(errors)}")


def _download_hk_history(
    symbol: str,
    *,
    start: str,
    end: str,
    adjust: str,
    fallback: bool,
) -> list[dict[str, object]]:
    """港股日线：新浪 stock_hk_daily 主，东财 stock_hk_hist 备。"""
    vendor = to_vendor(symbol)
    errors: list[str] = []
    try:
        df = ak.stock_hk_daily(symbol=vendor, adjust=adjust)
        bars = _normalize_rows(df)
        if bars:
            lo, hi = _ymd_range(start, end)
            bars = [b for b in bars if lo <= b["date"] <= hi]
            logger.info("Sina 港股历史 %s: %d 根", symbol, len(bars))
            return bars
        errors.append("sina 港股返回空")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"sina 港股失败: {exc}")
    if not fallback:
        raise UpstreamError(f"港股历史下载失败 {symbol}: {'; '.join(errors)}（已禁用东财降级）")
    try:
        df = ak.stock_hk_hist(
            symbol=vendor, period="daily", start_date=start, end_date=end, adjust=adjust
        )
        bars = _normalize_rows(df, fallback_rename=True)
        if bars:
            logger.info("Eastmoney 港股历史 %s: %d 根（降级）", symbol, len(bars))
            return bars
        errors.append("eastmoney 港股返回空")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"eastmoney 港股失败: {exc}")
    raise UpstreamError(f"港股历史下载失败 {symbol}: {'; '.join(errors)}")


def upsert_bars(
    db: Session,
    symbol: str,
    bars: list[dict[str, object]],
    *,
    adjust: str = "qfq",
    source: str = "akshare",
) -> int:
    """只合并（merge-only）：插入缺失日期、原地修正变化值；返回新增行数。

    数据政策：已入库数据不删除、不重建。缓存失效只靠 WarehouseRevision
    令牌（指纹的一部分）——旧指纹自然 miss，不在此处删缓存行。
    """
    from uuid import uuid4

    from sqlalchemy.dialects.sqlite import insert

    from mqt.db.models import WarehouseRevision

    if not bars:
        return 0
    existing = {r.date: r for r in db.scalars(select(Bar).where(Bar.symbol == symbol))}
    inserted = 0
    changed = False
    for raw in bars:
        day = _parse_date(raw["date"])
        if day is None:
            continue
        values = {k: float(raw[k]) for k in ("open", "high", "low", "close", "volume")}
        values.update({k: _to_float(raw.get(k)) for k in ("amount", "change_pct")})
        values.update(adjust=adjust, source=source)
        row = existing.get(day)
        if row is None:
            row = Bar(symbol=symbol, date=day, **values)
            db.add(row)
            existing[day] = row
            inserted += 1
            changed = True
        else:
            for key, value in values.items():
                if getattr(row, key) != value:
                    setattr(row, key, value)
                    changed = True
    if changed:
        # 只 bump revision 令牌使旧缓存自然失效；不删缓存行（merge-only 政策）
        stmt = insert(WarehouseRevision).values(name="bars", token=uuid4().hex)
        db.execute(stmt.on_conflict_do_update(index_elements=["name"], set_={"token": stmt.excluded.token}))
        db.commit()
    return inserted


def refill_symbol(
    db: Session,
    symbol: str,
    *,
    start: str = "19900101",
    adjust: str = "qfq",
) -> dict[str, object]:
    """下载全量历史并补齐缺口，返回本次增量。"""
    bars = download_full_history(symbol, start=start, adjust=adjust)
    inserted = upsert_bars(db, symbol, bars, adjust=adjust)
    status = symbol_status(db, symbol)
    return {
        "symbol": symbol,
        "downloaded": len(bars),
        "inserted": inserted,
        "status": status,
    }


def get_bars(
    db: Session,
    symbol: str,
    *,
    start: date | None = None,
    end: date | None = None,
    limit: int | None = None,
    adjust: str = "qfq",
) -> list[dict[str, object]]:
    stmt = select(Bar).where(Bar.symbol == symbol, Bar.adjust == adjust)
    if start is not None:
        stmt = stmt.where(Bar.date >= start)
    if end is not None:
        stmt = stmt.where(Bar.date <= end)
    stmt = stmt.order_by(Bar.date.asc())
    rows = list(db.scalars(stmt).all())
    if limit is not None and len(rows) > limit:
        rows = rows[-limit:]
    return [b.to_dict() for b in rows]


_WAREHOUSE_STATUS_CACHE: dict[tuple[str, str, int], list[dict[str, object]]] = {}


def symbol_status(db: Session, symbol: str) -> dict[str, object] | None:
    from mqt.db.models import UniverseStock

    row = db.execute(
        select(func.min(Bar.date), func.max(Bar.date), func.count(Bar.date)).where(
            Bar.symbol == symbol
        )
    ).one()
    if row[2] == 0:
        return None
    name = db.scalar(select(UniverseStock.name).where(UniverseStock.symbol == symbol)) or ""
    return {
        "symbol": symbol,
        "name": name.strip(),
        "first_date": row[0].isoformat(),
        "last_date": row[1].isoformat(),
        "bar_count": row[2],
    }


def warehouse_status(db: Session) -> list[dict[str, object]]:
    """全仓库状态：单条 GROUP BY + 股票中文名（有修订令牌时进程内缓存）。"""
    from mqt.config import in_pytest
    from mqt.db.models import UniverseStock, WarehouseRevision

    rev_token: str | None = None
    cache_key: tuple[str, str, int] | None = None
    if not in_pytest():
        rev_token = db.scalar(
            select(WarehouseRevision.token).where(WarehouseRevision.name == "bars")
        )
        if rev_token:
            u_count = int(db.scalar(select(func.count()).select_from(UniverseStock)) or 0)
            cache_key = (str(db.get_bind().url), rev_token, u_count)
            cached = _WAREHOUSE_STATUS_CACHE.get(cache_key)
            if cached is not None:
                return cached

    names = {
        sym: (nm or "").strip()
        for sym, nm in db.execute(select(UniverseStock.symbol, UniverseStock.name)).all()
    }
    rows = db.execute(
        select(
            Bar.symbol,
            func.min(Bar.date),
            func.max(Bar.date),
            func.count(Bar.date),
        )
        .group_by(Bar.symbol)
        .order_by(Bar.symbol)
    ).all()
    result: list[dict[str, object]] = [
        {
            "symbol": r[0],
            "name": names.get(r[0], ""),
            "first_date": r[1].isoformat(),
            "last_date": r[2].isoformat(),
            "bar_count": r[3],
        }
        for r in rows
    ]
    if cache_key is not None:
        _WAREHOUSE_STATUS_CACHE.clear()
        _WAREHOUSE_STATUS_CACHE[cache_key] = result
    return result


def _parse_date(value: object) -> date | None:
    text = str(value or "")[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None
