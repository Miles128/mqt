"""regime-combo 的 train_frac 必须真造出样本外（issue #36）。

合成面板里 `f_flip` 的截面 IC 前 6 期为负、后 4 期为正；`f_stable` 全程为正。
真样本外只看切分点之前 → f_flip 权重必须为负；而"切了却仍用回测段定标"会让
两段 IC 相互抵消，权重转而由占比更长的那段决定（符号是反的）。断言的是符号
本身，不是与某个基线相等：train 再次被丢弃、或默认值退回 None，都会重新变红。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.api.routes.mining_signals import RegimeComboRequest, _compute_regime_combo
from mqt.expressions.engine import FactorDef

_KEYS = ["f_flip", "f_stable"]
_PERIODS = 10
_SPLIT = 6  # 前 6 期 f_flip 与未来收益反相关；两种 train_frac 的定标窗口都在这段内
_SYMBOLS = 60


def _panel() -> pd.DataFrame:
    rng = np.random.default_rng(5)
    dates = pd.bdate_range("2023-12-29", periods=_PERIODS, freq="BME")
    rows: list[dict[str, object]] = []
    for m, day in enumerate(dates):
        flip = rng.normal(size=_SYMBOLS)
        stable = rng.normal(size=_SYMBOLS)
        sign = -1.0 if m < _SPLIT else 1.0
        for i in range(_SYMBOLS):
            rows.append(
                {
                    "date": day,
                    "label_end": day + pd.offsets.BDay(5),
                    "symbol": f"S{i}",
                    "fwd_ret": (sign * flip[i] + stable[i]) * 0.02,
                    "f_flip": flip[i],
                    "f_stable": stable[i],
                    "vol20": 0.4,
                    "liquidity": 2.0,
                }
            )
    return pd.DataFrame(rows)


class _DB:
    """benchmark_symbol 只用 db.scalar 探全收益指数；返回 None → 回退 000300。"""

    def scalar(self, *_args, **_kwargs):
        return None


def _run(monkeypatch, req: RegimeComboRequest) -> dict:
    """把数据边界换成合成面板，其余（split → 定标 → 回测）走真实生产代码。"""
    import mqt.data.warehouse as warehouse

    factors = [FactorDef(key=k, name=k, expression=k) for k in _KEYS]
    monkeypatch.setattr("mqt.api.routes.mining_signals.universe_symbols", lambda *a, **k: [])
    monkeypatch.setattr("mqt.api.routes.mining_signals.resolve_factors", lambda db: (factors, {}))
    monkeypatch.setattr(
        "mqt.api.routes.mining_signals.get_cross_panel", lambda db, symbols, fac, **k: _panel()
    )
    monkeypatch.setattr(
        "mqt.api.routes.mining_signals._merge_lhb_to_panel",
        lambda db, panel, start, freq="M": panel,
    )
    bench = pd.bdate_range("2023-01-02", periods=600)
    closes = [100.0] * 300 + [100.0 + i * 0.4 for i in range(300)]
    bars = [{"date": d.strftime("%Y-%m-%d"), "close": c} for d, c in zip(bench, closes, strict=True)]
    monkeypatch.setattr(warehouse, "get_bars", lambda db, symbol, **k: bars)
    return _compute_regime_combo(_DB(), req)  # type: ignore[arg-type]


def test_weights_are_calibrated_on_the_train_segment_only(monkeypatch) -> None:
    result = _run(
        monkeypatch,
        RegimeComboRequest(bull_keys=_KEYS, bear_keys=_KEYS, train_frac=0.5),
    )
    assert result["months"] == _PERIODS - int(_PERIODS * 0.5)  # 回测段=切分点之后
    assert result["bull_weights"]["f_flip"] < -0.2, result["bull_weights"]
    assert result["bull_weights"]["f_stable"] > 0.2, result["bull_weights"]
    assert result["bear_weights"]["f_flip"] < -0.2, result["bear_weights"]


def test_three_state_chop_weights_use_the_train_segment(monkeypatch) -> None:
    result = _run(
        monkeypatch,
        RegimeComboRequest(
            bull_keys=_KEYS, bear_keys=_KEYS, chop_keys=_KEYS,
            three_state=True, train_frac=0.5,
        ),
    )
    assert result["chop_weights"]["f_flip"] < -0.2, result["chop_weights"]


def test_default_train_frac_is_out_of_sample(monkeypatch) -> None:
    """默认值本身就得是样本外：None=全样本内是同一个陷阱的温和版本。"""
    assert RegimeComboRequest().train_frac == 0.6
    result = _run(monkeypatch, RegimeComboRequest(bull_keys=_KEYS, bear_keys=_KEYS))
    assert result["bull_weights"]["f_flip"] < -0.2, result["bull_weights"]


def test_unmatured_train_labels_cannot_change_regime_weights(monkeypatch):
    import sys

    original = _panel()
    dates = sorted(original["date"].unique())
    # 最后一个候选训练截面的标签跨过测试首日。
    original.loc[original["date"] == dates[5], "label_end"] = dates[6] + pd.offsets.BDay(1)
    module = sys.modules[__name__]
    monkeypatch.setattr(module, "_panel", lambda: original.copy())
    req = RegimeComboRequest(bull_keys=_KEYS, bear_keys=_KEYS, train_frac=0.6)
    first = _run(monkeypatch, req)
    original.loc[original["date"] == dates[5], "fwd_ret"] *= -100
    second = _run(monkeypatch, req)
    assert first["bull_weights"] == second["bull_weights"]
    assert first["bear_weights"] == second["bear_weights"]
    assert first["label_timing"]["purged_rows"] == _SYMBOLS
    assert pd.Timestamp(first["label_timing"]["train_last_label_end"]) < dates[6]
