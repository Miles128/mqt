"""学习因子持久化：截面得分长表 + 模型权重 BLOB。"""

from __future__ import annotations

import io
import pickle
from datetime import date, datetime
from typing import Any

import pandas as pd
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from mqt.db.models import LearnedFactor, LearnedFactorValue


def dump_sklearn(model: Any) -> bytes:
    return pickle.dumps(model, protocol=5)


def load_sklearn(blob: bytes) -> Any:
    return pickle.loads(blob)  # noqa: S301  本地工作台自有权重


def dump_torch(model: Any) -> bytes:
    import torch

    payload = {
        "state_dict": model.state_dict(),
        "n_features": int(model.lstm.input_size),
        "hidden": int(model.lstm.hidden_size),
    }
    buf = io.BytesIO()
    torch.save(payload, buf)
    return buf.getvalue()


def load_torch_net(blob: bytes, n_features: int | None = None, hidden: int | None = None):
    import torch

    from mqt.research.deep_factor import _DeepFactorNet

    payload = torch.load(io.BytesIO(blob), map_location="cpu", weights_only=True)
    n_features = int(n_features if n_features is not None else payload["n_features"])
    hidden = int(hidden if hidden is not None else payload["hidden"])
    net = _DeepFactorNet(n_features, hidden=hidden)
    net.load_state_dict(payload["state_dict"])
    net.eval()
    return net


def upsert_learned_factor(
    db: Session,
    *,
    key: str,
    name: str,
    kind: str,
    features: list[str],
    hyperparams: dict[str, object],
    metrics: dict[str, object],
    model: Any,
    scores: list[dict[str, object]],
    weights_format: str | None = None,
) -> LearnedFactor:
    if kind == "deep_lstm" or weights_format == "torch":
        blob = dump_torch(model)
        fmt = "torch"
    else:
        blob = dump_sklearn(model)
        fmt = "sklearn"

    row = db.scalars(select(LearnedFactor).where(LearnedFactor.key == key)).first()
    if row is None:
        row = LearnedFactor(key=key)
        db.add(row)
    row.name = name
    row.kind = kind
    row.features = features
    row.hyperparams = hyperparams
    row.metrics = metrics
    row.weights_blob = blob
    row.weights_format = fmt
    db.flush()

    db.execute(delete(LearnedFactorValue).where(LearnedFactorValue.factor_id == row.id))
    values = [
        LearnedFactorValue(
            factor_id=row.id,
            symbol=str(item["symbol"]),
            date=_as_date(item["date"]),
            value=float(item["value"]),
        )
        for item in scores
    ]
    db.add_all(values)
    db.commit()
    db.refresh(row)
    row.n_values = len(values)  # type: ignore[attr-defined]
    return row


def list_learned(db: Session) -> list[LearnedFactor]:
    return list(db.scalars(select(LearnedFactor).order_by(LearnedFactor.created_at.desc())))


def learned_to_dict(db: Session, row: LearnedFactor) -> dict[str, object]:
    from sqlalchemy import func

    n = db.scalar(
        select(func.count()).where(LearnedFactorValue.factor_id == row.id)
    )
    payload = row.to_dict()
    payload["n_values"] = int(n or 0)
    return payload


def list_scores(db: Session, key: str) -> list[dict[str, object]]:
    factor = db.scalars(select(LearnedFactor).where(LearnedFactor.key == key)).first()
    if factor is None:
        return []
    rows = db.scalars(
        select(LearnedFactorValue).where(LearnedFactorValue.factor_id == factor.id)
    ).all()
    return [
        {"symbol": r.symbol, "date": r.date.isoformat(), "value": r.value}
        for r in rows
    ]


def delete_learned(db: Session, factor_id: int) -> None:
    db.execute(delete(LearnedFactorValue).where(LearnedFactorValue.factor_id == factor_id))
    db.execute(delete(LearnedFactor).where(LearnedFactor.id == factor_id))
    db.commit()


def attach_learned(db: Session, panel: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """把学习因子列 merge 到截面面板（date 为 YYYY-MM-DD 字符串）。"""
    out = panel.copy()
    out["date"] = out["date"].astype(str).str.slice(0, 10)
    for key in keys:
        scored = scores_frame(db, key)
        if scored.empty:
            raise ValueError(f"学习因子 {key} 无得分")
        out = out.merge(scored, on=["date", "symbol"], how="left")
    return out


def scores_frame(db: Session, key: str) -> pd.DataFrame:
    rows = list_scores(db, key)
    if not rows:
        return pd.DataFrame(columns=["date", "symbol", key])
    return pd.DataFrame(
        {
            "date": [r["date"] for r in rows],
            "symbol": [r["symbol"] for r in rows],
            key: [r["value"] for r in rows],
        }
    )


def panel_from_learned(db: Session, keys: list[str]) -> pd.DataFrame:
    if not keys:
        raise ValueError("未指定学习因子")
    frame = scores_frame(db, keys[0])
    for key in keys[1:]:
        frame = frame.merge(scores_frame(db, key), on=["date", "symbol"], how="outer")
    return frame


def get_by_key(db: Session, key: str) -> LearnedFactor | None:
    return db.scalars(select(LearnedFactor).where(LearnedFactor.key == key)).first()


def _as_date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])
