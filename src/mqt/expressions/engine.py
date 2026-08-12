"""表达式引擎：因子与规则策略的公共求值层（facade）。

实现拆分为三个子模块，此处统一 re-export 保持调用方兼容：
- factors_registry：因子定义/模板/内置因子构建
- operators：向量化算子命名空间（INDICATOR_FUNCS）
- evaluator：字符串表达式 → Series 的求值器
"""

from mqt.expressions.evaluator import (
    eval_boolean,
    eval_expr,
    eval_factor,
    validate_expression,
)

# 私有符号兼容（research/discovery 等模块引用 _FACTOR_TEMPLATES）
from mqt.expressions.factors_registry import (  # noqa: E402, F401  # 私有符号由 research/discovery 等模块引用
    _FACTOR_TEMPLATES,
    _LEGACY_ALIASES,
    BUILTIN_FACTORS,
    FACTOR_NAME_RE,
    PARAM_DECL_RE,
    FactorDef,
    FactorParam,
    _build_builtin_factors,
    builtin_factors,
    parse_param_decl,
)
from mqt.expressions.operators import INDICATOR_FUNCS

__all__ = [
    "BUILTIN_FACTORS",
    "FACTOR_NAME_RE",
    "PARAM_DECL_RE",
    "FactorDef",
    "FactorParam",
    "INDICATOR_FUNCS",
    "builtin_factors",
    "eval_boolean",
    "eval_expr",
    "eval_factor",
    "parse_param_decl",
    "validate_expression",
]
