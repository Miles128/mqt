"""策略端点：内置策略（含参数模式）+ 自定义规则策略 CRUD。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.db.models import SavedStrategy
from mqt.db.session import get_request_session
from mqt.expressions.engine import validate_expression
from mqt.expressions.registry import all_factor_defs
from mqt.strategies import list_strategies

logger = logging.getLogger(__name__)
router = APIRouter()


def _user_strategies(db: Session) -> list[SavedStrategy]:
    return list(db.scalars(select(SavedStrategy).order_by(SavedStrategy.created_at.asc())).all())


class StrategyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    entry_expr: str = Field(min_length=1, max_length=1024)
    exit_expr: str = Field(min_length=1, max_length=1024)
    description: str = ""


@router.get("/strategies", response_model=response.StrategiesResponse, response_model_exclude_unset=True)
def strategies(db: Session = Depends(get_request_session)) -> dict[str, object]:
    builtin = [s.to_dict() for s in list_strategies()]
    user = [s.to_dict() for s in _user_strategies(db)]
    return {
        "builtin_count": len(builtin),
        "user_count": len(user),
        "builtin": builtin,
        "user": user,
    }


@router.post("/strategies", status_code=201, response_model=response.SavedStrategyInfo, response_model_exclude_unset=True)
def create_strategy(req: StrategyCreate, db: Session = Depends(get_request_session)) -> dict[str, object]:
    existing = {s.name for s in _user_strategies(db)}
    if req.name in existing:
        raise HTTPException(status_code=409, detail=f"策略名 {req.name} 已存在")
    factors = all_factor_defs(db)
    for field_name, expr in (("入场条件", req.entry_expr), ("离场条件", req.exit_expr)):
        error = validate_expression(expr, factors)
        if error:
            raise HTTPException(status_code=400, detail=f"{field_name}校验失败: {error}")
    row = SavedStrategy(
        name=req.name,
        entry_expr=req.entry_expr,
        exit_expr=req.exit_expr,
        description=req.description,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row.to_dict()


@router.delete("/strategies/{strategy_id}", status_code=204)
def delete_strategy(strategy_id: int, db: Session = Depends(get_request_session)) -> None:
    db.execute(delete(SavedStrategy).where(SavedStrategy.id == strategy_id))
    db.commit()
