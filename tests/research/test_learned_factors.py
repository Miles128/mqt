"""学习因子：得分长表 + 权重 BLOB 往返。"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest
from sklearn.ensemble import HistGradientBoostingRegressor
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from mqt.db.models import Base, LearnedFactor


@pytest.fixture
def db(tmp_path) -> Session:
    engine = create_engine(f"sqlite:///{tmp_path / 'learned.db'}")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def test_upsert_sklearn_scores_and_reload_predicts(db: Session) -> None:
    from mqt.research.learned_factors import load_sklearn, upsert_learned_factor

    rng = np.random.default_rng(0)
    x = rng.normal(size=(80, 3))
    y = x[:, 0] * 0.2 + rng.normal(scale=0.05, size=80)
    model = HistGradientBoostingRegressor(max_iter=40, random_state=0)
    model.fit(x, y)
    rows = [
        {"symbol": "S1", "date": date(2024, 1, 31), "value": 0.12},
        {"symbol": "S2", "date": date(2024, 1, 31), "value": -0.04},
    ]
    saved = upsert_learned_factor(
        db,
        key="ml_gbm",
        name="截面 GBM",
        kind="cross_ml",
        features=["mom", "rev", "vol20"],
        hyperparams={"horizon": 20},
        metrics={"test_ic": 0.05},
        model=model,
        scores=rows,
    )
    assert saved.key == "ml_gbm"
    assert saved.weights_format == "sklearn"
    assert saved.n_values == 2

    db.expire_all()
    row = db.query(LearnedFactor).filter_by(key="ml_gbm").one()
    restored = load_sklearn(row.weights_blob)
    pred = restored.predict(x[:3])
    assert pred.shape == (3,)
    assert np.isfinite(pred).all()


def test_upsert_same_key_replaces_scores(db: Session) -> None:
    from mqt.research.learned_factors import list_scores, upsert_learned_factor

    model = HistGradientBoostingRegressor(max_iter=10, random_state=1)
    model.fit(np.ones((20, 2)), np.zeros(20))
    upsert_learned_factor(
        db,
        key="ml_gbm",
        name="v1",
        kind="cross_ml",
        features=["a"],
        hyperparams={},
        metrics={},
        model=model,
        scores=[{"symbol": "S1", "date": date(2024, 1, 31), "value": 1.0}],
    )
    upsert_learned_factor(
        db,
        key="ml_gbm",
        name="v2",
        kind="cross_ml",
        features=["a"],
        hyperparams={},
        metrics={},
        model=model,
        scores=[{"symbol": "S9", "date": date(2024, 2, 29), "value": 2.0}],
    )
    scores = list_scores(db, "ml_gbm")
    assert len(scores) == 1
    assert scores[0]["symbol"] == "S9"
    assert db.query(LearnedFactor).count() == 1


def test_attach_learned_column_to_panel(db: Session) -> None:
    from mqt.research.learned_factors import attach_learned, upsert_learned_factor

    model = HistGradientBoostingRegressor(max_iter=10, random_state=2)
    model.fit(np.ones((20, 1)), np.zeros(20))
    upsert_learned_factor(
        db,
        key="ml_gbm",
        name="GBM",
        kind="cross_ml",
        features=["mom"],
        hyperparams={},
        metrics={},
        model=model,
        scores=[
            {"symbol": "S1", "date": date(2024, 1, 31), "value": 0.3},
            {"symbol": "S2", "date": date(2024, 1, 31), "value": 0.1},
        ],
    )
    panel = pd.DataFrame(
        {
            "date": ["2024-01-31", "2024-01-31"],
            "symbol": ["S1", "S2"],
            "mom": [1.0, 2.0],
            "fwd_ret": [0.01, -0.02],
        }
    )
    out = attach_learned(db, panel, ["ml_gbm"])
    assert "ml_gbm" in out.columns
    assert list(out["ml_gbm"]) == pytest.approx([0.3, 0.1])


def test_torch_weights_roundtrip() -> None:
    import torch

    from mqt.research.deep_factor import _DeepFactorNet
    from mqt.research.learned_factors import dump_torch, load_torch_net

    net = _DeepFactorNet(5, hidden=8)
    net.eval()
    blob = dump_torch(net)
    restored = load_torch_net(blob, n_features=5, hidden=8)
    x = torch.randn(4, 10, 5)
    with torch.no_grad():
        a = net(x)
        b = restored(x)
    assert torch.allclose(a, b)
