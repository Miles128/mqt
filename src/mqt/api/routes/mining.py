"""截面挖掘端点：截面 IC/ML、ICIR 组合、因子精炼与正交化。

长计算任务化：async_run=True（默认）提交后台任务，前端轮询
GET /research/task/{id} 取结果；async_run=False 走同步路径（测试/小样本）。
信号类端点（regime/择时/深度因子/龙虎榜）见 mining_signals.py。
"""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.api.execution import run_heavy
from mqt.api.routes.mining_common import (  # noqa: F401  共享符号（供兼容引用）
    _save_learned,
    _spawn_task,
    _split_fundamental_factors,
    _validate_fundamental_cols,
)
from mqt.api.routes.mining_common import router as _common_router
from mqt.api.routes.mining_signals import router as _signals_router
from mqt.config import DATA_START
from mqt.db.session import get_request_session
from mqt.research.costs import IMPACT_K
from mqt.research.cross_section import (
    cross_sectional_ic_report,
    cross_sectional_ml,
)
from mqt.research.factor_service import (
    get_cross_panel,
    resolve_factors,
    universe_symbols,
)

logger = logging.getLogger(__name__)

router = APIRouter()
router.include_router(_common_router)
router.include_router(_signals_router)




class CrossIcRequest(BaseModel):
    freq: Literal["D", "W", "M"] = Field(default="M", description="截面频率：D=日频/W=周频/M=月频")
    symbols: list[str] | None = None
    max_stocks: int = Field(default=600, ge=50, le=5000)
    horizon: int = Field(
        default=20, ge=1, le=120,
        description="预测跨度（交易日）。日频建议 1、周频 5、月频 20；与 freq 不一致时收益会重叠",
    )
    min_abs_ic: float = Field(default=0.02, ge=0.0, le=0.2)
    workers: int = Field(default=1, ge=1, le=16)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    refresh: bool = Field(default=False, description="强制全量重算并更新缓存")
    fundamental_cols: list[str] = Field(default_factory=list, max_length=12)
    async_run: bool = Field(default=True, description="后台任务化；False 为同步阻塞")
    recent_periods: int = Field(default=12, ge=6, le=36)
    market: Literal["A", "HK"] = Field(default="A")


class CrossMlRequest(BaseModel):
    freq: Literal["D", "W", "M"] = Field(default="M", description="截面频率：D=日频/W=周频/M=月频")
    features: list[str] = Field(min_length=3, max_length=30)
    symbols: list[str] | None = None
    max_stocks: int = Field(default=600, ge=50, le=5000)
    horizon: int = Field(default=20, ge=1, le=120)
    top_k: int = Field(default=20, ge=5, le=100)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    refresh: bool = Field(default=False, description="强制全量重算并更新缓存")
    fundamental_cols: list[str] = Field(default_factory=list, max_length=12)
    async_run: bool = Field(default=True, description="后台任务化；False 为同步阻塞")
    save: bool = Field(default=True, description="保存测试段得分与模型权重")
    key: str = Field(default="ml_gbm", min_length=1, max_length=64)
    market: Literal["A", "HK"] = Field(default="A")


