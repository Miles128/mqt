"""研究端点：因子 IC / 因子发现 / 简易 ML 训练。"""

from __future__ import annotations

import logging

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.api.execution import run_heavy
from mqt.api.overview import build_overview
from mqt.db.models import MlModel, MlPrediction
from mqt.db.session import get_request_session
from mqt.expressions.engine import FactorDef
from mqt.expressions.registry import all_factor_defs
from mqt.research.discovery import discover_factors
from mqt.research.factor_analysis import analyze_factor
from mqt.research.factor_service import get_symbol_panel
from mqt.research.simple_ml import train_ml

logger = logging.getLogger(__name__)
router = APIRouter()


def _all_factors(db: Session) -> list[FactorDef]:
    return all_factor_defs(db)


def _bars_df(db: Session, symbol: str) -> pd.DataFrame:
    """单股面板（qfq bars + 估值/财务列）。"""
    df = get_symbol_panel(db, symbol)
    if df.empty:
        raise HTTPException(status_code=404, detail=f"仓库无 {symbol}，请先刷新")
    return df


class IcRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=12)
    expression: str = Field(min_length=1, max_length=1024)
    horizon: int = Field(default=5, ge=1, le=120)


class DiscoverRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=12)
    horizon: int = Field(default=5, ge=1, le=120)
    top_n: int = Field(default=20, ge=1, le=50)


class MlTrainRequest(BaseModel):
    symbol: str = Field(min_length=1, max_length=12)
    name: str = Field(default="", max_length=64)
    horizon: int = Field(default=5, ge=1, le=60)
    features: list[str] | None = None


@router.get("/research/overview", response_model=response.ResearchOverview, response_model_exclude_unset=True)
async def research_overview(db: Session = Depends(get_request_session)) -> dict[str, object]:
    """AI 研究简报：只读聚合最近一次落库研究，供结果页直接呈现。"""
    return await run_heavy(lambda: build_overview(db).model_dump(exclude_unset=True))


@router.post("/research/factor-ic", response_model=response.IcReport, response_model_exclude_unset=True)
async def factor_ic(req: IcRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    return await run_heavy(_factor_ic, db, req)


def _factor_ic(db: Session, req: IcRequest) -> dict[str, object]:
    df = _bars_df(db, req.symbol)
    report = analyze_factor(
        df,
        FactorDef(key="_ic", name="IC 分析", expression=req.expression),
        horizon=req.horizon,
        factors=_all_factors(db),
    )
    payload = report.to_dict()
    payload["expression"] = req.expression
    payload["symbol"] = req.symbol
    return payload


@router.post("/research/discover", response_model=response.DiscoveryResponse, response_model_exclude_unset=True)
async def discover(req: DiscoverRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    return await run_heavy(_discover, db, req)


def _discover(db: Session, req: DiscoverRequest) -> dict[str, object]:
    df = _bars_df(db, req.symbol)
    rows = discover_factors(
        df,
        horizon=req.horizon,
        top_n=req.top_n,
        factors=_all_factors(db),
    )
    return {"symbol": req.symbol, "horizon": req.horizon, "candidates": [r.to_dict() for r in rows]}


@router.post("/research/ml-train", response_model=response.MlReport, response_model_exclude_unset=True)
async def ml_train(req: MlTrainRequest, db: Session = Depends(get_request_session)) -> dict[str, object]:
    return await run_heavy(_ml_train, db, req)


def _ml_train(db: Session, req: MlTrainRequest) -> dict[str, object]:
    df = _bars_df(db, req.symbol)
    report = train_ml(
        df,
        features=req.features,
        horizon=req.horizon,
        factors=_all_factors(db),
    )
    metrics = {
        "test_ic": report.test_ic,
        "lasso_test_ic": report.lasso_test_ic,
        "test_ic_ir": report.test_ic_ir,
        "beats_baseline": report.beats_baseline,
        "quantile_spread": report.quantile_spread,
        "top_quantile_return": report.top_quantile_return,
        "bottom_quantile_return": report.bottom_quantile_return,
    }
    model = MlModel(
        name=req.name or f"{req.symbol} H{req.horizon}",
        symbol=req.symbol,
        horizon=req.horizon,
        features=report.features,
        metrics=metrics,
    )
    db.add(model)
    db.flush()
    dates = pd.to_datetime(df["date"])
    pred_map = {row["time"]: row["value"] for row in report.predictions}
    predictions = [
        MlPrediction(
            model_id=model.id,
            symbol=req.symbol,
            date=day,
            pred=pred_map.get(day.strftime("%Y-%m-%d")),
        )
        for day in dates
        if day.strftime("%Y-%m-%d") in pred_map
    ]
    db.add_all(predictions)
    db.commit()
    payload = report.to_dict()
    payload["model_id"] = model.id
    return payload


@router.get("/research/ml-models", response_model=response.MlModelsResponse, response_model_exclude_unset=True)
def ml_models(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_request_session),
) -> dict[str, object]:
    total = int(db.scalar(select(func.count()).select_from(MlModel)) or 0)
    rows = db.scalars(
        select(MlModel).order_by(MlModel.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return {
        "count": len(rows), "total": total, "limit": limit, "offset": offset,
        "models": [r.to_dict() for r in rows],
    }


@router.delete("/research/ml-models/{model_id}", status_code=204)
def delete_ml_model(model_id: int, db: Session = Depends(get_request_session)) -> None:
    db.execute(delete(MlPrediction).where(MlPrediction.model_id == model_id))
    db.execute(delete(MlModel).where(MlModel.id == model_id))
    db.commit()


@router.get("/research/learned-factors", response_model=response.LearnedFactorsResponse, response_model_exclude_unset=True)
def learned_factors(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_request_session),
) -> dict[str, object]:
    from mqt.research.learned_factors import learned_to_dict, list_learned

    rows = list_learned(db)
    page = rows[offset : offset + limit]
    return {
        "count": len(page), "total": len(rows), "limit": limit, "offset": offset,
        "factors": [learned_to_dict(db, r) for r in page],
    }


@router.delete("/research/learned-factors/{factor_id}", status_code=204)
def delete_learned_factor(factor_id: int, db: Session = Depends(get_request_session)) -> None:
    from mqt.research.learned_factors import delete_learned

    delete_learned(db, factor_id)
