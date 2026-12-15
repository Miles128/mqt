"""L4 闭环测试：门禁拒绝回测、反馈契约、walk-forward 无前视。"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from mqt.research.metron_closed_loop import (  # noqa: E402
    build_feedback,
    closed_loop,
    walk_forward_feedback,
)


@pytest.fixture
def panel() -> pd.DataFrame:
    rng = np.random.default_rng(11)
    dates = pd.date_range("2020-01-31", "2026-10-31", freq="ME").strftime("%Y-%m-%d").tolist()
    syms = ["000001", "600519", "300750", "000858", "601318"]
    rows = []
    for d in dates:
        f1, f2 = rng.normal(size=2)
        rows.extend(
            dict(date=d, symbol=s, f1=f1 + rng.normal(scale=0.1), f2=f2 + rng.normal(scale=0.1),
                 fwd_ret=0.01 * f1 - 0.005 * f2 + rng.normal(scale=0.02))
            for s in syms
        )
    return pd.DataFrame(rows)


def test_feedback_contract_shape() -> None:
    fb = build_feedback(
        metron_result={"selected_family": "ridge", "selected_params": {"alpha": 0.01}},
        metrics={"sharpe_annualized": 1.23, "pbo": None}, n_periods=12,
    )
    assert fb["source"] == "mqt.walk_forward"
    assert fb["model_family"] == "ridge"
    assert fb["model_params"] == {"alpha": 0.01}
    assert fb["n_periods"] == 12
    assert fb["metrics"]["sharpe_annualized"] == 1.23


def test_walk_forward_returns_metrics(panel: pd.DataFrame) -> None:
    m = walk_forward_feedback(panel, features=["f1", "f2"], min_train=24, refit_every=3)
    assert m["n_periods"] >= 3
    assert isinstance(m["sharpe_annualized"], float)
    assert "dsr" in m and "pbo" in m
    assert np.isfinite(m["cum_return"])


def test_walk_forward_rejects_insufficient(panel: pd.DataFrame) -> None:
    with pytest.raises(ValueError, match="时间点不足"):
        walk_forward_feedback(panel.head(30), features=["f1"], min_train=24, refit_every=3)


def test_closed_loop_refuses_gated_run(panel: pd.DataFrame, monkeypatch) -> None:
    """门禁 BLOCKED 时拒绝回测，回测不是后门。"""
    import mqt.research.metron_closed_loop as mod

    def fake_run(df, **kwargs):
        return {
            "summary": {}, "report_md": "", "out_dir": None,
            "result": {
                "guard": {"gate_blocked": True, "gate_reasons": ["StepM 显著集为空"]},
                "selected_family": "ridge", "selected_params": {},
            },
        }

    monkeypatch.setattr(mod, "run_metron", fake_run)
    out = closed_loop(panel)
    assert out["status"] == "refused"
    assert out["feedback"] is None
    assert "拒绝回测" in out["reason"]


def test_closed_loop_allows_explicit_gated_research(panel: pd.DataFrame, monkeypatch) -> None:
    import mqt.research.metron_closed_loop as mod

    def fake_run(df, **kwargs):
        return {
            "summary": {}, "report_md": "", "out_dir": None,
            "result": {
                "guard": {"gate_blocked": True, "gate_reasons": ["StepM 显著集为空"]},
                "selected_family": "ridge", "selected_params": {},
            },
        }

    monkeypatch.setattr(mod, "run_metron", fake_run)
    out = closed_loop(panel, allow_gated=True, features=["f1", "f2"])
    assert out["status"] == "exploratory"
    assert out["feedback"] is not None
    assert "探索性" in out["feedback"]["note"]
