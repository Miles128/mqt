"""全市场挖掘端点：截面 IC（因子挖掘）+ 截面 ML。

长计算任务化：async_run=True（默认）提交后台任务，前端轮询
GET /research/task/{id} 取结果；async_run=False 走同步路径（测试/小样本）。
"""

from __future__ import annotations

import logging
import threading

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlalchemy.orm import Session

from mqt.db.models import MiningTask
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

logger = logging.getLogger(__name__)
router = APIRouter()


class CrossIcRequest(BaseModel):
    symbols: list[str] | None = None
    max_stocks: int = Field(default=600, ge=50, le=5000)
    horizon: int = Field(default=20, ge=5, le=120)
    min_abs_ic: float = Field(default=0.02, ge=0.0, le=0.2)
    workers: int = Field(default=1, ge=1, le=16)
    start: str = Field(default="20230101", pattern=r"^\d{8}$")
    refresh: bool = Field(default=False, description="强制全量重算并更新缓存")
    fundamental_cols: list[str] = Field(default_factory=list, max_length=12)
    async_run: bool = Field(default=True, description="后台任务化；False 为同步阻塞")


class CrossMlRequest(BaseModel):
    features: list[str] = Field(min_length=3, max_length=30)
    symbols: list[str] | None = None
    max_stocks: int = Field(default=600, ge=50, le=5000)
    horizon: int = Field(default=20, ge=5, le=120)
    top_k: int = Field(default=20, ge=5, le=100)
    start: str = Field(default="20230101", pattern=r"^\d{8}$")
    refresh: bool = Field(default=False, description="强制全量重算并更新缓存")
    fundamental_cols: list[str] = Field(default_factory=list, max_length=12)
    async_run: bool = Field(default=True, description="后台任务化；False 为同步阻塞")


def _validate_fundamental_cols(cols: list[str]) -> tuple[str, ...]:
    from mqt.data.fundamental import FINANCIAL_COLUMNS, VALUATION_COLUMNS

    allowed = set(VALUATION_COLUMNS) | set(FINANCIAL_COLUMNS)
    unknown = [c for c in cols if c not in allowed]
    if unknown:
        raise ValueError(f"未知基本面列: {unknown}（可用: {sorted(allowed)}）")
    return tuple(cols)


def _compute_cross_ic(db: Session, req: CrossIcRequest) -> dict[str, object]:
    symbols = universe_symbols(db, req.max_stocks, req.symbols)
    factors, _ = resolve_factors(db)
    fundamental_cols = _validate_fundamental_cols(req.fundamental_cols)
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
    report = cross_sectional_ic_report(panel, factors, min_abs_ic=req.min_abs_ic)
    return {
        "symbols": len(symbols),
        "horizon": req.horizon,
        "start": req.start,
        "rows": len(panel),
        "screened": len(report),
        "ranking": report,
        "cache": cache,
    }


def _compute_cross_ml(db: Session, req: CrossMlRequest) -> dict[str, object]:
    symbols = universe_symbols(db, req.max_stocks, req.symbols)
    features, missing = resolve_factors(db, req.features)
    if missing:
        raise ValueError(f"未知因子: {missing}")
    fundamental_cols = _validate_fundamental_cols(req.fundamental_cols)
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
    result = cross_sectional_ml(panel, req.features, top_k=req.top_k)
    result["symbols"] = len(symbols)
    result["horizon"] = req.horizon
    result["start"] = req.start
    result["cache"] = cache
    return result


def _reap_stale_tasks(db: Session) -> None:
    """回收进程中断残留的 pending/running 挖掘任务。"""
    db.execute(
        update(MiningTask)
        .where(MiningTask.status.in_(["pending", "running"]))
        .values(status="failed", message="进程中断，任务已回收")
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
    return {"task_id": _spawn_task(db, "cross_ic", lambda s: _compute_cross_ic(s, req))}


@router.post("/research/cross-ml")
def cross_ml(req: CrossMlRequest, db: Session = Depends(get_session)) -> dict[str, object]:
    if not req.async_run:
        try:
            return _compute_cross_ml(db, req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": _spawn_task(db, "cross_ml", lambda s: _compute_cross_ml(s, req))}


@router.get("/research/task/{task_id}")
def mining_task(task_id: int, db: Session = Depends(get_session)) -> dict[str, object]:
    task = db.get(MiningTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"任务 {task_id} 不存在")
    return task.to_dict()
