"""策略定义层：统一信号接口 + 参数模式。

策略 = 信号函数（向量化，输入日线 DataFrame，输出 entries/exits）+ 参数模式。
不依赖任何回测引擎——vectorbt / 模拟盘共用同一信号层。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from mqt.expressions.engine import FactorDef

SignalFn = Callable[
    [pd.DataFrame, dict[str, Any], list[FactorDef] | None], tuple[pd.Series, pd.Series]
]


@dataclass(frozen=True)
class ParamDef:
    key: str
    label: str
    type: str = "number"  # number | bool | choice
    default: float | bool | str = 0
    min: float | None = None
    max: float | None = None
    step: float = 1
    choices: list[str] = field(default_factory=list)
    hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "type": self.type,
            "default": self.default,
            "min": self.min,
            "max": self.max,
            "step": self.step,
            "choices": self.choices,
            "hint": self.hint,
        }


@dataclass(frozen=True)
class StrategyDef:
    kind: str
    name: str
    description: str
    params: list[ParamDef]
    signal: SignalFn

    def defaults(self) -> dict[str, Any]:
        return {p.key: p.default for p in self.params}

    def merge_params(self, raw: dict[str, Any] | None) -> dict[str, Any]:
        merged = self.defaults()
        if raw:
            for p in self.params:
                if p.key in raw:
                    merged[p.key] = raw[p.key]
        return merged

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "name": self.name,
            "description": self.description,
            "params": [p.to_dict() for p in self.params],
        }
