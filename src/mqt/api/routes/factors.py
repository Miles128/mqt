"""因子库端点：内置+自定义因子 CRUD、表达式校验与预览。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.api.execution import run_heavy
from mqt.db.models import Factor
from mqt.db.session import get_request_session
from mqt.expressions.engine import (
    FACTOR_NAME_RE,
    FactorDef,
    FactorParam,
    eval_factor,
    parse_param_decl,
    validate_expression,
)
from mqt.expressions.registry import all_factor_defs, user_factor_defs

logger = logging.getLogger(__name__)
router = APIRouter()


def _user_factors(db: Session) -> list[FactorDef]:
    return user_factor_defs(db)


def _all_factors(db: Session) -> list[FactorDef]:
    return all_factor_defs(db)


class FactorCreate(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=64)
    expression: str = Field(min_length=1, max_length=1024)
    description: str = ""
    params_decl: str = ""


class FactorPreview(BaseModel):
    symbol: str = Field(min_length=1, max_length=12)
    expression: str = Field(min_length=1, max_length=1024)


@router.get("/factors", response_model=response.FactorsResponse, response_model_exclude_unset=True)
def factors(
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_request_session),
) -> dict[str, object]:
    rows = _all_factors(db)
    page = rows[offset : offset + limit]
    return {
        "count": len(page),
        "total": len(rows),
        "limit": limit,
        "offset": offset,
        "factors": [f.to_dict() for f in page],
    }


@router.post("/factors", status_code=201, response_model=response.FactorInfo, response_model_exclude_unset=True)
def create_factor(req: FactorCreate, db: Session = Depends(get_request_session)) -> dict[str, object]:
    if not FACTOR_NAME_RE.match(req.key):
        raise HTTPException(status_code=400, detail="因子名须为字母/下划线开头，仅含字母数字下划线")
    existing_keys = {f.key for f in _all_factors(db)}
    if req.key in existing_keys:
        raise HTTPException(status_code=409, detail=f"因子名 {req.key} 已存在")
    params: list[FactorParam] = []
    if req.params_decl.strip():
        try:
            params = parse_param_decl(req.params_decl)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    expr = req.expression
    if params:
        try:
            expr = req.expression.format(**{p.key: str(p.default) for p in params})
        except KeyError as exc:
            raise HTTPException(
                status_code=400, detail=f"表达式缺少占位符 {{{exc.args[0]}}}"
            ) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"参数模板渲染失败: {exc}") from exc
    error = validate_expression(expr, _all_factors(db))
    if error:
        raise HTTPException(status_code=400, detail=f"表达式校验失败: {error}")
    row = Factor(
        key=req.key,
        name=req.name,
        expression=expr,
        description=req.description,
        params=[p.to_dict() for p in params],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row.to_dict()


@router.delete("/factors/{factor_id}", status_code=204)
def delete_factor(factor_id: int, db: Session = Depends(get_request_session)) -> None:
    db.execute(delete(Factor).where(Factor.id == factor_id))
    db.commit()


@router.post("/factors/preview", response_model=response.FactorPreviewResult, response_model_exclude_unset=True)
async def preview_factor(req: FactorPreview, db: Session = Depends(get_request_session)) -> dict[str, object]:
    return await run_heavy(_preview_factor, db, req)


def _preview_factor(db: Session, req: FactorPreview) -> dict[str, object]:
    from mqt.data.warehouse import get_bars

    bars = get_bars(db, req.symbol, limit=300)
    if not bars:
        raise HTTPException(status_code=404, detail=f"仓库无 {req.symbol}，请先刷新")
    import pandas as pd

    df = pd.DataFrame(bars)
    df["date"] = pd.to_datetime(df["date"])
    factors = all_factor_defs(db)
    try:
        series = eval_factor(
            df.set_index("date"),
            FactorDef(key="_preview", name="preview", expression=req.expression),
            factors,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"表达式校验失败: {exc}") from exc
    values = series.dropna().tail(10)
    return {
        "valid": True,
        "current": round(float(series.iloc[-1]), 6) if series.iloc[-1] == series.iloc[-1] else None,
        "series": [
            {"time": ts.strftime("%Y-%m-%d"), "value": round(float(v), 6)}
            for ts, v in values.items()
        ],
    }
