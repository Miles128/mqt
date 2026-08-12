"""因子发现：基于内置参数化模板的参数扫描 → 候选因子 IC 排名。

扫描策略：每个模板取 3 个参数变体（默认 / 减半 / 加倍，限幅到参数范围），
全部候选按 |IC| 排序，输出可一键保存为自定义因子。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import pandas as pd

from mqt.expressions.engine import _FACTOR_TEMPLATES, FactorDef
from mqt.research.factor_analysis import analyze_factor

logger = logging.getLogger(__name__)


def _param_variants(param) -> list[int | float]:
    """默认值 / 加倍（取整到 step 倍数，限幅到 [min, max]）。"""
    base = param.default
    lo = param.min if param.min is not None else base / 2
    hi = param.max if param.max is not None else base * 2
    variants = [base]
    double = base * 2
    if isinstance(base, int):
        double = int(round(double))
    if param.step and isinstance(base, int):
        double = int(double // param.step * param.step)
    double = min(max(double, lo), hi)
    if double not in variants:
        variants.append(double)
    return variants


def _template_variants() -> list[tuple[str, str, str, dict[str, int | float]]]:
    """模板 → (label, expression, params_dict) 候选。"""
    out: list[tuple[str, str, str, dict[str, int | float]]] = []
    for tkey, name, params, template, _description, _group, _category in _FACTOR_TEMPLATES:
        grid: list[dict[str, int | float]] = [{}]
        for param in params:
            options = _param_variants(param)
            grid = [dict(g, **{param.key: v}) for g in grid for v in options]
        for instance in grid:
            expr = template.format(**{k: str(v) for k, v in instance.items()})
            label = tkey + "_" + "_".join(f"{k}{v}" for k, v in instance.items())
            out.append((tkey, label, expr, instance))
    return out


@dataclass
class DiscoveryRow:
    template: str
    label: str
    expression: str
    params: dict[str, int | float]
    ic_mean: float
    ic_ir: float
    ic_positive_ratio: float
    spread_return: float
    monotonic: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "template": self.template,
            "label": self.label,
            "expression": self.expression,
            "params": self.params,
            "ic_mean": round(self.ic_mean, 4),
            "ic_ir": round(self.ic_ir, 4),
            "ic_positive_ratio": round(self.ic_positive_ratio, 4),
            "spread_return": round(self.spread_return, 4),
            "monotonic": self.monotonic,
        }


def discover_factors(
    df: pd.DataFrame,
    *,
    horizon: int = 5,
    top_n: int = 20,
    min_abs_ic: float = 0.03,
    factors: list[FactorDef] | None = None,
) -> list[DiscoveryRow]:
    """扫描全部模板参数变体，按 |IC| 排序返回 top_n。"""
    candidates: list[DiscoveryRow] = []
    for template, label, expr, instance in _template_variants():
        try:
            report = analyze_factor(
                df,
                FactorDef(key=f"discover_{label}", name=label, expression=expr),
                horizon=horizon,
                factors=factors,
            )
        except ValueError as exc:
            logger.debug("候选 %s 跳过: %s", label, exc)
            continue
        candidates.append(
            DiscoveryRow(
                template=template,
                label=label,
                expression=expr,
                params=instance,
                ic_mean=report.ic_mean,
                ic_ir=report.ic_ir,
                ic_positive_ratio=report.ic_positive_ratio,
                spread_return=report.spread_return,
                monotonic=report.monotonic,
            )
        )
    candidates.sort(key=lambda r: abs(r.ic_mean), reverse=True)
    return [c for c in candidates if abs(c.ic_mean) >= min_abs_ic][:top_n]
