"""因子注册中心：内置因子 + 用户自定义因子（DB）的统一视图。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from mqt.expressions.engine import BUILTIN_FACTORS, FactorDef, FactorParam


def user_factor_defs(db: Session) -> list[FactorDef]:
    from mqt.db.models import Factor

    rows = db.scalars(select(Factor).order_by(Factor.created_at.asc())).all()
    return [
        FactorDef(
            key=r.key,
            name=r.name,
            expression=r.expression,
            description=r.description,
            params=tuple(
                FactorParam(key=p["key"], default=p["default"], label=p.get("label"))
                for p in (r.params or [])
            ),
        )
        for r in rows
    ]


def all_factor_defs(db: Session) -> list[FactorDef]:
    return [*BUILTIN_FACTORS, *user_factor_defs(db)]
