"""因子绩效分析：时序 IC / ICIR / 分层回测。

专业口径：
- IC：滚动窗口内因子值与未来收益的 Spearman 秩相关（时序版）；
- 分层：按因子值 5 分位，各层等权持有 horizon 日的累计收益与多空价差。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import pandas as pd

from mqt.expressions.engine import FactorDef, eval_factor

logger = logging.getLogger(__name__)

_N_QUANTILES = 5


@dataclass
class FactorReport:
    factor_name: str
    horizon: int
    ic_mean: float
    ic_ir: float
    ic_positive_ratio: float
    ic_series: list[dict[str, float | str]]
    quantile_returns: list[dict[str, object]]
    spread_return: float
    monotonic: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "factor_name": self.factor_name,
            "horizon": self.horizon,
            "ic_mean": round(self.ic_mean, 4),
            "ic_ir": round(self.ic_ir, 4),
            "ic_positive_ratio": round(self.ic_positive_ratio, 4),
            "ic_series": self.ic_series,
            "quantile_returns": self.quantile_returns,
            "spread_return": round(self.spread_return, 4),
            "monotonic": self.monotonic,
        }


def _forward_returns(close: pd.Series, horizon: int) -> pd.Series:
    return close.shift(-horizon) / close - 1


def _rolling_spearman(factor: pd.Series, target: pd.Series, window: int) -> pd.Series:
    """滚动窗口 Spearman 秩相关（时序 IC）。"""
    frames = pd.concat([factor, target], axis=1).dropna()
    if len(frames) < window:
        return pd.Series(dtype=float)
    rows: list[tuple[pd.Timestamp, float]] = []
    f, t = frames.iloc[:, 0], frames.iloc[:, 1]
    for i in range(window, len(frames)):
        corr = f.iloc[i - window : i].corr(t.iloc[i - window : i], method="spearman")
        rows.append((frames.index[i], float(corr)))
    return pd.Series(dict(rows))


def analyze_factor(
    df: pd.DataFrame,
    factor: FactorDef,
    *,
    horizon: int = 5,
    ic_window: int = 20,
    factors: list[FactorDef] | None = None,
) -> FactorReport:
    """对单标的时间序列做因子绩效分析。"""
    df_idx = df.set_index(pd.to_datetime(df["date"]))
    values = eval_factor(df_idx, factor, factors)
    fwd = _forward_returns(df_idx["close"], horizon)

    ic = _rolling_spearman(values, fwd, ic_window).dropna()
    if len(ic) == 0:
        raise ValueError("有效样本不足，无法计算 IC（需至少 2× 窗口长度的行情）")
    ic_mean = float(ic.mean())
    ic_std = float(ic.std(ddof=1))
    ic_ir = ic_mean / ic_std if ic_std > 0 else 0.0
    ic_positive = float((ic > 0).mean())

    joint = pd.concat([values.rename("factor"), fwd.rename("fwd")], axis=1).dropna()
    if len(joint) < _N_QUANTILES * 20:
        raise ValueError("有效样本不足，无法分层")
    joint["quantile"] = pd.qcut(joint["factor"], _N_QUANTILES, labels=False, duplicates="drop")
    q_returns: list[dict[str, object]] = []
    for q in range(_N_QUANTILES):
        if q not in joint["quantile"].values:
            q_returns.append({"quantile": q, "return": None, "count": 0})
            continue
        subset = joint[joint["quantile"] == q]
        q_returns.append(
            {
                "quantile": q,
                "return": round(float(subset["fwd"].mean()), 4),
                "count": int(len(subset)),
            }
        )
    top_ret = next(
        (
            r["return"]
            for r in q_returns
            if r["quantile"] == _N_QUANTILES - 1 and r["return"] is not None
        ),
        None,
    )
    bottom_ret = next(
        (r["return"] for r in q_returns if r["quantile"] == 0 and r["return"] is not None), None
    )
    spread = float(top_ret - bottom_ret) if top_ret is not None and bottom_ret is not None else 0.0

    returns_arr = [r["return"] for r in q_returns if r["return"] is not None]
    monotonic = bool(
        len(returns_arr) == _N_QUANTILES
        and (
            all(a <= b for a, b in zip(returns_arr, returns_arr[1:]))
            or all(a >= b for a, b in zip(returns_arr, returns_arr[1:]))
        )
    )

    return FactorReport(
        factor_name=factor.name,
        horizon=horizon,
        ic_mean=ic_mean,
        ic_ir=ic_ir,
        ic_positive_ratio=ic_positive,
        ic_series=[
            {"time": ts.strftime("%Y-%m-%d"), "value": round(float(v), 4)} for ts, v in ic.items()
        ],
        quantile_returns=q_returns,
        spread_return=spread,
        monotonic=monotonic,
    )
