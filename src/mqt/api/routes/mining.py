"""全市场挖掘端点：截面 IC（因子挖掘）+ 截面 ML。

长计算任务化：async_run=True（默认）提交后台任务，前端轮询
GET /research/task/{id} 取结果；async_run=False 走同步路径（测试/小样本）。
"""

from __future__ import annotations

import logging
import threading
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlalchemy.orm import Session

from mqt.config import DATA_START
from mqt.db.models import Bar, MiningTask, ValuationBar
from mqt.db.session import get_session
from mqt.research.cross_section import (
    cross_sectional_ic_report,
    cross_sectional_ml,
)
from mqt.research.factor_service import (
    get_cross_panel,
    resolve_factors,
    universe_symbols,
)
from mqt.research.factor_timing import LIVE_HOLD_MONTHS, LIVE_HORIZON, LIVE_TOP_K
from mqt.research.learned_factors import upsert_learned_factor

logger = logging.getLogger(__name__)
router = APIRouter()


class CrossIcRequest(BaseModel):
    symbols: list[str] | None = None
    max_stocks: int = Field(default=600, ge=50, le=5000)
    horizon: int = Field(default=20, ge=5, le=120)
    min_abs_ic: float = Field(default=0.02, ge=0.0, le=0.2)
    workers: int = Field(default=1, ge=1, le=16)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    refresh: bool = Field(default=False, description="强制全量重算并更新缓存")
    fundamental_cols: list[str] = Field(default_factory=list, max_length=12)
    async_run: bool = Field(default=True, description="后台任务化；False 为同步阻塞")
    recent_periods: int = Field(default=12, ge=6, le=36)
    market: Literal["A", "HK"] = Field(default="A")


class CrossMlRequest(BaseModel):
    features: list[str] = Field(min_length=3, max_length=30)
    symbols: list[str] | None = None
    max_stocks: int = Field(default=600, ge=50, le=5000)
    horizon: int = Field(default=20, ge=5, le=120)
    top_k: int = Field(default=20, ge=5, le=100)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    refresh: bool = Field(default=False, description="强制全量重算并更新缓存")
    fundamental_cols: list[str] = Field(default_factory=list, max_length=12)
    async_run: bool = Field(default=True, description="后台任务化；False 为同步阻塞")
    save: bool = Field(default=True, description="保存测试段得分与模型权重")
    key: str = Field(default="ml_gbm", min_length=1, max_length=64)
    market: Literal["A", "HK"] = Field(default="A")


def _validate_fundamental_cols(cols: list[str]) -> tuple[str, ...]:
    from mqt.data.fundamental import FINANCIAL_COLUMNS, VALUATION_COLUMNS

    allowed = set(VALUATION_COLUMNS) | set(FINANCIAL_COLUMNS)
    unknown = [c for c in cols if c not in allowed]
    if unknown:
        raise ValueError(f"未知基本面列: {unknown}（可用: {sorted(allowed)}）")
    return tuple(cols)


_FUND_EXTERNAL_NAMES = frozenset({"hs300_ret"})


def _expr_references(expr: str) -> set[str]:
    """表达式引用的名字（AST，不含函数名）。"""
    import ast as ast_mod

    try:
        tree = ast_mod.parse(expr, mode="eval")
    except SyntaxError:
        return set()
    names = {node.id for node in ast_mod.walk(tree) if isinstance(node, ast_mod.Name)}
    calls = {
        node.func.id
        for node in ast_mod.walk(tree)
        if isinstance(node, ast_mod.Call) and isinstance(node.func, ast_mod.Name)
    }
    return names - calls


