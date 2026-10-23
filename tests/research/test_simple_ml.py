"""简易 ML walk-forward 测试（合成数据，无网络）。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mqt.expressions.engine import BUILTIN_FACTORS
from mqt.research.simple_ml import train_ml

# macOS Accelerate/BLAS 在部分 matmul 形状上会误报 divide/overflow/invalid；
# 输入与输出均有限，属于底层 BLAS 的假阳性，与合成数据或模型结果无关。
pytestmark = [
    pytest.mark.filterwarnings("ignore:divide by zero encountered in matmul:RuntimeWarning"),
    pytest.mark.filterwarnings("ignore:overflow encountered in matmul:RuntimeWarning"),
    pytest.mark.filterwarnings("ignore:invalid value encountered in matmul:RuntimeWarning"),
]


@pytest.fixture
def df() -> pd.DataFrame:
    rng = np.random.default_rng(12)
    n = 1100
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, n))))
    dates = pd.bdate_range("2020-01-02", periods=n)
    return pd.DataFrame(
        {
            "symbol": "TESTML",
            "date": [d.strftime("%Y-%m-%d") for d in dates],
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": rng.uniform(1e6, 5e6, n),
            "amount": rng.uniform(1e8, 1e10, n),
        }
    )


def test_train_ml_report(df: pd.DataFrame) -> None:
    report = train_ml(df, horizon=5, min_train=420, refit_every=210, factors=BUILTIN_FACTORS)
    from mqt.api.responses import MlReport

    MlReport.model_validate(report.to_dict())
    assert -1.0 <= report.test_ic <= 1.0
    assert -1.0 <= report.lasso_test_ic <= 1.0
    assert report.beats_baseline in (True, False)
    assert len(report.importance) == len(report.features) >= 3
    assert len(report.predictions) > 100
    assert len(report.predictions) == len(report.actuals)


def test_train_ml_insufficient_data(df: pd.DataFrame) -> None:
    small = df.iloc[:200]
    with pytest.raises(ValueError, match="样本不足"):
        train_ml(small, horizon=5, min_train=504, factors=BUILTIN_FACTORS)


def test_train_ml_bad_feature(df: pd.DataFrame) -> None:
    with pytest.raises(ValueError):
        train_ml(df, features=["not_a_factor"], horizon=5, min_train=504, factors=BUILTIN_FACTORS)


@pytest.mark.parametrize("horizon", [1, 5, 20])
def test_walk_forward_only_trains_on_mature_labels(horizon) -> None:
    from mqt.research.simple_ml import _walk_forward_predict

    calendar = pd.bdate_range("2024-01-01", periods=140)
    # 缺失特征使样本不连续：不能按清洗后行数推算标签到期日。
    index = calendar[:110].delete([3, 17, 38, 61])
    x = pd.DataFrame({"x": np.arange(len(index))}, index=index)
    y = pd.Series(np.arange(len(index)), index=index)
    ends = pd.Series(calendar, index=calendar).shift(-horizon).reindex(index)
    seen = []

    class RecordingModel:
        def fit(self, train_x, train_y):
            self.latest = ends.loc[train_x.index].max()
            assert train_x.index.equals(train_y.index)

        def predict(self, test_x):
            assert self.latest < test_x.index.min()
            seen.append(test_x.index.min())
            return np.zeros(len(test_x))

    predictions = _walk_forward_predict(x, y, RecordingModel, 40, 15, ends)
    assert len(seen) > 1
    assert predictions.iloc[40:].notna().all()
