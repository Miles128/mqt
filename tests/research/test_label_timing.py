"""未到期标签污染训练／定权的回归锁。"""

import numpy as np
import pandas as pd
import pytest

from mqt.research.factor_refine import split_panel
from mqt.research.factor_timing import _rolling_weights
from mqt.research.ic_report import cross_sectional_ml
from mqt.research.label_timing import mature_labels, section_label_ends
from mqt.research.panel_builder import _compute_panel
from mqt.research.panel_cache import _panel_row_pack, _panel_row_unpack, _slice_row


def test_end_dates_follow_each_stocks_actual_bars() -> None:
    dates = pd.bdate_range("2023-01-02", periods=320).delete([132, 133, 139])
    prices = pd.Series(np.linspace(100, 110, len(dates)), index=dates)
    frame = pd.DataFrame({"close": prices, "high": prices * 1.01, "volume": 1e6})
    row = _compute_panel("S1", frame, horizon=20)
    assert row is not None
    for day, end, ret in zip(row.dates, row.label_ends, row.forward_returns, strict=True):
        idx = dates.get_loc(pd.Timestamp(day)) + 20
        assert end == (dates[idx].strftime("%Y-%m-%d") if idx < len(dates) else None)
        if end is None:
            assert ret is None
    packed = _panel_row_pack(row, [])
    restored = _panel_row_unpack("S1", *packed, [])
    assert restored.label_ends == row.label_ends
    sliced = _slice_row(restored, "20230701")
    assert len(sliced.dates) == len(sliced.label_ends)
    assert sliced.label_ends == [
        end for day, end in zip(row.dates, row.label_ends, strict=True) if day >= "2023-07-01"
    ]


@pytest.mark.parametrize("horizon", [1, 5, 20])
def test_ml_fit_never_sees_labels_ending_on_or_after_test_day(monkeypatch, horizon: int) -> None:
    dates = pd.bdate_range("2023-01-02", periods=80)
    panel = pd.DataFrame(
        [
            {
                "date": day,
                "symbol": str(i),
                "label_end": dates[m + horizon],
                "fwd_ret": m * 0.001 + i * 0.0001,
                "signal": float(m + i),
            }
            for m, day in enumerate(dates[:60])
            for i in range(60)
        ]
    )
    fits = []

    class Model:
        def __init__(self, **kwargs):
            self.feature_importances_ = np.array([1.0])

        def fit(self, x, y):
            fits.append((x.copy(), y.copy()))

        def predict(self, x):
            return x["signal"].to_numpy() * 0.0001

    monkeypatch.setattr("sklearn.ensemble.HistGradientBoostingRegressor", Model)
    monkeypatch.setattr("sklearn.ensemble.RandomForestRegressor", Model)
    cutoff = dates[36]
    first = cross_sectional_ml(panel, ["signal"])
    before = [(x.copy(), y.copy()) for x, y in fits]
    for x, _ in fits:
        assert (panel.loc[x.index, "label_end"] < cutoff).all()
    panel.loc[panel["label_end"] >= cutoff, "fwd_ret"] *= -100
    fits.clear()
    second = cross_sectional_ml(panel, ["signal"])
    for (x1, y1), (x2, y2) in zip(before, fits, strict=True):
        pd.testing.assert_frame_equal(x1, x2)
        pd.testing.assert_series_equal(y1, y2)
    assert first["label_timing"] == second["label_timing"]
    assert first["label_timing"]["purged_rows"] > 0


def test_split_purges_by_stock_and_keeps_test_window_fixed() -> None:
    dates = pd.bdate_range("2023-01-02", periods=12, freq="BME")
    panel = pd.DataFrame(
        [
            {
                "date": day,
                "symbol": str(i),
                "fwd_ret": 0.01,
                "label_end": day + pd.offsets.BDay(5 if i == 0 else 40),
            }
            for day in dates
            for i in range(2)
        ]
    )
    train, test = split_panel(panel, 0.6)
    assert test["date"].min() == dates[7]
    assert (train["label_end"] < dates[7]).all()
    assert train.attrs["label_timing"]["purged_rows"] > 0
    assert (
        panel.loc[~panel.index.isin(train.index) & (panel["date"] < dates[7]), "label_end"]
        >= dates[7]
    ).all()


def test_rolling_ic_waits_for_whole_section_including_delayed_stock() -> None:
    dates = pd.bdate_range("2024-01-01", periods=10)
    ic = pd.DataFrame({"x": [0.8, 0.7, 0.9, -0.8, 0.4, -0.7, 0.1, 0.5, 0.2, 0.3]}, index=dates)
    ends = pd.Series([d + pd.offsets.BDay(1) for d in dates], index=dates)
    ends.iloc[3] = dates[9]  # 历史截面发生停牌，收益直到很晚才可知。
    a = _rolling_weights(ic, 4, 0.01, label_ends=ends)
    mutated = ic.copy()
    mutated.iloc[3] *= -100
    b = _rolling_weights(mutated, 4, 0.01, label_ends=ends)
    assert a == b
    assert a[0] == {}  # t=4 时只有 0..2 的标签到期。
    assert a[-1]  # 后续成熟截面补足窗口。


@pytest.mark.parametrize("end", [None, "not-a-date", "2023-01-01"])
def test_missing_or_invalid_dates_fail_closed(end) -> None:
    panel = pd.DataFrame({"date": ["2023-01-02"], "label_end": [end], "fwd_ret": [0.1]})
    with pytest.raises(ValueError, match="标签到期日"):
        mature_labels(panel, "2023-02-01")
    with pytest.raises(ValueError, match="label_end"):
        mature_labels(panel.drop(columns="label_end"), "2023-02-01")


def test_section_end_is_latest_participating_label_not_future_unlabelled_row() -> None:
    panel = pd.DataFrame(
        {
            "date": ["2023-01-02"] * 3,
            "fwd_ret": [0.1, 0.2, None],
            "label_end": ["2023-01-03", "2023-01-10", None],
        }
    )
    assert section_label_ends(panel).iloc[0] == pd.Timestamp("2023-01-10")