def _save_learned(
    db: Session,
    *,
    key: str,
    name: str,
    kind: str,
    features: list[str],
    hyperparams: dict[str, object],
    metrics: dict[str, object],
    model: object,
    scores: list[dict[str, object]],
    weights_format: str | None = None,
):
    from mqt.expressions.engine import FACTOR_NAME_RE
    from mqt.expressions.registry import all_factor_defs

    if not FACTOR_NAME_RE.match(key):
        raise ValueError("因子名须为字母/下划线开头，仅含字母数字下划线")
    expr_keys = {f.key for f in all_factor_defs(db)}
    if key in expr_keys:
        raise ValueError(f"key 与表达式因子冲突: {key}")
    return upsert_learned_factor(
        db,
        key=key,
        name=name,
        kind=kind,
        features=features,
        hyperparams=hyperparams,
        metrics=metrics,
        model=model,
        scores=scores,
        weights_format=weights_format,
    )


def _split_fundamental_factors(
    factors, fundamental_cols: tuple[str, ...]
) -> tuple[list, list[str]]:
    """面板无基本面列时排除依赖基本面列（含间接依赖）的因子，避免恒 None 死因子。

    迭代到不动点：A 依赖 B、B 依赖 pe_ttm → A 也排除。
    """
    from mqt.data.fundamental import FINANCIAL_COLUMNS, VALUATION_COLUMNS

    if fundamental_cols:
        return list(factors), []
    fund_names = set(VALUATION_COLUMNS) | set(FINANCIAL_COLUMNS) | _FUND_EXTERNAL_NAMES
    excluded: set[str] = set()
    while True:
        changed = False
        for f in factors:
            if f.key in excluded:
                continue
            refs = _expr_references(f.render())
            if refs & (fund_names | excluded):
                excluded.add(f.key)
                changed = True
        if not changed:
            break
    kept = [f for f in factors if f.key not in excluded]
    return kept, sorted(excluded)


