"""信号类研究端点：regime 轮转 / 因子级择时 / 深度因子 / 龙虎榜 IC。"""



from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.api.execution import run_heavy
from mqt.api.routes.mining_common import (  # noqa: F401  共享符号
    _save_learned,
    _spawn_task,
    _split_fundamental_factors,
    _validate_fundamental_cols,
)
from mqt.config import DATA_START
from mqt.db.models import Bar, ValuationBar
from mqt.db.session import get_request_session
from mqt.research.costs import IMPACT_K, STAMP_DUTY_A
from mqt.research.cross_section import (
    cross_sectional_ic_report,
)
from mqt.research.factor_service import (
    get_cross_panel,
    resolve_factors,
    universe_symbols,
)
from mqt.research.factor_timing import LIVE_HOLD_MONTHS, LIVE_TOP_K

logger = logging.getLogger(__name__)


router = APIRouter()

_DEFAULT_BULL_KEYS = ["a158_qtld60", "a158_imax10", "a158_min5", "a158_ma60", "reversal20", "a158_roc30"]
_DEFAULT_BEAR_KEYS = ["a158_corr10", "a158_vstd10", "liquidity", "a158_cord5", "kup", "amount_zscore", "klow", "amplitude", "a158_beta5"]
# 震荡态中性权重集：低波动+流动性+价值（含 pb 需估值数据），轻仓防御
_DEFAULT_CHOP_KEYS = ["a158_corr10", "a158_vstd10", "liquidity", "pb", "reversal20"]


def _merge_lhb_to_panel(db: Session, panel, start: str, freq: str = "M"):
    """面板 merge 龙虎榜周期因子列（lhb_count/lhb_net_log），对齐到面板截面日。"""
    import pandas as pd

    from mqt.data.lhb import lhb_monthly_factors

    lhb = lhb_monthly_factors(db, start, freq=freq)
    if lhb.empty:
        return panel
    panel_ts = pd.to_datetime(sorted(panel["date"].unique()))
    lhb["date"] = pd.to_datetime(lhb["date"])
    month_end_map = {}
    for day in lhb["date"].unique():
        cands = panel_ts[panel_ts >= day]
        if len(cands) > 0:
            month_end_map[day] = cands.min()
    lhb["date"] = lhb["date"].map(month_end_map).dt.strftime("%Y-%m-%d")
    lhb = lhb.dropna(subset=["date"])
    return panel.merge(lhb, on=["date", "symbol"], how="left")


class RegimeComboRequest(BaseModel):
    freq: Literal["D", "W", "M"] = Field(default="M", description="截面频率：D=日频/W=周频/M=月频")
    bull_keys: list[str] | None = Field(default=None, max_length=15)
    bear_keys: list[str] | None = Field(default=None, max_length=15)
    chop_keys: list[str] | None = Field(default=None, max_length=15)
    three_state: bool = Field(default=False)
    rebalance_mode: Literal["periodic", "event"] = Field(
        default="periodic",
        description="periodic=每个截面日调仓（默认）；event=状态翻转且连续 confirm_periods 期确认后调仓",
    )
    confirm_periods: int = Field(default=4, ge=1, le=12, description="event 模式的状态确认期数")
    max_stocks: int = Field(default=5000, ge=50, le=5000)
    horizon: int = Field(default=20, ge=1, le=120)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    top_k: int = Field(default=30, ge=5, le=100)
    fee: float = Field(default=0.0003, ge=0.0, le=0.01)
    slippage: float = Field(default=0.0, ge=0.0, le=0.01)
    account_size: float = Field(
        default=1_000_000, ge=0.0, description="账户规模（元）：冲击按 √V 缩放，0=关闭"
    )
    impact_k: float = Field(
        default=IMPACT_K, ge=0.0, le=5.0, description="开根号律冲击系数 k（单次成交、日波动单位）"
    )
    max_adv_pct: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="容量约束：单票目标金额不超过该股日均成交额的比例；0=关闭",
    )
    train_frac: float | None = Field(
        default=0.6, ge=0.4, le=0.8,
        description="权重定标窗口占前多少期；None=全样本内（读数不可评估），显式传值才出样本外",
    )
    refresh: bool = Field(default=False)
    async_run: bool = Field(default=True)


