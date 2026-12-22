"""Metron 模型选择 / 闭环验证端点。

Metron 在独立 venv 里运行（见 metron_bridge），这里只负责取面板、提交研究任务与结果编排。
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.api.execution import run_heavy
from mqt.api.routes.mining_common import _spawn_task
from mqt.config import DATA_START
from mqt.db.session import get_request_session

logger = logging.getLogger(__name__)
router = APIRouter()


class MetronRequest(BaseModel):
    factors: list[str] = Field(
        default_factory=lambda: ["mom", "reversal"],
        min_length=1,
        max_length=30,
        description="参与模型选择的因子/列（因子库 key）",
    )
    expressions: list[str] = Field(
        default_factory=list,
        max_length=10,
        description="可选：额外表达式特征（按当前因子列求值）",
    )
    max_stocks: int = Field(default=300, ge=50, le=5000)
    start: str = Field(default="20220101", pattern=r"^\d{8}$")
    horizon: int = Field(default=20, ge=1, le=120)
    freq: Literal["D", "W", "M"] = "M"
    workers: int = Field(default=1, ge=1, le=16)
    refresh: bool = False
    name: str = Field(default="mqt_metron", min_length=1, max_length=64)
    max_trials: int = Field(default=20, ge=1, le=200)
    train_min: int = Field(default=18, ge=6, le=120)
    val_size: int = Field(default=6, ge=1, le=60)
    test_size: int = Field(default=6, ge=1, le=60)
    closed_loop: bool = False
    allow_gated: bool = False
    async_run: bool = True


def _compute_metron(db: Session, req: MetronRequest) -> dict[str, object]:
    import pandas as pd

    from mqt.research.expr_to_metron import eval_expressions
    from mqt.research.factor_service import get_cross_panel, resolve_factors, universe_symbols
    from mqt.research.metron_bridge import run_metron
    from mqt.research.metron_closed_loop import closed_loop

    factors, missing = resolve_factors(db, req.factors)
    if missing:
        raise ValueError(f"未知因子: {missing}")
    symbols = universe_symbols(db, req.max_stocks, None, market="A")
    panel = get_cross_panel(
        db,
        symbols,
        factors,
        start=req.start or DATA_START,
        horizon=req.horizon,
        workers=req.workers,
        refresh=req.refresh,
        freq=req.freq,
    )
    if panel is None or panel.empty:
        raise ValueError("面板为空：请先下载全市场日线数据，或调整因子/起始日期")
    features = [f.key for f in factors]
    if req.expressions:
        before = set(panel.columns)
        pieces: list[pd.DataFrame] = []
        for _sym, group in panel.groupby("symbol", sort=False):
            group = group.sort_values("date")
            pieces.append(eval_expressions(group, req.expressions, drop_invalid=False))
        panel = pd.concat(pieces, ignore_index=True)
        features.extend([c for c in panel.columns if c not in before])
    kwargs: dict[str, Any] = dict(
        name=req.name,
        features=features,
        max_trials=req.max_trials,
        train_min=req.train_min,
        val_size=req.val_size,
        test_size=req.test_size,
    )
    if req.closed_loop:
        out = closed_loop(panel, allow_gated=req.allow_gated, **kwargs)
        metron_out = out.get("metron") or {}
        metron_result = metron_out.get("result") or {}
        loop_meta: dict[str, object] = {
            "closed_loop": True,
            "loop_status": str(out.get("status") or ""),
            "loop_reason": str(out.get("reason") or ""),
            "gate_reasons": list(out.get("gate_reasons") or []),
            "feedback": out.get("feedback"),
        }
    else:
        metron_out = run_metron(panel, **kwargs)
        metron_result = metron_out.get("result") or {}
        loop_meta = {}
    summary = metron_out.get("summary") or {}
    guard = summary.get("guard") or metron_result.get("guard") or {}
    family = str(
        summary.get("family")
        or metron_result.get("selected_family")
        or metron_result.get("family")
        or ""
    )
    params = summary.get("params") or metron_result.get("selected_params") or {}
    return {
        "name": req.name,
        "status": str(summary.get("status") or ""),
        "family": family,
        "params": dict(params) if isinstance(params, dict) else {},
        "rmse": summary.get("rmse"),
        "baseline_rmse": summary.get("baseline_rmse"),
        "beats_baseline": summary.get("beats_baseline"),
        "guard": dict(guard) if isinstance(guard, dict) else {},
        "summary": dict(summary) if isinstance(summary, dict) else {},
        "report_md": str(metron_out.get("report_md") or ""),
        "symbols": len(symbols),
        "start": req.start,
        "horizon": req.horizon,
        **loop_meta,
    }


@router.post(
    "/research/metron",
    response_model=response.TaskStarted | response.MetronResult,
    response_model_exclude_unset=True,
)
async def research_metron(
    req: MetronRequest, db: Session = Depends(get_request_session)
) -> dict[str, object]:
    if not req.async_run:
        return await run_heavy(_compute_metron, db, req)
    # 后台线程不能安全使用 forkserver 进程池；任务模式强制串行取面板。
    task_req = req.model_copy(update={"workers": 1})
    return {"task_id": _spawn_task(db, "metron", lambda s: _compute_metron(s, task_req))}
