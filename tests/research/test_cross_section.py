"""全市场截面分析测试（合成数据小规模）。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mqt.expressions.engine import FactorDef
from mqt.research.cross_section import cross_sectional_ic_report, cross_sectional_ml


def _make_panel(n_stocks: int = 80, n_months: int = 18) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    records: list[dict[str, object]] = []
    dates = pd.bdate_range("2024-01-31", periods=n_months, freq="ME")
    for s in range(n_stocks):
        for i, d in enumerate(dates):
            # 注入一个真实关系：fwd_ret = 0.05 * mom + noise
            mom = rng.normal(0, 1)
            rev = rng.normal(0, 1)
            fwd = 0.05 * mom + rng.normal(0, 0.08)
            records.append({"date": d.strftime("%Y-%m-%d"), "symbol": f"S{s:04d}", "factor": "mom", "value": mom, "fwd_ret": fwd})
            records.append({"date": d.strftime("%Y-%m-%d"), "symbol": f"S{s:04d}", "factor": "rev", "value": rev, "fwd_ret": fwd})
    panel = pd.DataFrame(records)
    panel["label_end"] = pd.to_datetime(panel["date"]) + pd.offsets.BDay(5)
    return panel


@pytest.fixture
def panel() -> pd.DataFrame:
    return _make_panel()


def test_cross_sectional_ic_ranking(panel: pd.DataFrame) -> None:
    factors = [
        FactorDef("mom", "动量", "close / close.shift(20) - 1"),
        FactorDef("rev", "反转", "close.shift(20) / close - 1"),
    ]
    report = cross_sectional_ic_report(panel, factors, min_abs_ic=0.0)
    from mqt.api.responses import CrossIcRow

    for row in report:
        CrossIcRow.model_validate(row)
    by_key = {r["factor"]: r for r in report}
    # mom 与未来收益正相关（注入），IC 应为正
    assert by_key["mom"]["ic_mean"] > 0
    assert abs(by_key["mom"]["ic_mean"]) > abs(by_key["rev"]["ic_mean"])
    assert report == sorted(report, key=lambda r: abs(r["ic_mean"]), reverse=True)


def test_cross_ml_report(panel: pd.DataFrame) -> None:
    result = cross_sectional_ml(panel, ["mom", "rev"], top_k=5)
    from mqt.api.responses import CrossMlResult

    CrossMlResult.model_validate({**result, "symbols": 100, "horizon": 20,
        "cache": {"hit": 0, "computed": 100, "params_fp": "test", "cached_at": None}})
    assert -1.0 <= result["test_ic"] <= 1.0
    assert result["top_avg_forward"] > result["bottom_avg_forward"], "预测 Top 应跑赢 Bottom"
    assert len(result["importance"]) == 2
    assert result["samples"] > 100


def test_cross_ml_return_fit_scores(panel: pd.DataFrame) -> None:
    result, model, scores = cross_sectional_ml(panel, ["mom", "rev"], top_k=5, return_fit=True)
    assert result["samples"] == len(scores)
    assert hasattr(model, "predict")
    assert scores[0]["symbol"].startswith("S")
    assert len(str(scores[0]["date"])) == 10
