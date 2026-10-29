"""表达式求值器：因子/规则策略字符串 → Series。

基于 asteval（安全求值）+ operators.INDICATOR_FUNCS 命名空间 +
factors_registry.FactorDef 依赖解析（AST 提取引用，记忆化 + 环检测）。
"""

from __future__ import annotations

import ast
import logging
import threading
from typing import Any

import numpy as np
import pandas as pd
from asteval import Interpreter

from mqt.expressions.factors_registry import FactorDef
from mqt.expressions.operators import INDICATOR_FUNCS

logger = logging.getLogger(__name__)

_MAX_FACTOR_DEPTH = 8


def _factor_index(factors: list[FactorDef]) -> dict[str, FactorDef]:
    return {f.key: f for f in factors}


_DEPS_KEYS_CACHE: dict[tuple[str, frozenset[str]], tuple[str, ...]] = {}


def _dep_keys(expr: str, columns: frozenset[str]) -> tuple[str, ...]:
    """表达式引用的依赖因子名（AST 解析结果缓存——每因子每股票重复解析）。

    排除：函数调用位置的名称；与行情/估值/财务列同名的名称（列优先于因子）。
    """
    key = (expr, columns)
    cached = _DEPS_KEYS_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        _DEPS_KEYS_CACHE[key] = ()
        return ()
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    call_names = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    names -= call_names
    names -= columns
    result = tuple(sorted(names))
    _DEPS_KEYS_CACHE[key] = result
    return result


def _referenced_factors(
    expr: str, index: dict[str, FactorDef], columns: set[str] | None = None
) -> list[FactorDef]:
    """AST 提取表达式中出现的因子名（只注入被引用的依赖，避免全量递归）。"""
    keys = _dep_keys(expr, frozenset(columns or ()))
    return [index[name] for name in keys if name in index]


def _base_namespace(df: pd.DataFrame) -> dict[str, Any]:
    ns: dict[str, Any] = {}
    for col in df.columns:
        if col in ("date", "symbol") or not pd.api.types.is_numeric_dtype(df[col]):
            continue
        if col in INDICATOR_FUNCS:
            continue
        ns[col] = df[col]
    # 合成 vwap（amount/volume，akshare 无原生列）
    if "vwap" not in ns and "amount" in ns and "volume" in ns:
        vol = ns["volume"].replace(0, np.nan)
        ns["vwap"] = ns["amount"] / vol
    ns.update(INDICATOR_FUNCS)
    return ns


def eval_factor(
    df: pd.DataFrame,
    factor: FactorDef,
    factors: list[FactorDef] | None = None,
    *,
    ns: dict[str, Any] | None = None,
    _resolved: dict[str, pd.Series] | None = None,
    _active: set[str] | None = None,
) -> pd.Series:
    """求值因子：按引用依赖解析（记忆化 + 环检测），因子可引用其他因子。

    ns（可选）：预构建的基础命名空间（数据列 + 指标函数）。逐只计算
    251 个因子时传入共享 ns，避免每个因子重复复制列；每因子只做
    dict 浅拷贝（Series 引用不复制数据）。
    """
    resolved = {} if _resolved is None else _resolved
    active = set() if _active is None else _active
    if factor.key in resolved:
        return resolved[factor.key]
    if factor.key in active:
        raise ValueError(f"因子循环引用: {factor.key}")
    active.add(factor.key)
    try:
        rendered = factor.render()
        index = _factor_index(factors or [])
        deps = _referenced_factors(rendered, index, set(df.columns))
        local_ns = dict(ns) if ns is not None else _base_namespace(df)
        for dep in deps:
            local_ns[dep.key] = eval_factor(
                df, dep, factors, ns=ns, _resolved=resolved, _active=active
            )
        expr = _normalize_boolean_ops(rendered.strip())
        if ns is None:
            local_ns.update(INDICATOR_FUNCS)
        result = _run_interpreter(local_ns, expr, f"因子 {factor.key}")
    finally:
        active.discard(factor.key)
    resolved[factor.key] = result
    return result


_INTERPRETER_CACHE_LOCAL = threading.local()


def _get_interpreter(ns: dict[str, Any], expr: str) -> Interpreter:
    """每线程独立复用 Interpreter（同一表达式只解析一次 AST）。

    asteval.Interpreter(expr) 的构造开销 = 词法/语法解析；
    不同因子表达式数量有限（~250），全市场逐只股票重复求值时
    缓存可省去每次重建解析器。

    线程安全：cache 挂在 thread-local——FastAPI 线程池并发请求时
    解释器实例（含 symtable 状态）不跨线程共享，避免求值串数据。

    复用时必须保留构造期注入的内置符号（asteval 的 round/abs/len
    等不在 INDICATOR_FUNCS 白名单内）：整体替换 symtable 会让白名单
    外的内置函数在第二次求值起全部 NameError，结果随缓存状态漂移。
    因此缓存初始 symtable 快照，复用时以它为基底覆盖当前 ns。
    """
    cache = getattr(_INTERPRETER_CACHE_LOCAL, "cache", None)
    if cache is None:
        cache = {}
        _INTERPRETER_CACHE_LOCAL.cache = cache
    entry = cache.get(expr)
    if entry is None:
        interp = Interpreter(usersyms=ns, use_numpy=True)
        cache[expr] = (interp, dict(interp.symtable))
    else:
        interp, base = entry
        interp.symtable = dict(base)
        interp.symtable.update(ns)
    return interp


