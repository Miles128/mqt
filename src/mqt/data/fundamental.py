"""基本面与行业数据管道：估值（日频）/ 财务（季频，公告日对齐）/ 行业板块（日频）。

数据源均走 akshare（与 StockResearch 同源免费生态）：
- 估值：stock_a_indicator_lg（乐咕乐股，全历史 PE/PB/PS/股息率/市值）
- 财务：stock_financial_analysis_indicator（新浪财务分析，含报告期与公告日期）
- 行业：stock_board_industry_name_em + stock_board_industry_hist_em（东财行业板块）
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import akshare as ak
import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mqt.db.models import BoardBar, Financial, ValuationBar
from mqt.errors import InvalidError, NotFoundError, UpstreamError

logger = logging.getLogger(__name__)

# ── 估值 ──

# 百度股市通估值指标 → 列名（逐个拉取后按日期合并；仅收录实测可用指标）
_VALUATION_INDICATORS: list[tuple[str, str]] = [
    ("市盈率(TTM)", "pe_ttm"),
    ("市净率", "pb"),
    ("总市值", "total_mv"),
]


def fetch_valuation_history(symbol: str) -> list[dict[str, object]]:
    """全历史日频估值（百度股市通，多指标合并）。失败抛 RuntimeError。"""
    merged: dict[str, dict[str, object]] = {}
    errors: list[str] = []
    for indicator, col in _VALUATION_INDICATORS:
        try:
            df = ak.stock_zh_valuation_baidu(symbol=symbol, indicator=indicator, period="全部")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{indicator}: {exc}")
            continue
        if df is None or df.empty:
            continue
        for _, row in df.iterrows():
            day = str(row["date"])[:10]
            entry = merged.setdefault(day, {"date": day})
            value = row["value"]
            entry[col] = float(value) if value == value else None
    if not merged:
        raise UpstreamError(f"估值数据获取失败 {symbol}: {'; '.join(errors) or '全部指标为空'}")
    rows = [merged[day] for day in sorted(merged)]
    for entry in rows:
        for col in dict(_VALUATION_INDICATORS).values():
            entry.setdefault(col, None)
    return rows


def refresh_valuation(db: Session, symbol: str) -> dict[str, object]:
    rows = fetch_valuation_history(symbol)
    if not rows:
        raise NotFoundError(f"{symbol} 估值数据为空")
    existing = set(db.scalars(select(ValuationBar.date).where(ValuationBar.symbol == symbol)).all())
    inserted = 0
    for raw in rows:
        day = _parse_date(raw["date"])
        if day is None or day in existing:
            continue
        db.add(
            ValuationBar(
                symbol=symbol,
                date=day,
                pe=raw.get("pe"),
                pe_ttm=raw.get("pe_ttm"),
                pb=raw.get("pb"),
                ps=raw.get("ps"),
                ps_ttm=raw.get("ps_ttm"),
                dv_ratio=raw.get("dv_ratio"),
                dv_ttm=raw.get("dv_ttm"),
                total_mv=raw.get("total_mv"),
                circ_mv=raw.get("circ_mv"),
            )
        )
        existing.add(day)
        inserted += 1
    if inserted:
        db.commit()
    return {"symbol": symbol, "downloaded": len(rows), "inserted": inserted}


# ── 财务（季频，公告日对齐防前视） ──

_FINANCIAL_METRICS = {
    "roe": "净资产收益率(%)",
    "roa": "总资产利润率(%)",
    "gross_margin": "销售毛利率(%)",
    "net_margin": "销售净利率(%)",
    "debt_ratio": "资产负债率(%)",
    "revenue_yoy": "主营业务收入增长率(%)",
    "profit_yoy": "净利润增长率(%)",
    "assets_yoy": "总资产增长率(%)",
    "eps": "摊薄每股收益(元)",
    "bvps": "每股净资产_调整前(元)",
    "ocf_per_share": "每股经营性现金流(元)",
}


def _default_announce_date(report: Any) -> Any:
    """披露规则近似公告日（无公告日数据时的保守防前视做法）：
    年报 4/30、一季报 4/30、中报 8/31、三季报 10/31。"""

    if report.month <= 4:
        return report.replace(month=4, day=30)
    if report.month <= 8:
        return report.replace(month=8, day=31)
    if report.month <= 10:
        return report.replace(month=10, day=31)
    return report.replace(year=report.year + 1, month=4, day=30)


def fetch_financial_history(symbol: str) -> list[dict[str, object]]:
    """新浪财务分析指标（季频，公告日按披露规则近似，防前视）。"""
    try:
        df = ak.stock_financial_analysis_indicator(symbol=symbol)
    except Exception as exc:  # noqa: BLE001
        raise UpstreamError(f"财务数据获取失败 {symbol}: {exc}") from exc
    if df is None or df.empty:
        return []
    rows: list[dict[str, object]] = []
    for _, row in df.iterrows():
        report = _parse_date(row.get("日期"))
        if report is None:
            continue
        announce = _default_announce_date(report)
        metrics: dict[str, object] = {}
        for dst, src in _FINANCIAL_METRICS.items():
            if src in row:
                value = row[src]
                metrics[dst] = float(value) if value == value else None
        rows.append(
            {
                "report_date": report.isoformat(),
                "announce_date": announce.isoformat(),
                "metrics": metrics,
            }
        )
    # EPS 同比预计算（相邻 4 个报告期，语义与公告日对齐一致）
    rows.sort(key=lambda r: r["report_date"])
    for i, row in enumerate(rows):
        eps = row["metrics"].get("eps")
        if eps is not None and i >= 4:
            prev = rows[i - 4]["metrics"].get("eps")
            if prev:
                row["metrics"]["eps_yoy"] = round((eps - prev) / prev, 4)
    return rows


def refresh_financial(db: Session, symbol: str) -> dict[str, object]:
    rows = fetch_financial_history(symbol)
    if not rows:
        raise NotFoundError(f"{symbol} 财务数据为空")
    existing = {
        r.report_date: r
        for r in db.scalars(select(Financial).where(Financial.symbol == symbol)).all()
    }
    inserted = 0
    updated = 0
    for raw in rows:
        report = _parse_date(raw["report_date"])
        if report is None:
            continue
        row = existing.get(report)
        if row is None:
            db.add(
                Financial(
                    symbol=symbol,
                    report_date=report,
                    announce_date=_parse_date(raw["announce_date"]),
                    metrics=raw["metrics"],
                )
            )
            existing[report] = None
            inserted += 1
            continue
        # upsert：补充新指标列（如 roa/assets_yoy/eps_yoy）
        merged = dict(row.metrics or {})
        for key, value in (raw["metrics"] or {}).items():
            if value is not None:
                merged[key] = value
        if merged != (row.metrics or {}):
            row.metrics = merged
            updated += 1
    if inserted or updated:
        db.commit()
    return {"symbol": symbol, "downloaded": len(rows), "inserted": inserted, "updated": updated}


# 东财业绩报表（stock_yjbb_em）列 → 统一财务指标键。
# 单次请求返回一个报告期的全市场（~5900 只），含真实公告日期；
# 相比逐股新浪接口（5539 次请求、易限流）是数量级改进。
_EM_BULK_METRICS = {
    "eps": "每股收益",
    "revenue_yoy": "营业总收入-同比增长",
    "profit_yoy": "净利润-同比增长",
    "bvps": "每股净资产",
    "roe": "净资产收益率",
    "ocf_per_share": "每股经营现金流量",
    "gross_margin": "销售毛利率",
}


def fetch_financial_quarter(report_date: str) -> list[dict[str, object]]:
    """东财业绩报表：单个报告期全市场财务（YYYYMMDD）→ 统一行 schema。

    返回 [{symbol, report_date, announce_date, metrics}]，公告日期用接口的
    「最新公告日期」（真实值），缺失时按披露规则保守近似（防前视）。
    """
    try:
        df = ak.stock_yjbb_em(date=report_date)
    except Exception as exc:  # noqa: BLE001
        raise UpstreamError(f"财务季报获取失败 {report_date}: {exc}") from exc
    if df is None or df.empty:
        return []
    report = _parse_date(report_date)
    if report is None:
        raise InvalidError(f"非法报告期: {report_date}")
    rows: list[dict[str, object]] = []
    for _, src in df.iterrows():
        symbol = str(src.get("股票代码", "")).strip().zfill(6)
        if len(symbol) != 6:
            continue
        # 占位/异常报告期（东财偶发 1900-01-01 等 Excel 纪元戳）跳过
        if report.year < 1990:
            continue
        announce = _parse_date(src.get("最新公告日期")) or _default_announce_date(report)
        metrics: dict[str, object] = {}
        for dst, col in _EM_BULK_METRICS.items():
            value = src.get(col)
            metrics[dst] = float(value) if value is not None and value == value else None
        # 全空行（无任何指标）跳过
        if all(v is None for v in metrics.values()):
            continue
        rows.append(
            {
                "symbol": symbol,
                "report_date": report.isoformat(),
                "announce_date": announce.isoformat(),
                "metrics": metrics,
            }
        )
    return rows


def upsert_financial_rows(db: Session, rows: list[dict[str, object]]) -> int:
    """按 (symbol, report_date) 幂等 upsert（合并指标，保留旧键），返回插入数。"""
    if not rows:
        return 0
    symbols = {str(r["symbol"]) for r in rows}
    existing = {
        (r.symbol, r.report_date): r
        for r in db.scalars(select(Financial).where(Financial.symbol.in_(symbols))).all()
    }
    inserted = 0
    for raw in rows:
        report = _parse_date(raw["report_date"])
        if report is None:
            continue
        symbol = str(raw["symbol"])
        row = existing.get((symbol, report))
        if row is None:
            db.add(
                Financial(
                    symbol=symbol,
                    report_date=report,
                    announce_date=_parse_date(raw["announce_date"]),
                    metrics=raw["metrics"],
                )
            )
            inserted += 1
            continue
        merged = dict(row.metrics or {})
        for key, value in (raw["metrics"] or {}).items():
            if value is not None:
                merged[key] = value
        row.metrics = merged
    db.commit()
    return inserted


def backfill_eps_yoy(db: Session) -> int:
    """按相邻 4 个报告期回填 eps_yoy（东财批量源不直接给）。返回更新行数。"""
    rows = db.scalars(select(Financial).order_by(Financial.symbol, Financial.report_date)).all()
    by_symbol: dict[str, list[Any]] = {}
    for r in rows:
        by_symbol.setdefault(r.symbol, []).append(r)
    updated = 0
    for series in by_symbol.values():
        for i, row in enumerate(series):
            if i < 4:
                continue
            eps = (row.metrics or {}).get("eps")
            prev = (series[i - 4].metrics or {}).get("eps")
            if eps is not None and prev:
                new_yoy = round((eps - prev) / prev, 4)
                if (row.metrics or {}).get("eps_yoy") != new_yoy:
                    metrics = dict(row.metrics or {})
                    metrics["eps_yoy"] = new_yoy
                    row.metrics = metrics
                    updated += 1
    if updated:
        db.commit()
    return updated


# ── 行业板块 ──


def fetch_board_list() -> tuple[str, list[str]]:
    """行业板块名称列表，返回 (数据源, 名称列表)：东财主 / 同花顺备。"""
    try:
        df = ak.stock_board_industry_name_em()
        if df is not None and not df.empty and "板块名称" in df.columns:
            return "em", [str(name) for name in df["板块名称"].tolist()]
    except Exception as exc:  # noqa: BLE001
        logger.warning("东财板块列表失败，降级同花顺: %s", exc)
    try:
        df = ak.stock_board_industry_name_ths()
        if df is not None and not df.empty and "name" in df.columns:
            return "ths", [str(name) for name in df["name"].tolist()]
    except Exception as exc:  # noqa: BLE001
        logger.warning("同花顺板块列表失败: %s", exc)
    raise UpstreamError("行业板块列表获取失败（东财/同花顺均不可用）")


def fetch_board_bars(
    board: str, start: str = "20200101", source: str | None = None
) -> list[dict[str, object]]:
    """行业板块日线：按指定源（探测后直接使用，避免每板块双重尝试）。"""
    end_date = datetime.now(UTC).strftime("%Y%m%d")
    if source in (None, "em"):
        try:
            df = ak.stock_board_industry_hist_em(
                symbol=board, period="daily", start_date=start, end_date=end_date, adjust=""
            )
            if df is not None and not df.empty:
                return _board_rows(
                    df,
                    {
                        "日期": "date",
                        "开盘": "open",
                        "收盘": "close",
                        "最高": "high",
                        "最低": "low",
                        "成交量": "volume",
                        "成交额": "amount",
                    },
                )
            raise UpstreamError("东财返回空")
        except Exception as exc:  # noqa: BLE001
            if source == "em":
                raise UpstreamError(f"行业板块行情获取失败 {board}: {exc}") from exc
            logger.warning("东财板块行情失败 %s，降级同花顺: %s", board, exc)
    if source in (None, "ths"):
        try:
            df = ak.stock_board_industry_index_ths(
                symbol=board, start_date=start, end_date=end_date
            )
            if df is not None and not df.empty:
                return _board_rows(
                    df,
                    {
                        "日期": "date",
                        "开盘价": "open",
                        "收盘价": "close",
                        "最高价": "high",
                        "最低价": "low",
                        "成交量": "volume",
                        "成交额": "amount",
                    },
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("同花顺板块行情失败 %s: %s", board, exc)
    raise UpstreamError(f"行业板块行情获取失败 {board}（东财/同花顺均不可用）")


def refresh_board(
    db: Session, board: str, start: str = "20200101", source: str | None = None
) -> dict[str, object]:
    rows = fetch_board_bars(board, start=start, source=source)
    if not rows:
        raise NotFoundError(f"{board} 行情为空")
    existing = set(db.scalars(select(BoardBar.date).where(BoardBar.symbol == board)).all())
    inserted = 0
    for raw in rows:
        day = _parse_date(raw["date"])
        if day is None or day in existing:
            continue
        db.add(
            BoardBar(
                symbol=board,
                date=day,
                open=float(raw["open"]),
                high=float(raw["high"]),
                low=float(raw["low"]),
                close=float(raw["close"]),
                volume=float(raw["volume"]),
                amount=raw.get("amount"),
            )
        )
        existing.add(day)
        inserted += 1
    if inserted:
        db.commit()
    return {"board": board, "downloaded": len(rows), "inserted": inserted}


def refresh_all_boards(db: Session, start: str = "20200101") -> dict[str, object]:
    """探测数据源后并发拉取全部板块（东财失败时每板块省一次降级尝试）。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    source, boards = fetch_board_list()
    results: list[dict[str, object]] = []
    errors: list[str] = []

    def _work(board: str) -> dict[str, object]:
        return refresh_board(db, board, start=start, source=source)

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(_work, b): b for b in boards}
        for future in as_completed(futures):
            try:
                results.append(future.result())
            except RuntimeError as exc:
                errors.append(f"{futures[future]}: {exc}")
    return {
        "source": source,
        "boards": len(boards),
        "refreshed": len(results),
        "failed": len(errors),
        "errors": errors[:10],
        "results": results,
    }