def _compute_regime_combo(db: Session, req: RegimeComboRequest) -> dict[str, object]:
    import pandas as pd

    from mqt.data.warehouse import get_bars
    from mqt.expressions.engine import FactorDef
    from mqt.research.factor_combo import combo_weights
    from mqt.research.kernels import default_horizon, periods_per_year
    from mqt.research.regime_combo import (
        regime_combo,
        regime_combo3,
        regime_labels,
        regime_labels3,
    )

    horizon = req.horizon or default_horizon(req.freq)  # 未指定则与 freq 对齐
    symbols = universe_symbols(db, req.max_stocks, None)
    all_factors, _ = resolve_factors(db)
    # 震荡态含价值因子 pb → 面板带基本面列（pb 为内置因子，需启用其列）
    factors, _excluded = _split_fundamental_factors(all_factors, ("pb",))
    panel = get_cross_panel(
        db, symbols, factors, start=req.start, horizon=horizon,
        refresh=req.refresh, freq=req.freq, fundamental_cols=("pb",),
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据")
    panel = _merge_lhb_to_panel(db, panel, req.start, freq=req.freq)

    calib = panel
    if req.train_frac is not None:
        from mqt.research.factor_refine import split_panel

        train, panel = split_panel(panel, req.train_frac)
        if train["date"].max() >= panel["date"].min():
            raise ValueError("训练段末日未早于回测段首日：权重仍是样本内定标")
        calib = train

    bull_keys = req.bull_keys or _DEFAULT_BULL_KEYS
    bear_keys = req.bear_keys or _DEFAULT_BEAR_KEYS
    chop_keys = req.chop_keys or _DEFAULT_CHOP_KEYS
    # lhb_net_log 是面板列而非内置因子：补伪 FactorDef 供 IC 报告引用
    extra_factors = [f for f in factors]
    if "lhb_net_log" in panel.columns:
        extra_factors.append(FactorDef(key="lhb_net_log", name="龙虎榜净买入", expression="lhb_net_log"))
    report = cross_sectional_ic_report(calib, extra_factors, min_abs_ic=0.0)
    bull_weights = combo_weights([r for r in report if r["factor"] in bull_keys])
    bear_weights = combo_weights([r for r in report if r["factor"] in bear_keys])
    if not bull_weights or not bear_weights:
        raise ValueError("IC 报告缺 regime 因子")

    bench_bars = get_bars(db, "000300", limit=5000)
    if not bench_bars:
        raise ValueError("仓库无沪深300 基准，请先刷新")
    bench_df = pd.DataFrame(bench_bars)
    benchmark_stats: dict = {}
    index_fwd = _index_section_returns(db, panel, horizon, stats=benchmark_stats)

    if req.rebalance_mode == "event" and not req.three_state:
        raise ValueError("event 调仓模式仅支持三态 Regime")
    if req.three_state:
        chop_weights = combo_weights([r for r in report if r["factor"] in chop_keys])
        regime = regime_labels3(bench_df, band_pct=0.02, confirm_days=3)
        regime.index = pd.to_datetime(regime.index)
        result = regime_combo3(
            panel,
            bull_keys=bull_keys,
            chop_keys=chop_keys,
            bear_keys=bear_keys,
            bull_weights=bull_weights,
            chop_weights=chop_weights,
            bear_weights=bear_weights,
            regime=regime,
            top_k=req.top_k,
            fee=req.fee,
            slippage=req.slippage,
            periods_per_year=periods_per_year(req.freq),
            account_size=req.account_size,
            impact_k=req.impact_k,
            max_adv_pct=req.max_adv_pct,
            index_fwd=index_fwd,
            rebalance_mode=req.rebalance_mode,
            confirm_periods=req.confirm_periods,
        )
        result["chop_keys"] = chop_keys
        result["chop_weights"] = {k: round(v, 4) for k, v in chop_weights.items()}
        result["three_state"] = True
    else:
        regime = regime_labels(bench_df)
        regime.index = pd.to_datetime(regime.index)
        result = regime_combo(
            panel,
            bull_keys=bull_keys,
            bear_keys=bear_keys,
            bull_weights=bull_weights,
            bear_weights=bear_weights,
            regime=regime,
            top_k=req.top_k,
            fee=req.fee,
            slippage=req.slippage,
            periods_per_year=periods_per_year(req.freq),
            account_size=req.account_size,
            impact_k=req.impact_k,
            max_adv_pct=req.max_adv_pct,
            index_fwd=index_fwd,
        )
    if req.train_frac is not None:
        result["label_timing"] = calib.attrs["label_timing"]
    result["bull_keys"] = bull_keys
    result["bear_keys"] = bear_keys
    result["bull_weights"] = {k: round(v, 4) for k, v in bull_weights.items()}
    result["bear_weights"] = {k: round(v, 4) for k, v in bear_weights.items()}
    result["start"] = req.start
    result["horizon"] = horizon
    result["top_k"] = req.top_k
    result["freq"] = req.freq
    _attach_monthly_grid(result)
    result.update(benchmark_stats)
    if req.train_frac is not None:
        result["train_frac"] = req.train_frac
    return result


@router.post("/research/regime-combo", response_model=response.TaskStarted | response.ComboResult, response_model_exclude_unset=True)
async def regime_combo_endpoint(
    req: RegimeComboRequest, db: Session = Depends(get_request_session)
) -> dict[str, object]:
    if not req.async_run:
        return await run_heavy(_compute_regime_combo, db, req)
    return {"task_id": _spawn_task(db, "regime", lambda s: _compute_regime_combo(s, req))}


# 因子级择时默认池：四个验证信号（低波动/流动性/价值 PB/龙虎榜反向）+ 动量趋势。
# 不预设分组——每因子按滚动 IC 独立启用，失效自动归零（区别于 regime 集合级硬切）。
_DEFAULT_TIMING_KEYS = [
    "a158_corr10",
    "a158_vstd10",
    "liquidity",
    "pb",
    "lhb_net_log",
    "a158_qtld60",
    "a158_imax10",
    "a158_min5",
    "a158_ma60",
    "reversal20",
    "a158_roc30",
]


class TimingComboRequest(BaseModel):
    freq: Literal["D", "W", "M"] = Field(default="M", description="截面频率：D=日频/W=周频/M=月频")
    factor_keys: list[str] | None = Field(default=None, max_length=20)
    max_stocks: int = Field(default=5000, ge=50, le=5000)
    horizon: int | None = Field(default=None, ge=1, le=120, description="预测跨度（交易日）；缺省按 freq 对齐：D=1/W=5/M=20")
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    top_k: int = Field(default=LIVE_TOP_K, ge=5, le=100)
    fee: float = Field(default=0.0003, ge=0.0, le=0.01)
    slippage: float = Field(default=0.0, ge=0.0, le=0.01)
    account_size: float = Field(
        default=1_000_000, ge=0.0, description="账户规模（元）：冲击按 √V 缩放，0=关闭"
    )
    impact_k: float = Field(
        default=IMPACT_K, ge=0.0, le=5.0, description="开根号律冲击系数 k（单次成交、日波动单位）"
    )
    max_adv_pct: float = Field(
        default=0.0,
        ge=0.0,
        le=1.0,
        description="容量约束：单票目标金额不超过该股日均成交额的比例；0=关闭",
    )
    window: int = Field(default=12, ge=4, le=250, description="滚动 IC 窗口（单位=截面期数，随 freq 变化：M 期≈1 月 / W≈1 周 / D≈1 日）")
    min_abs_ic: float = Field(default=0.03, ge=0.0, le=0.1)
    mode: Literal["ic", "icir"] = Field(default="ic")
    vote: bool = Field(default=False)
    train_frac: float | None = Field(default=0.6, ge=0.4, le=0.8)
    refresh: bool = Field(default=False)
    async_run: bool = Field(default=True)
    hold_months: int = Field(default=LIVE_HOLD_MONTHS, ge=1, le=6)
    market: Literal["A", "HK"] = Field(default="A")


def _index_section_returns(db: Session, panel, horizon: int, *, stats: dict | None = None) -> dict | None:
    """沪深300 在面板截面日的交易日前瞻收益，供超额对照。"""
    import pandas as pd

    # 基准优先用含分红的全收益指数（个股是 qfq 含分红，价格指数不含 → 会高估超额）
    from mqt.data.benchmark import benchmark_symbol
    from mqt.data.warehouse import get_bars
    from mqt.research.tradable import trading_day_forward

    bench, bench_kind = benchmark_symbol(db)
    bars = get_bars(db, bench, limit=8000, adjust="none" if bench_kind == "total_return" else "qfq")
    if not bars and bench != "000300":
        bars = get_bars(db, "000300", limit=8000)
        bench, bench_kind = "000300", "price"
    if stats is not None:
        stats.update({"benchmark_symbol": bench if bars else None,
                      "benchmark_kind": bench_kind if bars else "unavailable"})
    if not bars:
        return {}
    logger.info("回测基准: %s（%s）", bench, bench_kind)
    if bench_kind != "total_return":
        # 口径降级：个股 qfq 含分红，价格指数不含 → "超额"会被系统性高估（实测 ≈2.45pp/年）
        logger.warning(
            "回测基准为价格指数（%s），与个股 qfq（含分红）口径不一致——超额将偏高；"
            "请执行 mqt benchmark-refresh 落库全收益指数",
            bench,
        )
    frame = pd.DataFrame(bars)
    frame["date"] = pd.to_datetime(frame["date"])
    close = frame.set_index("date")["close"].astype(float)
    out: dict = {}
    for day in panel["date"].unique():
        ts = pd.Timestamp(str(day)[:10])
        ret = trading_day_forward(close, ts, horizon)
        if ret is None:
            continue
        out[ts] = ret
        out[day] = ret
    return out


def _compute_timing_combo(db: Session, req: TimingComboRequest) -> dict[str, object]:
    from mqt.research.factor_timing import factor_timing
    from mqt.research.kernels import (
        default_horizon,
        hold_periods,
        is_horizon_aligned,
        periods_per_year,
    )
    from mqt.research.learned_factors import attach_learned, list_learned

    horizon = req.horizon or default_horizon(req.freq)  # 未指定则与 freq 对齐
    symbols = universe_symbols(db, req.max_stocks, None, market=req.market)
    all_factors, _ = resolve_factors(db)
    hk = req.market == "HK"
    fund = () if hk else ("pb", "total_mv")
    # 价值 pb 为基本面列：启用 pb 需把面板带 fundamental 列构建
    factors, _excluded = _split_fundamental_factors(all_factors, fund)
    risk_needed = {f.key for f in all_factors if f.key in ("market_cap", "vol20")}
    have = {f.key for f in factors}
    factors = list(factors) + [f for f in all_factors if f.key in risk_needed and f.key not in have]
    panel = get_cross_panel(
        db, symbols, factors, start=req.start, horizon=horizon,
        refresh=req.refresh, freq=req.freq, fundamental_cols=fund,
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据")
    if not hk:
        panel = _merge_lhb_to_panel(db, panel, req.start, freq=req.freq)
        if "lhb_net_log" not in panel.columns:
            raise ValueError("龙虎榜数据为空：请先 POST /market/download/lhb")

    learned = {r.key for r in list_learned(db)}
    factor_keys = list(req.factor_keys or _DEFAULT_TIMING_KEYS)
    if hk:
        factor_keys = [k for k in factor_keys if k not in ("lhb_net_log", "pb")]
    learned_keys = [k for k in factor_keys if k in learned]
    if req.factor_keys is None:
        extra = [k for k in ("ml_gbm", "deep_lstm") if k in learned and k not in factor_keys]
        factor_keys.extend(extra)
        learned_keys = extra + learned_keys
    if learned_keys:
        panel = attach_learned(db, panel, learned_keys)
    if "lhb_net_log" not in panel.columns and "lhb_net_log" in factor_keys:
        raise ValueError("面板缺 lhb_net_log 列")
    if "pb" not in panel.columns and "pb" in factor_keys:
        raise ValueError("面板缺 pb 列：请先下载估值数据")
    missing_formula = [k for k in factor_keys if k not in panel.columns]
    if missing_formula:
        raise ValueError(f"面板缺少因子列: {missing_formula}")

    benchmark_stats: dict = {}
    index_fwd = _index_section_returns(db, panel, horizon, stats=benchmark_stats)
    result = factor_timing(
        panel,
        factor_keys,
        window=req.window,
        min_abs_ic=req.min_abs_ic,
        mode=req.mode,
        vote=req.vote,
        top_k=req.top_k,
        fee=req.fee,
        slippage=req.slippage,
        train_frac=req.train_frac,
        hold_months=hold_periods(req.hold_months, req.freq),
        periods_per_year=periods_per_year(req.freq),
        stamp=0.0 if hk else STAMP_DUTY_A,
        account_size=req.account_size,
        impact_k=req.impact_k,
        max_adv_pct=req.max_adv_pct,
        neutralize=True,
        liquidity_col="liquidity" if "liquidity" in panel.columns else None,
        liquidity_floor=0.2 if "liquidity" in panel.columns else 0.0,
        index_fwd=index_fwd,
    )
    result["factor_keys"] = factor_keys
    result["learned_keys"] = learned_keys
    result["start"] = req.start
    result["horizon"] = horizon
    result["horizon_aligned"] = is_horizon_aligned(horizon, req.freq)
    result["window"] = req.window
    result["min_abs_ic"] = req.min_abs_ic
    result["mode"] = req.mode
    result["vote"] = req.vote
    result["hold_months"] = req.hold_months
    result["hold_periods"] = hold_periods(req.hold_months, req.freq)
    result["freq"] = req.freq
    result.update(benchmark_stats)
    _attach_monthly_grid(result)
    if req.train_frac is not None:
        result["train_frac"] = req.train_frac
    return result


@router.post("/research/timing-combo", response_model=response.TaskStarted | response.ComboResult, response_model_exclude_unset=True)
async def timing_combo_endpoint(
    req: TimingComboRequest, db: Session = Depends(get_request_session)
) -> dict[str, object]:
    if not req.async_run:
        return await run_heavy(_compute_timing_combo, db, req)
    return {"task_id": _spawn_task(db, "timing", lambda s: _compute_timing_combo(s, req))}


class DeepFactorRequest(BaseModel):
    freq: Literal["D", "W", "M"] = Field(default="M", description="截面频率：D=日频/W=周频/M=月频")
    max_stocks: int = Field(default=800, ge=100, le=5000)
    horizon: int = Field(default=20, ge=5, le=60)
    seq_len: int = Field(default=60, ge=20, le=120)
    train_frac: float = Field(default=0.6, ge=0.4, le=0.8)
    epochs: int = Field(default=15, ge=3, le=50)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    async_run: bool = Field(default=True)
    save: bool = Field(default=True)
    key: str = Field(default="deep_lstm", min_length=1, max_length=64)
    month_end: bool | None = Field(
        default=None,
        description="月末窗口。None 时 max_stocks≥1500 自动开启，避免全市场日频张量爆内存",
    )
    cap_weight: bool | None = Field(
        default=None,
        description="sqrt(总市值) 加权训练。None 时 max_stocks≥1500 自动开启",
    )


def _attach_monthly_grid(result: dict[str, object]) -> None:
    """给回测结果补「月度网格」指标（跨频率可比口径）。

    各频率原生调仓不变，但把逐期收益按月复利后再算年化/夏普/超额——
    否则期长差异（D=1/W=5/M=20 日）会被误当成收益差异。
    """
    from mqt.research.kernels import monthly_grid_metrics

    target = result.get("out_of_sample") if isinstance(result.get("out_of_sample"), dict) else result
    rows = target.get("monthly") if isinstance(target, dict) else None
    if not rows:
        return
    grid = monthly_grid_metrics(rows)
    if grid:
        result["metrics_monthly"] = grid


def _attach_total_mv(db: Session, dfs: dict, *, start: str) -> None:
    """把估值表总市值 asof 对齐到日线（向后生效，无前视）。"""
    import numpy as np
    import pandas as pd
    from sqlalchemy import select

    symbols = list(dfs)
    chunk = 200
    for i in range(0, len(symbols), chunk):
        part = symbols[i : i + chunk]
        rows = db.execute(
            select(ValuationBar.symbol, ValuationBar.date, ValuationBar.total_mv)
            .where(
                ValuationBar.symbol.in_(part),
                ValuationBar.date >= start,
                ValuationBar.total_mv.is_not(None),
            )
            .order_by(ValuationBar.symbol, ValuationBar.date)
        ).all()
        by: dict[str, list[tuple[object, float]]] = {}
        for r in rows:
            by.setdefault(r.symbol, []).append((r.date, float(r.total_mv)))
        for sym, recs in by.items():
            frame = dfs.get(sym)
            if frame is None or frame.empty:
                continue
            val = pd.DataFrame(recs, columns=["date", "total_mv"])
            val["date"] = pd.to_datetime(val["date"]).astype("datetime64[ns]")
            val = val.sort_values("date")
            left = pd.DataFrame({"date": pd.to_datetime(frame["date"]).astype("datetime64[ns]")})
            left["_i"] = np.arange(len(left))
            merged = pd.merge_asof(
                left.sort_values("date"), val, on="date", direction="backward"
            ).sort_values("_i")
            out = frame.copy()
            out["total_mv"] = merged["total_mv"].to_numpy()
            dfs[sym] = out


def _compute_deep_factor(db: Session, req: DeepFactorRequest) -> dict[str, object]:
    """LSTM 深度因子挖掘：跨股票训练 → 样本外 IC/ICIR + GBM 诚实对照。"""
    import pandas as pd

    # 采样有足够历史的股票
    from sqlalchemy import func as _f
    from sqlalchemy import select

    from mqt.research.deep_factor import train_deep_factor

    rows = db.execute(
        select(Bar.symbol)
        .where(Bar.date >= req.start)
        .group_by(Bar.symbol)
        .having(_f.count() >= req.seq_len * 4)
        .order_by(Bar.symbol)
        .limit(max(req.max_stocks * 4, req.max_stocks))
    ).all()
    symbols = [r[0] for r in rows]
    import numpy as np

    if len(symbols) > req.max_stocks:
        idx = np.linspace(0, len(symbols) - 1, req.max_stocks).astype(int)
        symbols = [symbols[i] for i in idx]

    month_end = req.max_stocks >= 1500 if req.month_end is None else req.month_end
    cols = (
        Bar.symbol, Bar.date, Bar.open, Bar.high, Bar.low,
        Bar.close, Bar.volume, Bar.amount,
    )
    dfs: dict[str, pd.DataFrame] = {}
    chunk = 200
    for i in range(0, len(symbols), chunk):
        part = symbols[i : i + chunk]
        fetched = db.execute(
            select(*cols).where(Bar.symbol.in_(part), Bar.date >= req.start).order_by(Bar.symbol, Bar.date)
        ).all()
        by: dict[str, list[dict[str, object]]] = {}
        for r in fetched:
            by.setdefault(r.symbol, []).append(
                {
                    "date": r.date.isoformat() if hasattr(r.date, "isoformat") else r.date,
                    "open": r.open,
                    "high": r.high,
                    "low": r.low,
                    "close": r.close,
                    "volume": r.volume,
                    "amount": r.amount,
                }
            )
        for key, recs in by.items():
            dfs[key] = pd.DataFrame(recs)

    cap_weight = req.max_stocks >= 1500 if req.cap_weight is None else req.cap_weight
    if cap_weight:
        _attach_total_mv(db, dfs, start=req.start)

    rep = train_deep_factor(
        dfs,
        seq_len=req.seq_len,
        horizon=req.horizon,
        train_frac=req.train_frac,
        epochs=req.epochs,
        sample_stocks=None,
        month_end=month_end,
        cap_weight=cap_weight,
    )
    payload = {
        "seq_len": rep.seq_len,
        "horizon": rep.horizon,
        "n_stocks": rep.n_stocks,
        "n_windows": rep.n_windows,
        "test_ic": round(rep.test_ic, 4),
        "test_icir": round(rep.test_icir, 4),
        "gbm_ic": round(rep.gbm_ic, 4),
        "beats_gbm": rep.beats_gbm,
        "train_months": rep.train_months,
        "test_months": rep.test_months,
        "device": rep.device,
        "start": req.start,
        "month_end": month_end,
        "cap_weight": cap_weight,
        "test_ic_vw": rep.test_ic_vw,
    }
    if req.save and rep.model is not None and rep.scores:
        saved = _save_learned(
            db,
            key=req.key,
            name="LSTM 深度因子",
            kind="deep_lstm",
            features=[],
            hyperparams={
                "horizon": req.horizon,
                "seq_len": req.seq_len,
                "train_frac": req.train_frac,
                "hidden": 64,
                "start": req.start,
                "month_end": month_end,
                "max_stocks": req.max_stocks,
                "cap_weight": cap_weight,
            },
            metrics={
                "test_ic": payload["test_ic"],
                "test_icir": payload["test_icir"],
                "test_ic_vw": payload["test_ic_vw"],
            },
            model=rep.model,
            scores=rep.scores,
            weights_format="torch",
        )
        payload["saved"] = {"key": saved.key, "id": saved.id, "n_values": saved.n_values}
    return payload


@router.post("/research/deep-factor", response_model=response.TaskStarted | response.DeepFactorResult, response_model_exclude_unset=True)
async def deep_factor_endpoint(
    req: DeepFactorRequest, db: Session = Depends(get_request_session)
) -> dict[str, object]:
    if not req.async_run:
        return await run_heavy(_compute_deep_factor, db, req)
    return {"task_id": _spawn_task(db, "deep_factor", lambda s: _compute_deep_factor(s, req))}


class LhbIcRequest(BaseModel):
    freq: Literal["D", "W", "M"] = Field(default="M", description="截面频率：D=日频/W=周频/M=月频")
    max_stocks: int = Field(default=5000, ge=50, le=5000)
    horizon: int = Field(default=20, ge=5, le=120)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    refresh: bool = Field(default=False)
    async_run: bool = Field(default=True)


def _compute_lhb_ic(db: Session, req: LhbIcRequest) -> dict[str, object]:
    """龙虎榜月度因子 × 面板 fwd_ret 截面 IC（事件因子验证）。"""
    import pandas as pd

    from mqt.data.lhb import lhb_monthly_factors
    from mqt.research.factor_refine import orthogonalize_ic_report

    symbols = universe_symbols(db, req.max_stocks, None)
    all_factors, _ = resolve_factors(db)
    factors, _excluded = _split_fundamental_factors(all_factors, ())
    panel = get_cross_panel(
        db, symbols, factors, start=req.start, horizon=req.horizon, refresh=req.refresh, freq=req.freq
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据")
    lhb = lhb_monthly_factors(db, req.start, freq=req.freq)
    if lhb.empty:
        raise ValueError("龙虎榜数据为空：请先 POST /market/download/lhb")

    # 月末对齐：面板 date 为当月最后交易日（字符串）；lhb 月聚合的月末日
    # 近似映射到面板实际月末截面日（向后匹配最近截面日）
    panel_dates = sorted(panel["date"].unique())
    panel_ts = pd.to_datetime(panel_dates)
    lhb["date"] = pd.to_datetime(lhb["date"])
    month_end_map = {}
    for day in lhb["date"].unique():
        candidates = panel_ts[panel_ts >= day]
        if len(candidates) > 0:
            month_end_map[day] = candidates.min()
    lhb["date"] = lhb["date"].map(month_end_map)
    lhb = lhb.dropna(subset=["date"])
    lhb["date"] = lhb["date"].dt.strftime("%Y-%m-%d")

    merged = panel.merge(lhb, on=["date", "symbol"], how="left")
    merged["lhb_count"] = merged["lhb_count"].fillna(0)
    result = orthogonalize_ic_report(merged, ["lhb_count", "lhb_net_log"], [])
    result["lhb_rows"] = int(len(lhb))
    result["start"] = req.start
    result["horizon"] = req.horizon
    return result


@router.post("/research/lhb-ic", response_model=response.TaskStarted | response.OrthoResult, response_model_exclude_unset=True)
async def lhb_ic(req: LhbIcRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    if not req.async_run:
        return await run_heavy(_compute_lhb_ic, db, req)
    return {"task_id": _spawn_task(db, "lhb_ic", lambda s: _compute_lhb_ic(s, req))}