def _run_interpreter(ns: dict[str, Any], expr: str, label: str) -> pd.Series:
    interpreter = _get_interpreter(ns, expr)
    try:
        result = interpreter(expr)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"{label}表达式求值失败: {exc}") from exc
    if interpreter.error:
        raise ValueError(f"{label}表达式错误: {interpreter.error}")
    if isinstance(result, bool):
        raise ValueError(f"{label}结果为标量布尔，需要基于行情列的 Series 表达式")
    if not isinstance(result, (pd.Series, pd.DataFrame)):
        raise ValueError(f"{label}结果类型不支持: {type(result).__name__}")
    if isinstance(result, pd.DataFrame):
        if result.shape[1] == 1:
            result = result.iloc[:, 0]
        else:
            raise ValueError(f"{label}返回了多列结果")
    return result


_NORMALIZE_CACHE: dict[str, str] = {}


def _normalize_boolean_ops(expr: str) -> str:
    """and/or/not → &/|/~：pandas Series 需要位运算；AST 重写保证优先级正确。

    直接 regex 替换会破坏优先级（Python `not` 优先级低于比较运算，
    `~` 高于比较运算）：`not a > b` 必须变成 `~(a > b)` 而非 `~a > b`。
    AST 按语法树替换，由 unparse 自动加括号，语义严格等价。
    结果缓存（同一因子表达式全市场逐只重复）。
    """
    cached = _NORMALIZE_CACHE.get(expr)
    if cached is not None:
        return cached
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError:
        _NORMALIZE_CACHE[expr] = expr
        return expr

    class _BoolRewriter(ast.NodeTransformer):
        def visit_BoolOp(self, node: ast.BoolOp) -> ast.AST:
            node = self.generic_visit(node)
            op = ast.BitAnd() if isinstance(node.op, ast.And) else ast.BitOr()
            result: ast.expr = node.values[0]
            for value in node.values[1:]:
                result = ast.BinOp(left=result, op=op, right=value)
            return ast.copy_location(result, node)

        def visit_UnaryOp(self, node: ast.UnaryOp) -> ast.AST:
            node = self.generic_visit(node)
            if isinstance(node.op, ast.Not):
                # not X → ~(X.astype(bool))：asteval 的 ~ 走 numpy invert，
                # 不支持 pandas 3 nullable boolean（含 pd.NA）；先 astype(bool)
                # 让 NaN→False→~→True，与 eval_boolean 的 fillna(False) 语义一致。
                cast = ast.Call(
                    func=ast.Attribute(value=node.operand, attr="astype", ctx=ast.Load()),
                    args=[ast.Constant("bool")],
                    keywords=[],
                )
                inverted = ast.UnaryOp(op=ast.Invert(), operand=cast)
                return ast.copy_location(inverted, node)
            return node

    result = ast.unparse(_BoolRewriter().visit(tree))
    _NORMALIZE_CACHE[expr] = result
    return result


def eval_expr(
    df: pd.DataFrame,
    expr: str,
    factors: list[FactorDef] | None = None,
    *,
    depth: int = 0,
    _resolved: dict[str, pd.Series] | None = None,
    _active: set[str] | None = None,
) -> pd.Series:
    """求值表达式，返回与 df 等长的 Series。失败抛 ValueError。"""
    if depth > _MAX_FACTOR_DEPTH:
        raise ValueError("因子引用层级过深或存在循环引用")
    expr = (expr or "").strip()
    if not expr:
        raise ValueError("表达式为空")
    expr = _normalize_boolean_ops(expr).strip()
    ns = _base_namespace(df)
    index = _factor_index(factors or [])
    deps = _referenced_factors(expr, index, set(df.columns))
    for dep in deps:
        ns[dep.key] = eval_factor(df, dep, factors, _resolved=_resolved, _active=_active)
    result = _run_interpreter(ns, expr, "表达式")
    if len(result) != len(df):
        raise ValueError("表达式长度与行情不一致")
    return result


def eval_boolean(df: pd.DataFrame, expr: str, factors: list[FactorDef] | None = None) -> pd.Series:
    """求值布尔信号（非零为 True，NaN 为 False）。"""
    result = eval_expr(df, expr, factors)
    try:
        return result.fillna(False).astype(bool)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"表达式需产出可转布尔的结果: {exc}") from exc


def validate_expression(expr: str, factors: list[FactorDef] | None = None) -> str | None:
    """语法/语义校验（合成数据试算），返回错误信息或 None。"""
    rng = np.random.default_rng(0)
    n = 60
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.001, 0.02, n))))
    df = pd.DataFrame(
        {
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": rng.uniform(1e6, 5e6, n),
            "amount": rng.uniform(1e8, 1e10, n),
        }
    )
    try:
        eval_expr(df, expr, factors)
        return None
    except ValueError as exc:
        return str(exc)
