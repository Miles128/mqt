"""内置策略模板（5 个）：双均线 / MACD / RSI 反转 / 布林突破 / 动量突破。

全部向量化：输入 close 等列，输出 entries/exits（布尔 Series，同索引）。
另有 kind="rule" 规则策略：用表达式引擎定义入场/离场条件（支持自定义因子）。
"""

from __future__ import annotations

from typing import Any

import pandas as pd
import pandas_ta as ta

from mqt.expressions.engine import FactorDef, eval_boolean
from mqt.strategies.base import ParamDef, StrategyDef


def _cross_up(a: pd.Series, b: pd.Series) -> pd.Series:
    return (a > b) & (a.shift(1) <= b.shift(1))


def _cross_down(a: pd.Series, b: pd.Series) -> pd.Series:
    return (a < b) & (a.shift(1) >= b.shift(1))


def _sma_cross(
    df: pd.DataFrame, p: dict, factors: list[FactorDef] | None = None
) -> tuple[pd.Series, pd.Series]:
    fast = ta.sma(df["close"], length=int(p["fast"]))
    slow = ta.sma(df["close"], length=int(p["slow"]))
    return _cross_up(fast, slow), _cross_down(fast, slow)


def _macd(
    df: pd.DataFrame, p: dict, factors: list[FactorDef] | None = None
) -> tuple[pd.Series, pd.Series]:
    macd = ta.macd(df["close"], fast=int(p["fast"]), slow=int(p["slow"]), signal=int(p["signal"]))
    line = macd.iloc[:, 0]  # MACD 线
    sig = macd.iloc[:, 2]  # 信号线
    return _cross_up(line, sig), _cross_down(line, sig)


def _rsi_reversal(
    df: pd.DataFrame, p: dict, factors: list[FactorDef] | None = None
) -> tuple[pd.Series, pd.Series]:
    rsi = ta.rsi(df["close"], length=int(p["period"]))
    oversold, overbought = float(p["oversold"]), float(p["overbought"])
    enter = (rsi.shift(1) < oversold) & (rsi >= oversold)
    exit_ = rsi > overbought
    return enter.fillna(False), exit_.fillna(False)


def _bollinger_breakout(
    df: pd.DataFrame, p: dict, factors: list[FactorDef] | None = None
) -> tuple[pd.Series, pd.Series]:
    bb = ta.bbands(df["close"], length=int(p["period"]), std=float(p["std"]))
    upper = bb.iloc[:, 2]  # 上轨
    mid = bb.iloc[:, 1]  # 中轨
    enter = (df["close"] > upper) & (df["close"].shift(1) <= upper.shift(1))
    exit_ = df["close"] < mid
    return enter.fillna(False), exit_.fillna(False)


def _momentum_breakout(
    df: pd.DataFrame, p: dict, factors: list[FactorDef] | None = None
) -> tuple[pd.Series, pd.Series]:
    """唐奇安通道突破（海龟式）：突破 N 日高点入场，跌破 N 日低点离场。"""
    lookback = int(p["lookback"])
    high_n = df["high"].rolling(lookback).max().shift(1)
    low_n = df["low"].rolling(lookback).min().shift(1)
    enter = (df["close"] > high_n) & (df["close"].shift(1) <= high_n.shift(1))
    exit_ = df["close"] < low_n
    return enter.fillna(False), exit_.fillna(False)


def _rule_signal(
    df: pd.DataFrame,
    p: dict[str, Any],
    factors: list[FactorDef] | None = None,
) -> tuple[pd.Series, pd.Series]:
    """规则策略：entry_expr / exit_expr 表达式 → 信号。"""
    entries = eval_boolean(df, str(p.get("entry_expr", "")), factors)
    exits = eval_boolean(df, str(p.get("exit_expr", "")), factors)
    return entries, exits


RULE_STRATEGY = StrategyDef(
    kind="rule",
    name="自定义规则策略",
    description="用表达式定义入场/离场条件，支持因子与指标函数（见因子库）。",
    params=[
        ParamDef(
            "entry_expr",
            "入场条件",
            type="text",
            default="cross_up(sma(close, 5), sma(close, 20))",
            hint="表达式为真时买入",
        ),
        ParamDef(
            "exit_expr",
            "离场条件",
            type="text",
            default="cross_down(sma(close, 5), sma(close, 20))",
            hint="表达式为真时卖出",
        ),
    ],
    signal=_rule_signal,
)


BUILTIN_STRATEGIES: list[StrategyDef] = [
    StrategyDef(
        kind="sma_cross",
        name="双均线",
        description="金叉入场 / 死叉离场，趋势跟踪最经典模板。",
        params=[
            ParamDef("fast", "快线周期", default=5, min=2, max=60, step=1, hint="短周期均线"),
            ParamDef(
                "slow",
                "慢线周期",
                default=20,
                min=5,
                max=250,
                step=1,
                hint="长周期均线，应大于快线",
            ),
        ],
        signal=_sma_cross,
    ),
    StrategyDef(
        kind="macd",
        name="MACD 金叉",
        description="DIF 上穿 DEA 入场 / 下穿离场，经典动量指标。",
        params=[
            ParamDef("fast", "快线 EMA", default=12, min=3, max=60, step=1),
            ParamDef("slow", "慢线 EMA", default=26, min=5, max=120, step=1),
            ParamDef("signal", "信号线", default=9, min=2, max=60, step=1),
        ],
        signal=_macd,
    ),
    StrategyDef(
        kind="rsi_reversal",
        name="RSI 反转",
        description="超卖回升入场 / 超买离场，均值回归方向。",
        params=[
            ParamDef("period", "RSI 周期", default=14, min=5, max=60, step=1),
            ParamDef("oversold", "超卖阈值", default=30, min=5, max=45, step=1, type="number"),
            ParamDef("overbought", "超买阈值", default=70, min=55, max=95, step=1),
        ],
        signal=_rsi_reversal,
    ),
    StrategyDef(
        kind="bollinger_breakout",
        name="布林突破",
        description="突破上轨入场 / 回落中轨离场，波动突破方向。",
        params=[
            ParamDef("period", "布林周期", default=20, min=5, max=120, step=1),
            ParamDef("std", "标准差倍数", default=2.0, min=1.0, max=4.0, step=0.1),
        ],
        signal=_bollinger_breakout,
    ),
    StrategyDef(
        kind="momentum_breakout",
        name="动量突破",
        description="唐奇安通道（海龟式）：N 日新高入场、N 日新低离场。",
        params=[
            ParamDef("lookback", "通道回看", default=20, min=5, max=120, step=1),
        ],
        signal=_momentum_breakout,
    ),
]

_REGISTRY: dict[str, StrategyDef] = {s.kind: s for s in BUILTIN_STRATEGIES}
_REGISTRY[RULE_STRATEGY.kind] = RULE_STRATEGY


def get_strategy(kind: str) -> StrategyDef:
    if kind not in _REGISTRY:
        raise KeyError(f"未知策略: {kind}")
    return _REGISTRY[kind]


def list_strategies() -> list[StrategyDef]:
    return BUILTIN_STRATEGIES
