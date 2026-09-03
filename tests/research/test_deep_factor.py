"""深度因子挖掘单测（合成数据，验证训练管道 + 诚实对照）。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.research.deep_factor import (
    _FEATURE_NAMES,
    _compute_features,
    build_tensor_data,
    train_deep_factor,
)


def _synthetic_dfs(n_stocks: int = 40, n_days: int = 260, seed: int = 1) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    dfs: dict[str, pd.DataFrame] = {}
    for s in range(n_stocks):
        close = 100 * np.cumprod(1 + rng.normal(0, 0.02, n_days))
        dfs[f"S{s}"] = pd.DataFrame(
            {
                "date": pd.date_range("2022-01-01", periods=n_days),
                "open": close * (1 + rng.normal(0, 0.005, n_days)),
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "volume": rng.uniform(1e6, 5e6, n_days),
                "amount": close * rng.uniform(1e6, 5e6, n_days),
            }
        )
    return dfs


def test_compute_features_columns() -> None:
    df = _synthetic_dfs(1, 80)["S0"]
    feats = _compute_features(df)
    assert list(feats.columns) == list(_FEATURE_NAMES)
    assert not feats[["ret_1d", "turnover", "hl_range"]].isna().all().any()


def test_build_tensor_data_shape_and_dates() -> None:
    df = _synthetic_dfs(1, 200)["S0"]
    x, y, dates, _ = build_tensor_data(df, seq_len=30, horizon=10)
    assert x.shape == (len(y), 30, len(_FEATURE_NAMES))
    assert x.shape[2] == len(_FEATURE_NAMES)
    assert isinstance(dates, pd.DatetimeIndex)
    assert (y != 0).any()


def test_build_tensor_month_end_keeps_one_window_per_month() -> None:
    df = _synthetic_dfs(1, 400)["S0"]
    x_all, y_all, dates_all, _ = build_tensor_data(df, seq_len=30, horizon=10, month_end=False)
    x_me, y_me, dates_me, _ = build_tensor_data(df, seq_len=30, horizon=10, month_end=True)
    assert len(y_me) < len(y_all)
    assert len(y_me) == len(pd.DatetimeIndex(dates_me).to_period("M").unique())
    assert x_me.shape[1:] == x_all.shape[1:]


def test_train_deep_factor_runs_and_reports() -> None:
    dfs = _synthetic_dfs(60, 220, seed=3)
    rep = train_deep_factor(
        dfs, seq_len=20, horizon=10, train_frac=0.6, epochs=2, sample_stocks=60
    )
    assert rep.n_windows > 0
    assert rep.test_months > 0
    assert rep.beats_gbm in (True, False)  # 诚实对照：模型跑通即可
    assert -1.0 <= rep.test_ic <= 1.0
    assert rep.device in ("mps", "cuda", "cpu")


def test_sqrt_cap_weights_tilt_large() -> None:
    from mqt.research.deep_factor import _sqrt_cap_weights

    w = _sqrt_cap_weights(np.array([1e8, 1e11, np.nan]))
    assert w[1] > w[0]
    assert w[2] > 0
    assert np.isclose(w.mean(), 1.0, atol=0.05)


def test_weighted_pearson_known() -> None:
    from mqt.research.deep_factor import _weighted_pearson

    x = np.array([1.0, 2.0, 3.0, 4.0])
    y = np.array([1.0, 2.0, 3.0, 4.0])
    w = np.array([1.0, 1.0, 1.0, 100.0])
    assert _weighted_pearson(x, y, np.ones(4)) > 0.99
    assert _weighted_pearson(x, y, w) > 0.99
    y_flip = np.array([4.0, 3.0, 2.0, 1.0])
    assert _weighted_pearson(x, y_flip, np.ones(4)) < 0


def test_train_deep_factor_cap_weight_reports_vw_ic() -> None:
    dfs = _synthetic_dfs(40, 240, seed=5)
    rng = np.random.default_rng(5)
    for i, df in enumerate(dfs.values()):
        df["total_mv"] = 1e9 * (10 if i < 8 else 1) * (1 + rng.normal(0, 0.01, len(df)))
    rep = train_deep_factor(
        dfs, seq_len=20, horizon=10, train_frac=0.6, epochs=2, cap_weight=True
    )
    assert rep.cap_weight is True
    assert rep.test_ic_vw is not None
    assert -1.0 <= rep.test_ic_vw <= 1.0