def _compute_cross_ic(db: Session, req: CrossIcRequest) -> dict[str, object]:
    from mqt.api.routes.mining_signals import _merge_lhb_to_panel
    from mqt.expressions.engine import FactorDef

    symbols = universe_symbols(db, req.max_stocks, req.symbols, market=req.market)
    all_factors, _ = resolve_factors(db)
    fundamental_cols = _validate_fundamental_cols(req.fundamental_cols)
    # 挖掘池扩展：自动补 total_mv（激活 market_cap = log(total_mv)，否则恒为 None 死因子）
    if "total_mv" not in fundamental_cols:
        fundamental_cols = _validate_fundamental_cols([*fundamental_cols, "total_mv"])
    factors, excluded = _split_fundamental_factors(all_factors, fundamental_cols)
    cache: dict[str, object] = {}
    panel = get_cross_panel(
        db,
        symbols,
        factors,
        start=req.start,
        horizon=req.horizon,
        workers=req.workers,
        refresh=req.refresh, freq=req.freq,
        stats=cache,
        fundamental_cols=fundamental_cols,
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据")
    # 挖掘池扩展：merge 龙虎榜周期因子（左连接，非破坏性；无数据时原样返回）
    panel = _merge_lhb_to_panel(db, panel, req.start, freq=req.freq)
    for _key, _name in (("lhb_net_log", "龙虎榜净买入"), ("lhb_count", "龙虎榜上榜次数")):
        if _key in panel.columns and all(f.key != _key for f in factors):
            factors.append(FactorDef(key=_key, name=_name, expression=_key))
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
        "freq": req.freq,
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
        refresh=req.refresh, freq=req.freq,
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


@router.post("/research/cross-ic", response_model=response.TaskStarted | response.CrossIcResult, response_model_exclude_unset=True)
async def cross_ic(req: CrossIcRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    if not req.async_run:
        return await run_heavy(_compute_cross_ic, db, req)
    # 后台线程不能创建 forkserver 进程池（macOS 会挂起）：任务模式强制串行；
    # 串行全市场 ~2-3 分钟，可接受。
    task_req = req.model_copy(update={"workers": 1})
    return {"task_id": _spawn_task(db, "cross_ic", lambda s: _compute_cross_ic(s, task_req))}


@router.post("/research/cross-ml", response_model=response.TaskStarted | response.CrossMlResult, response_model_exclude_unset=True)
async def cross_ml(req: CrossMlRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    if not req.async_run:
        return await run_heavy(_compute_cross_ml, db, req)
    return {"task_id": _spawn_task(db, "cross_ml", lambda s: _compute_cross_ml(s, req))}


class ComboRequest(BaseModel):
    freq: Literal["D", "W", "M"] = Field(default="M", description="截面频率：D=日频/W=周频/M=月频")
    factor_keys: list[str] | None = Field(default=None, max_length=30)
    top_n_factors: int = Field(default=10, ge=3, le=30)
    symbols: list[str] | None = None
    max_stocks: int = Field(default=600, ge=50, le=5000)
    horizon: int = Field(default=20, ge=1, le=120)
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")
    top_k: int = Field(default=20, ge=5, le=100)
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
    min_abs_ic: float = Field(default=0.02, ge=0.0, le=0.2)
    fundamental_cols: list[str] = Field(default_factory=list, max_length=12)
    train_frac: float | None = Field(default=None, ge=0.4, le=0.8)
    refresh: bool = Field(default=False)
    async_run: bool = Field(default=True)
    recent_periods: int = Field(default=12, ge=6, le=36)
    require_recent: bool = Field(default=True)


def _compute_combo(db: Session, req: ComboRequest) -> dict[str, object]:
    from mqt.research.factor_combo import run_combo
    from mqt.research.kernels import periods_per_year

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
        refresh=req.refresh, freq=req.freq,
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
        periods_per_year=periods_per_year(req.freq),
        account_size=req.account_size,
        impact_k=req.impact_k,
        max_adv_pct=req.max_adv_pct,
    )
    result["factor_keys"] = factor_keys
    result["cache"] = cache
    result["start"] = req.start
    result["horizon"] = req.horizon
    result["freq"] = req.freq
    result["top_k"] = req.top_k
    result["stale_dropped"] = stale_dropped
    result["require_recent"] = req.require_recent
    result["recent_periods"] = req.recent_periods
    return result


@router.post("/research/combo-backtest", response_model=response.TaskStarted | response.ComboResult, response_model_exclude_unset=True)
async def combo_backtest(req: ComboRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    if not req.async_run:
        return await run_heavy(_compute_combo, db, req)
    return {"task_id": _spawn_task(db, "combo", lambda s: _compute_combo(s, req))}


class RefineRequest(BaseModel):
    freq: Literal["D", "W", "M"] = Field(default="M", description="截面频率：D=日频/W=周频/M=月频")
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
        refresh=req.refresh, freq=req.freq,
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


@router.post("/research/factor-refine", response_model=response.TaskStarted | response.RefineResult, response_model_exclude_unset=True)
async def factor_refine(req: RefineRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    if not req.async_run:
        return await run_heavy(_compute_refine, db, req)
    return {"task_id": _spawn_task(db, "refine", lambda s: _compute_refine(s, req))}


class OrthoRequest(BaseModel):
    freq: Literal["D", "W", "M"] = Field(default="M", description="截面频率：D=日频/W=周频/M=月频")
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
        refresh=req.refresh, freq=req.freq,
        fundamental_cols=fundamental_cols,
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据")
    result = orthogonalize_ic_report(panel, req.factor_keys, req.risk_keys)
    result["start"] = req.start
    result["horizon"] = req.horizon
    return result


@router.post("/research/factor-ortho", response_model=response.TaskStarted | response.OrthoResult, response_model_exclude_unset=True)
async def factor_ortho(req: OrthoRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    if not req.async_run:
        return await run_heavy(_compute_ortho, db, req)
    return {"task_id": _spawn_task(db, "ortho", lambda s: _compute_ortho(s, req))}


# 长样本（60 期）默认 regime 因子集（已验证样本外最优）：
# 牛市=动量/趋势，震荡熊市=低波动/流动性。
# 注：曾尝试统一四信号（牛市+价值 pb、熊市+龙虎榜反向 lhb_net_log），
# 样本外 -3.2% 反而更差（验证段全牛市，pb/lhb 稀释动量权重）——保留默认 12 因子。
