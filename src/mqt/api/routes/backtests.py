"""回测端点：运行回测（自动补基准 K线）、保存记录、历史列表。"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.api.execution import run_heavy
from mqt.backtest.runner import count_runs, list_runs, run_backtest, save_run
from mqt.data.warehouse import get_bars
from mqt.db.session import get_request_session

logger = logging.getLogger(__name__)
router = APIRouter()


class BacktestRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=12)
    kind: str
    params: dict[str, Any] = Field(default_factory=dict)
    start: date | None = None
    end: date | None = None
    fee: float = 0.0003
    slippage: float = 0.0
    init_cash: float = 100_000.0
    benchmark: str | None = "000300"
    save: bool = True
    execution_constraints: bool = True


def _serialize(out: Any) -> dict[str, object]:
    payload = {
        "symbol": out.symbol,
        "kind": out.kind,
        "strategy_name": out.strategy_name,
        "params": out.params,
        "start": out.start.isoformat() if out.start else None,
        "end": out.end.isoformat() if out.end else None,
        "fee": out.fee,
        "slippage": out.slippage,
        "init_cash": out.init_cash,
        "benchmark": out.benchmark,
        "execution_constraints": out.execution_constraints,
        "metrics": out.metrics,
        "equity": out.equity,
        "benchmark_equity": out.benchmark_equity,
        "drawdown": out.drawdown,
        "monthly": out.monthly,
        "trades": out.trades,
    }
    return payload


def _run_and_save(db: Session, req: BacktestRequest) -> dict[str, object]:
    out = run_backtest(
        db,
        req.symbol,
        req.kind,
        req.params,
        start=req.start,
        end=req.end,
        fee=req.fee,
        slippage=req.slippage,
        init_cash=req.init_cash,
        benchmark=req.benchmark,
        execution_constraints=req.execution_constraints,
    )
    run_id: int | None = None
    if req.save:
        run_id = save_run(
            db,
            symbol=out.symbol,
            kind=out.kind,
            name=out.strategy_name,
            params={**out.params, "execution_constraints": out.execution_constraints},
            start=out.start,
            end=out.end,
            fee=out.fee,
            slippage=out.slippage,
            metrics=out.metrics,
        ).id
    payload = _serialize(out)
    payload["run_id"] = run_id
    return payload


@router.post("/backtests/run", response_model=response.BacktestResult, response_model_exclude_unset=True)
async def run(req: BacktestRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    try:
        return await run_heavy(_run_and_save, db, req)
    except KeyError as exc:
        # ValueError 由全局处理器统一转 400
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("回测失败")
        raise HTTPException(status_code=500, detail=f"回测失败: {exc}") from exc


@router.get("/backtests", response_model=response.BacktestsResponse, response_model_exclude_unset=True)
def history(
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_request_session),
) -> dict[str, object]:
    runs = list_runs(db, limit=limit, offset=offset)
    return {
        "count": len(runs),
        "total": count_runs(db),
        "limit": limit,
        "offset": offset,
        "runs": [r.to_dict() for r in runs],
    }


class ScanRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=12)
    kind: str
    n: int = Field(default=6, ge=2, le=10)
    fee: float = 0.0003
    start: date | None = None
    end: date | None = None


@router.post("/backtests/scan", response_model=response.ParamScanResult, response_model_exclude_unset=True)
async def param_scan(req: ScanRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    return await run_heavy(_scan, db, req)


def _scan(db: Session, req: ScanRequest) -> dict[str, object]:
    from mqt.backtest.scan import scan_params
    from mqt.data.fundamental import enrich_fundamental_columns
    from mqt.expressions.registry import all_factor_defs

    bars = get_bars(db, req.symbol, start=req.start, end=req.end)
    if not bars:
        raise HTTPException(status_code=404, detail=f"仓库无 {req.symbol}，请先刷新")
    import pandas as pd

    df = pd.DataFrame(bars)
    df = enrich_fundamental_columns(db, df, req.symbol)
    try:
        return scan_params(
            df,
            req.kind,
            n=req.n,
            fee=req.fee,
            factors=all_factor_defs(db),
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