def _board_rows(df: pd.DataFrame, rename: dict[str, str]) -> list[dict[str, object]]:
    df = df.rename(columns=rename)
    rows: list[dict[str, object]] = []
    for _, row in df.iterrows():
        try:
            rows.append(
                {
                    "date": str(row["date"])[:10],
                    "open": float(row["open"]),
                    "high": float(row["high"]),
                    "low": float(row["low"]),
                    "close": float(row["close"]),
                    "volume": float(row["volume"]),
                    "amount": float(row["amount"]) if row["amount"] == row["amount"] else None,
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    return rows


def board_status(db: Session) -> list[dict[str, object]]:
    rows = db.execute(
        select(
            BoardBar.symbol,
            func.min(BoardBar.date),
            func.max(BoardBar.date),
            func.count(BoardBar.date),
        )
        .group_by(BoardBar.symbol)
        .order_by(BoardBar.symbol)
    ).all()
    return [
        {"board": r[0], "first_date": r[1].isoformat(), "last_date": r[2].isoformat(), "bars": r[3]}
        for r in rows
    ]


def _parse_date(value: object) -> Any | None:
    from datetime import date as date_type

    if isinstance(value, date_type):
        return value
    text = str(value or "")[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


# ── 基本面列合并（估值日频 + 财务季频公告日对齐，全部防前视） ──

VALUATION_COLUMNS = (
    "pe",
    "pe_ttm",
    "pb",
    "ps",
    "ps_ttm",
    "dv_ratio",
    "dv_ttm",
    "total_mv",
    "circ_mv",
)
FINANCIAL_COLUMNS = (
    "roe",
    "roa",
    "gross_margin",
    "net_margin",
    "debt_ratio",
    "revenue_yoy",
    "profit_yoy",
    "assets_yoy",
    "eps",
    "eps_yoy",
    "bvps",
    "ocf_per_share",
)


def _merge_market_returns(db: Session, out: pd.DataFrame) -> pd.DataFrame:
    """合并沪深300 收益列 hs300_ret（Beta/特质波动因子用，缺失则跳过）。"""
    from mqt.data.warehouse import get_bars

    try:
        bench = get_bars(db, "000300", limit=3000)
    except Exception:  # noqa: BLE001
        return out
    if not bench:
        return out
    bench_df = pd.DataFrame(bench)
    bench_df["date"] = pd.to_datetime(bench_df["date"]).astype("datetime64[us]")
    bench_df["hs300_ret"] = bench_df["close"].pct_change()
    out = out.merge(bench_df[["date", "hs300_ret"]], on="date", how="left")
    return out


def enrich_fundamental_columns(db: Session, df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """把估值（日频）与财务（季频，公告日后生效）列合并进 bars，并前向填充。"""
    out = df.copy()
    out["date"] = pd.to_datetime(out["date"]).astype("datetime64[us]")
    out = _merge_market_returns(db, out)

    val_rows = db.scalars(
        select(ValuationBar).where(ValuationBar.symbol == symbol).order_by(ValuationBar.date.asc())
    ).all()
    if val_rows:
        val_df = pd.DataFrame([v.to_dict() for v in val_rows])
        val_df["date"] = pd.to_datetime(val_df["date"]).astype("datetime64[us]")
        for col in VALUATION_COLUMNS:
            if col in val_df.columns:
                out = out.merge(val_df[["date", col]].dropna(subset=[col]), on="date", how="left")
                out[col] = out[col].ffill()

    fin_rows = db.scalars(
        select(Financial).where(Financial.symbol == symbol).order_by(Financial.announce_date.asc())
    ).all()
    if fin_rows:
        fin_df = pd.DataFrame(
            [
                {
                    "announce_date": pd.Timestamp(r.announce_date).as_unit("us"),
                    **{k: v for k, v in r.metrics.items() if k in FINANCIAL_COLUMNS},
                }
                for r in fin_rows
                if r.announce_date is not None
            ]
        )
        if not fin_df.empty:
            fin_df = fin_df.sort_values("announce_date")
            out = pd.merge_asof(
                out.sort_values("date"),
                fin_df,
                left_on="date",
                right_on="announce_date",
                direction="backward",
            )
            out = out.drop(columns=["announce_date"], errors="ignore")
    return out