def _compute_cross_ic(db: Session, req: CrossIcRequest) -> dict[str, object]:
    symbols = universe_symbols(db, req.max_stocks, req.symbols, market=req.market)
    all_factors, _ = resolve_factors(db)
    fundamental_cols = _validate_fundamental_cols(req.fundamental_cols)
    factors, excluded = _split_fundamental_factors(all_factors, fundamental_cols)
    cache: dict[str, object] = {}
    panel = get_cross_panel(
        db,
        symbols,
        factors,
        start=req.start,
        horizon=req.horizon,
        workers=req.workers,
        refresh=req.refresh,
        stats=cache,
        fundamental_cols=fundamental_cols,
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据")
    from mqt.research.factor_refine import (
        annotate_recency,
        calibrated_threshold,
        noise_ic_distribution,
        recency_gate,
    )

    noise = noise_ic_distribution(panel)
    cal = calibrated_threshold(noise)
    effective = max(cal, req.min_abs_ic)
    report = cross_sectional_ic_report(panel, factors, min_abs_ic=effective)
    gate = recency_gate(
        panel,
        [str(r["factor"]) for r in report],
        threshold=effective,
        recent_periods=req.recent_periods,
    )
    annotate_recency(report, gate)
    return {
        "symbols": len(symbols),
        "horizon": req.horizon,
        "start": req.start,
        "rows": len(panel),
        "screened": len(report),
        "ranking": report,
        "cache": cache,
        "excluded_factors": excluded,
        "calibrated_threshold": round(cal, 4),
        "min_abs_ic": round(effective, 4),
        "recent_periods": req.recent_periods,
        "stale_count": sum(1 for r in report if r.get("stale")),
    }


def _compute_cross_ml(db: Session, req: CrossMlRequest) -> dict[str, object]:
    symbols = universe_symbols(db, req.max_stocks, req.symbols, market=req.market)
    features, missing = resolve_factors(db, req.features)
    if missing:
        raise ValueError(f"未知因子: {missing}")
    fundamental_cols = _validate_fundamental_cols(req.fundamental_cols)
    features, excluded = _split_fundamental_factors(features, fundamental_cols)
    if len(features) < 3:
        raise ValueError(f"排除基本面依赖因子后特征不足 3 个: {excluded}")
    cache: dict[str, object] = {}
    panel = get_cross_panel(
        db,
        symbols,
        features,
        start=req.start,
        horizon=req.horizon,
        refresh=req.refresh,
        stats=cache,
        fundamental_cols=fundamental_cols,
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据")
    fitted = cross_sectional_ml(
        panel, [f.key for f in features], top_k=req.top_k, return_fit=req.save
    )
    if req.save:
        result, model, scores = fitted
        saved = _save_learned(
            db,
            key=req.key,
            name="截面 GBM",
            kind="cross_ml",
            features=[f.key for f in features],
            hyperparams={"horizon": req.horizon, "start": req.start, "top_k": req.top_k},
            metrics={"test_ic": result["test_ic"], "rmse": result["rmse"]},
            model=model,
            scores=scores,
        )
        result["saved"] = {"key": saved.key, "id": saved.id, "n_values": saved.n_values}
    else:
        result = fitted
    result["symbols"] = len(symbols)
    result["horizon"] = req.horizon
    result["start"] = req.start
    result["cache"] = cache
    result["excluded_factors"] = excluded
    return result


def _reap_stale_tasks(db: Session) -> None:
    """回收进程中断残留任务：仅回收超时（>30 分钟）非终态任务。

    不能回收全部 pending/running——并行提交的新任务会被误杀。
    """
    from datetime import UTC, datetime, timedelta

    cutoff = datetime.now(UTC) - timedelta(minutes=30)
    db.execute(
        update(MiningTask)
        .where(
            MiningTask.status.in_(["pending", "running"]),
            MiningTask.started_at < cutoff,
        )
        .values(status="failed", message="任务超时或进程中断，已回收")
    )
    db.commit()


def _spawn_task(db: Session, kind: str, runner) -> int:
    _reap_stale_tasks(db)
    task = MiningTask(kind=kind, status="pending")
    db.add(task)
    db.commit()
    db.refresh(task)
    task_id = task.id

    def _run() -> None:
        from datetime import UTC, datetime

        from mqt.db.session import SessionLocal

        session = SessionLocal()
        try:
            row = session.get(MiningTask, task_id)
            row.status = "running"
            row.message = "面板计算中…"
            session.commit()
            result = runner(session)
            row = session.get(MiningTask, task_id)
            row.status = "done"
            row.result = result
            row.message = ""
            row.finished_at = datetime.now(UTC)
            session.commit()
        except Exception as exc:  # noqa: BLE001
            logger.exception("挖掘任务 %s 失败", task_id)
            session.rollback()
            row = session.get(MiningTask, task_id)
            if row:
                row.status = "failed"
                row.message = str(exc)[:400]
                row.finished_at = datetime.now(UTC)
                session.commit()
        finally:
            session.close()

    threading.Thread(target=_run, daemon=True).start()
    return task_id


@router.post("/research/cross-ic")
def cross_ic(req: CrossIcRequest, db: Session = Depends(get_session)) -> dict[str, object]:
    if not req.async_run:
        try:
            return _compute_cross_ic(db, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 后台线程不能创建 forkserver 进程池（macOS 会挂起）：任务模式强制串行；
    # 串行全市场 ~2-3 分钟，可接受。
    task_req = req.model_copy(update={"workers": 1})
    return {"task_id": _spawn_task(db, "cross_ic", lambda s: _compute_cross_ic(s, task_req))}


@router.post("/research/cross-ml")
def cross_ml(req: CrossMlRequest, db: Session = Depends(get_session)) -> dict[str, object]:
    if not req.async_run:
        try:
            return _compute_cross_ml(db, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": _spawn_task(db, "cross_ml", lambda s: _compute_cross_ml(s, req))}


class ComboRequest(BaseModel):
    factor_keys: list[str] | None = Field(default=None, max_length=30)
    top_n_factors: int = Field(default=10, ge=3, le=30)
    symbols: list[str] | None = None
    max_stocks: int = Field(default=600, ge=50, le=5000)
    horizon: int = Field(default=20, ge=5, le=120)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    top_k: int = Field(default=20, ge=5, le=100)
    fee: float = Field(default=0.0003, ge=0.0, le=0.01)
    slippage: float = Field(default=0.0, ge=0.0, le=0.01)
    min_abs_ic: float = Field(default=0.02, ge=0.0, le=0.2)
    fundamental_cols: list[str] = Field(default_factory=list, max_length=12)
    train_frac: float | None = Field(default=None, ge=0.4, le=0.8)
    refresh: bool = Field(default=False)
    async_run: bool = Field(default=True)
    recent_periods: int = Field(default=12, ge=6, le=36)
    require_recent: bool = Field(default=True)


def _compute_combo(db: Session, req: ComboRequest) -> dict[str, object]:
    from mqt.research.factor_combo import run_combo

    symbols = universe_symbols(db, req.max_stocks, req.symbols)
    all_factors, _ = resolve_factors(db)
    fundamental_cols = _validate_fundamental_cols(req.fundamental_cols)
    factors, _excluded = _split_fundamental_factors(all_factors, fundamental_cols)
    cache: dict[str, object] = {}
    panel = get_cross_panel(
        db,
        symbols,
        factors,
        start=req.start,
        horizon=req.horizon,
        refresh=req.refresh,
        stats=cache,
        fundamental_cols=fundamental_cols,
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据")
    from mqt.research.factor_combo import _ic_report_on
    from mqt.research.factor_refine import annotate_recency, recency_gate, split_panel
    from mqt.research.learned_factors import attach_learned, list_learned

    learned = {r.key for r in list_learned(db)}
    recency_src = panel
    if req.train_frac is not None:
        recency_src, _test = split_panel(panel, req.train_frac)
        report = cross_sectional_ic_report(recency_src, factors, min_abs_ic=req.min_abs_ic)
    else:
        report = cross_sectional_ic_report(panel, factors, min_abs_ic=req.min_abs_ic)
    learned_keys: list[str] = []
    if req.factor_keys:
        available = {f.key for f in factors}
        formula_part = [k for k in req.factor_keys if k not in learned]
        learned_keys = [k for k in req.factor_keys if k in learned]
        missing = [k for k in formula_part if k not in available]
        if missing:
            raise ValueError(f"未知因子: {missing}")
        factor_keys = list(req.factor_keys)
    else:
        factor_keys = [r["factor"] for r in report[: req.top_n_factors]]
        learned_keys = [k for k in ("ml_gbm", "deep_lstm") if k in learned]
        factor_keys = factor_keys + [k for k in learned_keys if k not in factor_keys]
    if learned_keys:
        panel = attach_learned(db, panel, learned_keys)
        recency_src = attach_learned(db, recency_src, learned_keys)
        extra = _ic_report_on(recency_src, learned_keys)
        report = report + extra
    gate = recency_gate(
        recency_src,
        [str(r["factor"]) for r in report],
        threshold=req.min_abs_ic,
        recent_periods=req.recent_periods,
    )
    annotate_recency(report, gate)
    stale_dropped = [str(r["factor"]) for r in report if r.get("stale")]
    if req.require_recent:
        live = [r for r in report if not r.get("stale")]
        stale_set = set(stale_dropped)
        if req.factor_keys is None:
            learned_set = set(learned_keys)
            formula_live = [str(r["factor"]) for r in live if r["factor"] not in learned_set]
            factor_keys = formula_live[: req.top_n_factors]
            factor_keys.extend(k for k in learned_keys if k not in stale_set and k not in factor_keys)
        else:
            factor_keys = [k for k in factor_keys if k not in stale_set]
        report = live
    if len(factor_keys) < 3:
        raise ValueError("有效因子不足 3 个，先运行全量挖掘或降低 min_abs_ic / 放宽近期门禁")
    result = run_combo(
        panel,
        factor_keys,
        report,
        top_k=req.top_k,
        fee=req.fee,
        slippage=req.slippage,
        train_frac=req.train_frac,
    )
    result["factor_keys"] = factor_keys
    result["cache"] = cache
    result["start"] = req.start
    result["horizon"] = req.horizon
    result["top_k"] = req.top_k
    result["stale_dropped"] = stale_dropped
    result["require_recent"] = req.require_recent
    result["recent_periods"] = req.recent_periods
    return result


@router.post("/research/combo-backtest")
def combo_backtest(req: ComboRequest, db: Session = Depends(get_session)) -> dict[str, object]:
    if not req.async_run:
        try:
            return _compute_combo(db, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": _spawn_task(db, "combo", lambda s: _compute_combo(s, req))}


class RefineRequest(BaseModel):
    max_stocks: int = Field(default=600, ge=50, le=5000)
    horizon: int = Field(default=20, ge=5, le=120)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    min_abs_ic: float = Field(default=0.02, ge=0.0, le=0.2)
    corr_threshold: float = Field(default=0.7, ge=0.3, le=0.95)
    refresh: bool = Field(default=False)
    async_run: bool = Field(default=True)
    recent_periods: int = Field(default=12, ge=6, le=36)
    require_recent: bool = Field(default=True)

def _compute_refine(db: Session, req: RefineRequest) -> dict[str, object]:
    from mqt.research.factor_refine import refine_factors

    symbols = universe_symbols(db, req.max_stocks, None)
    all_factors, _ = resolve_factors(db)
    factors, _excluded = _split_fundamental_factors(all_factors, ())
    cache: dict[str, object] = {}
    panel = get_cross_panel(
        db,
        symbols,
        factors,
        start=req.start,
        horizon=req.horizon,
        refresh=req.refresh,
        stats=cache,
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据")
    result = refine_factors(
        panel,
        factors,
        min_abs_ic=req.min_abs_ic,
        corr_threshold=req.corr_threshold,
        recent_periods=req.recent_periods,
        require_recent=req.require_recent,
    )
    result["cache"] = cache
    result["start"] = req.start
    result["horizon"] = req.horizon
    return result


@router.post("/research/factor-refine")
def factor_refine(req: RefineRequest, db: Session = Depends(get_session)) -> dict[str, object]:
    if not req.async_run:
        try:
            return _compute_refine(db, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": _spawn_task(db, "refine", lambda s: _compute_refine(s, req))}


class OrthoRequest(BaseModel):
    factor_keys: list[str] = Field(min_length=1, max_length=30)
    risk_keys: list[str] = Field(default_factory=lambda: ["vol20"])
    max_stocks: int = Field(default=600, ge=50, le=5000)
    horizon: int = Field(default=20, ge=5, le=120)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    fundamental_cols: list[str] = Field(default_factory=list, max_length=12)
    refresh: bool = Field(default=False)
    async_run: bool = Field(default=True)


def _compute_ortho(db: Session, req: OrthoRequest) -> dict[str, object]:
    from mqt.research.factor_refine import orthogonalize_ic_report

    symbols = universe_symbols(db, req.max_stocks, None)
    all_factors, _ = resolve_factors(db)
    factors, _excluded = _split_fundamental_factors(all_factors, ())
    available = {f.key for f in factors}
    missing = [k for k in req.factor_keys if k not in available]
    if missing:
        raise ValueError(f"未知因子: {missing}")
    fundamental_cols = _validate_fundamental_cols(req.fundamental_cols)
    panel = get_cross_panel(
        db,
        symbols,
        factors,
        start=req.start,
        horizon=req.horizon,
        refresh=req.refresh,
        fundamental_cols=fundamental_cols,
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据")
    result = orthogonalize_ic_report(panel, req.factor_keys, req.risk_keys)
    result["start"] = req.start
    result["horizon"] = req.horizon
    return result


@router.post("/research/factor-ortho")
def factor_ortho(req: OrthoRequest, db: Session = Depends(get_session)) -> dict[str, object]:
    if not req.async_run:
        try:
            return _compute_ortho(db, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": _spawn_task(db, "ortho", lambda s: _compute_ortho(s, req))}


# 长样本（60 期）默认 regime 因子集（已验证样本外最优）：
# 牛市=动量/趋势，震荡熊市=低波动/流动性。
# 注：曾尝试统一四信号（牛市+价值 pb、熊市+龙虎榜反向 lhb_net_log），
# 样本外 -3.2% 反而更差（验证段全牛市，pb/lhb 稀释动量权重）——保留默认 12 因子。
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
    bull_keys: list[str] | None = Field(default=None, max_length=15)
    bear_keys: list[str] | None = Field(default=None, max_length=15)
    chop_keys: list[str] | None = Field(default=None, max_length=15)
    three_state: bool = Field(default=False)
    max_stocks: int = Field(default=5000, ge=50, le=5000)
    horizon: int = Field(default=20, ge=5, le=120)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    top_k: int = Field(default=30, ge=5, le=100)
    fee: float = Field(default=0.0003, ge=0.0, le=0.01)
    slippage: float = Field(default=0.0, ge=0.0, le=0.01)
    train_frac: float | None = Field(default=None, ge=0.4, le=0.8)
    refresh: bool = Field(default=False)
    async_run: bool = Field(default=True)


def _compute_regime_combo(db: Session, req: RegimeComboRequest) -> dict[str, object]:
    import pandas as pd

    from mqt.data.warehouse import get_bars
    from mqt.expressions.engine import FactorDef
    from mqt.research.factor_combo import combo_weights
    from mqt.research.regime_combo import (
        regime_combo,
        regime_combo3,
        regime_labels,
        regime_labels3,
    )

    symbols = universe_symbols(db, req.max_stocks, None)
    all_factors, _ = resolve_factors(db)
    # 震荡态含价值因子 pb → 面板带基本面列（pb 为内置因子，需启用其列）
    factors, _excluded = _split_fundamental_factors(all_factors, ("pb",))
    panel = get_cross_panel(
        db, symbols, factors, start=req.start, horizon=req.horizon,
        refresh=req.refresh, fundamental_cols=("pb",),
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据")
    panel = _merge_lhb_to_panel(db, panel, req.start)

    if req.train_frac is not None:
        from mqt.research.factor_refine import split_panel

        train, panel = split_panel(panel, req.train_frac)

    bull_keys = req.bull_keys or _DEFAULT_BULL_KEYS
    bear_keys = req.bear_keys or _DEFAULT_BEAR_KEYS
    chop_keys = req.chop_keys or _DEFAULT_CHOP_KEYS
    # lhb_net_log 是面板列而非内置因子：补伪 FactorDef 供 IC 报告引用
    extra_factors = [f for f in factors]
    if "lhb_net_log" in panel.columns:
        extra_factors.append(FactorDef(key="lhb_net_log", name="龙虎榜净买入", expression="lhb_net_log"))
    report = cross_sectional_ic_report(panel, extra_factors, min_abs_ic=0.0)
    bull_weights = combo_weights([r for r in report if r["factor"] in bull_keys])
    bear_weights = combo_weights([r for r in report if r["factor"] in bear_keys])
    if not bull_weights or not bear_weights:
        raise ValueError("IC 报告缺 regime 因子")

    bench_bars = get_bars(db, "000300", limit=5000)
    if not bench_bars:
        raise ValueError("仓库无沪深300 基准，请先刷新")
    bench_df = pd.DataFrame(bench_bars)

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
        )
    result["bull_keys"] = bull_keys
    result["bear_keys"] = bear_keys
    result["bull_weights"] = {k: round(v, 4) for k, v in bull_weights.items()}
    result["bear_weights"] = {k: round(v, 4) for k, v in bear_weights.items()}
    result["start"] = req.start
    result["horizon"] = req.horizon
    result["top_k"] = req.top_k
    if req.train_frac is not None:
        result["train_frac"] = req.train_frac
    return result


@router.post("/research/regime-combo")
def regime_combo_endpoint(
    req: RegimeComboRequest, db: Session = Depends(get_session)
) -> dict[str, object]:
    if not req.async_run:
        try:
            return _compute_regime_combo(db, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
    factor_keys: list[str] | None = Field(default=None, max_length=20)
    max_stocks: int = Field(default=5000, ge=50, le=5000)
    horizon: int = Field(default=LIVE_HORIZON, ge=5, le=120)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    top_k: int = Field(default=LIVE_TOP_K, ge=5, le=100)
    fee: float = Field(default=0.0003, ge=0.0, le=0.01)
    slippage: float = Field(default=0.0, ge=0.0, le=0.01)
    window: int = Field(default=12, ge=6, le=24)
    min_abs_ic: float = Field(default=0.03, ge=0.0, le=0.1)
    mode: Literal["ic", "icir"] = Field(default="ic")
    vote: bool = Field(default=False)
    train_frac: float | None = Field(default=0.6, ge=0.4, le=0.8)
    refresh: bool = Field(default=False)
    async_run: bool = Field(default=True)
    hold_months: int = Field(default=LIVE_HOLD_MONTHS, ge=1, le=6)
    market: Literal["A", "HK"] = Field(default="A")


def _index_section_returns(db: Session, panel, horizon: int) -> dict | None:
    """沪深300 在面板截面日的交易日前瞻收益，供超额对照。"""
    import pandas as pd

    from mqt.data.warehouse import get_bars
    from mqt.research.tradable import trading_day_forward

    bars = get_bars(db, "000300", limit=8000)
    if not bars:
        return None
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
    return out or None


def _compute_timing_combo(db: Session, req: TimingComboRequest) -> dict[str, object]:
    from mqt.research.factor_timing import factor_timing
    from mqt.research.learned_factors import attach_learned, list_learned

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
        db, symbols, factors, start=req.start, horizon=req.horizon,
        refresh=req.refresh, fundamental_cols=fund,
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据")
    if not hk:
        panel = _merge_lhb_to_panel(db, panel, req.start)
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
        hold_months=req.hold_months,
        stamp=0.0 if hk else 0.0005,
        neutralize=True,
        liquidity_col="liquidity" if "liquidity" in panel.columns else None,
        liquidity_floor=0.2 if "liquidity" in panel.columns else 0.0,
        index_fwd=_index_section_returns(db, panel, req.horizon),
    )
    result["factor_keys"] = factor_keys
    result["learned_keys"] = learned_keys
    result["start"] = req.start
    result["horizon"] = req.horizon
    result["window"] = req.window
    result["min_abs_ic"] = req.min_abs_ic
    result["mode"] = req.mode
    result["vote"] = req.vote
    result["hold_months"] = req.hold_months
    if req.train_frac is not None:
        result["train_frac"] = req.train_frac
    return result


@router.post("/research/timing-combo")
def timing_combo_endpoint(
    req: TimingComboRequest, db: Session = Depends(get_session)
) -> dict[str, object]:
    if not req.async_run:
        try:
            return _compute_timing_combo(db, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": _spawn_task(db, "timing", lambda s: _compute_timing_combo(s, req))}


class DeepFactorRequest(BaseModel):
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


@router.post("/research/deep-factor")
def deep_factor_endpoint(
    req: DeepFactorRequest, db: Session = Depends(get_session)
) -> dict[str, object]:
    if not req.async_run:
        try:
            return _compute_deep_factor(db, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": _spawn_task(db, "deep_factor", lambda s: _compute_deep_factor(s, req))}


class LhbIcRequest(BaseModel):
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
        db, symbols, factors, start=req.start, horizon=req.horizon, refresh=req.refresh
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据")
    lhb = lhb_monthly_factors(db, req.start)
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


@router.post("/research/lhb-ic")
def lhb_ic(req: LhbIcRequest, db: Session = Depends(get_session)) -> dict[str, object]:
    if not req.async_run:
        try:
            return _compute_lhb_ic(db, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": _spawn_task(db, "lhb_ic", lambda s: _compute_lhb_ic(s, req))}


@router.get("/research/task/{task_id}")
def mining_task(task_id: int, db: Session = Depends(get_session)) -> dict[str, object]:
    task = db.get(MiningTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"任务 {task_id} 不存在")
    return task.to_dict()
