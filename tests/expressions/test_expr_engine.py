"""表达式引擎测试：求值、布尔操作符、因子引用与循环拦截。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from mqt.expressions.engine import (
    BUILTIN_FACTORS,
    FactorDef,
    FactorParam,
    eval_boolean,
    eval_expr,
    eval_factor,
    parse_param_decl,
    validate_expression,
)


@pytest.fixture
def df() -> pd.DataFrame:
    rng = np.random.default_rng(5)
    n = 250
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.001, 0.02, n))))
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": rng.uniform(1e6, 5e6, n),
            "amount": rng.uniform(1e8, 1e10, n),
        }
    )


def test_eval_basic_math(df: pd.DataFrame) -> None:
    result = eval_expr(df, "close / close.shift(20) - 1")
    assert len(result) == len(df)
    assert result.iloc[-1] == pytest.approx(df["close"].iloc[-1] / df["close"].iloc[-21] - 1)


def test_eval_indicator_function(df: pd.DataFrame) -> None:
    result = eval_expr(df, "sma(close, 20) / close - 1")
    assert len(result) == len(df)
    assert result.dropna().abs().max() < 0.2


def test_boolean_ops_equivalent(df: pd.DataFrame) -> None:
    a = eval_boolean(df, "(close > sma(close, 20)) & (mom20 > 0)", BUILTIN_FACTORS)
    b = eval_boolean(df, "(close > sma(close, 20)) and (mom20 > 0)", BUILTIN_FACTORS)
    c = eval_boolean(df, "(close > sma(close, 20)) and not (mom20 <= 0)", BUILTIN_FACTORS)
    pd.testing.assert_series_equal(a, b)
    pd.testing.assert_series_equal(a, c)


def test_boolean_not_precedence(df: pd.DataFrame) -> None:
    """`not a > b` 语义 = `~(a > b)`（Python not 优先级低于比较运算）。"""
    a = eval_boolean(df, "not close > sma(close, 20)", BUILTIN_FACTORS)
    b = eval_boolean(df, "~(close > sma(close, 20))", BUILTIN_FACTORS)
    pd.testing.assert_series_equal(a, b)


def test_builtin_factor_direct(df: pd.DataFrame) -> None:
    result = eval_expr(df, "rsi14", BUILTIN_FACTORS)
    assert result.dropna().between(0, 100).all()


def test_factor_reference_chain(df: pd.DataFrame) -> None:
    base = FactorDef("base_x", "x", "close / close.shift(5) - 1")
    chained = FactorDef("chained_y", "y", "base_x * 2")
    factors = [base, chained]
    result = eval_expr(df, "chained_y", factors)
    direct = eval_expr(df, "(close / close.shift(5) - 1) * 2")
    assert result.iloc[-1] == pytest.approx(direct.iloc[-1])


def test_factor_cycle_detected(df: pd.DataFrame) -> None:
    a = FactorDef("loop_a", "a", "loop_b > 0")
    b = FactorDef("loop_b", "b", "loop_a > 0")
    with pytest.raises(ValueError, match="循环引用|层级过深"):
        eval_boolean(df, "loop_a", [a, b])


def test_validate_expression_errors(df: pd.DataFrame) -> None:
    assert validate_expression("close > xyz") is not None
    assert validate_expression("(close > 1") is not None
    assert validate_expression("mom20 > 0.01", BUILTIN_FACTORS) is None


def test_empty_expression_rejected(df: pd.DataFrame) -> None:
    with pytest.raises(ValueError):
        eval_boolean(df, "  ")


# ── 因子库扩充：全模板可求值 + 参数化 + 多语句 ──


def test_all_builtin_factors_evaluable(df: pd.DataFrame) -> None:
    """全部模板（技术面/基本面/行业板块）可在合成行情上求值。

    数据量 250→60 行，并排除慢速 rolling-apply 算子类因子，保证全量测试 < 30s。
    慢速算子（rank_ts/obv_slope/autocorr 等）单独验证。
    """
    small = df.iloc[:120].reset_index(drop=True)
    small["pe_ttm"] = np.linspace(10, 40, len(small))
    small["pb"] = np.linspace(1, 8, len(small))
    small["total_mv"] = np.linspace(100, 1000, len(small))
    small["roe"] = np.linspace(5, 25, len(small))
    small["revenue_yoy"] = np.linspace(-10, 40, len(small))
    small["profit_yoy"] = np.linspace(-5, 30, len(small))
    small["gross_margin"] = np.linspace(20, 60, len(small))
    small["net_margin"] = np.linspace(5, 30, len(small))
    small["debt_ratio"] = np.linspace(20, 60, len(small))
    small["roa"] = np.linspace(3, 15, len(small))
    small["assets_yoy"] = np.linspace(-5, 30, len(small))
    small["eps"] = np.linspace(1, 5, len(small))
    small["eps_yoy"] = np.linspace(-10, 40, len(small))
    small["ocf_per_share"] = np.linspace(0.5, 4, len(small))
    small["hs300_ret"] = np.linspace(-0.02, 0.02, len(small))
    slow_keys = {"rank_mom", "obv_slope", "autocorr"}
    for factor in BUILTIN_FACTORS:
        if factor.key in slow_keys:
            continue
        result = eval_factor(small, factor)
        assert len(result) == len(small), f"{factor.key} 长度不一致"


def test_slow_windowing_functions(df: pd.DataFrame) -> None:
    """rolling-apply 算子：小窗口抽查，不拖慢全量测试。"""
    small = df.iloc[:80].reset_index(drop=True)
    for key in ("rank_mom", "obv_slope", "autocorr"):
        factor = next((f for f in BUILTIN_FACTORS if f.key == key), None)
        assert factor is not None
        result = eval_factor(small, factor)
        assert len(result) == len(small)
        assert result.notna().any()


def test_builtin_groups_covered() -> None:
    groups = {f.group for f in BUILTIN_FACTORS}
    assert {"动量", "反转", "波动", "量价", "形态", "分布"} <= groups


def test_legacy_aliases_work(df: pd.DataFrame) -> None:
    for key in ("mom20", "vol20", "rsi14", "liquidity20", "amplitude5", "reversal20", "mom60"):
        factor = next((f for f in BUILTIN_FACTORS if f.key == key), None)
        assert factor is not None, f"兼容别名 {key} 缺失"
        assert eval_factor(df, factor).notna().any()


def test_param_decl_parse() -> None:
    params = parse_param_decl("N=20, M=60, S=2.0")
    assert [(p.key, p.default) for p in params] == [("N", 20), ("M", 60), ("S", 2.0)]
    with pytest.raises(ValueError):
        parse_param_decl("N20")


def test_parametrized_factor_render_and_eval(df: pd.DataFrame) -> None:
    factor = FactorDef(
        key="custom_mom",
        name="自定义动量",
        expression="close / close.shift({N}) - 1",
        params=(FactorParam("N", "回看期", 10),),
    )
    rendered = factor.render()
    assert "{N}" not in rendered
    result = eval_factor(df, factor)
    assert len(result) == len(df)
    direct = eval_expr(df, "close / close.shift(10) - 1")
    assert result.iloc[-1] == pytest.approx(direct.iloc[-1])


def test_multi_statement_expression(df: pd.DataFrame) -> None:
    result = eval_boolean(df, "x = sma(close, 20); close > x")
    assert result.dtype == bool
    assert result.sum() > 0


def test_advanced_functions(df: pd.DataFrame) -> None:
    checks = {
        "parkinson_vol(high, low, 20)": lambda s: s.notna().any(),
        "garman_klass_vol(open, high, low, close, 20)": lambda s: s.notna().any(),
        "amihud(close, amount, 20)": lambda s: (s.dropna() > 0).all(),
        "zscore(close, 20)": lambda s: s.notna().any(),
        "rolling_corr(close, volume, 20)": lambda s: s.abs().max() <= 1.0001,
        "autocorr(close.pct_change(), 20)": lambda s: s.abs().max() <= 1.0001,
        "high_pos(close, 60)": lambda s: (s.dropna() <= 1.0001).all(),
        "vol_ratio(volume, 20)": lambda s: s.notna().any(),
        "obv_slope(close, volume, 20)": lambda s: s.notna().any(),
        "vwap_dev(close, amount, volume, 20)": lambda s: s.notna().any(),
    }
    for expr, check in checks.items():
        result = eval_expr(df, expr)
        assert check(result), f"{expr} 结果异常"


def _mk_frame(seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    n = 60
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0.001, 0.02, n))))
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": rng.uniform(1e6, 5e6, n),
            "amount": rng.uniform(1e8, 1e10, n),
        }
    )


def test_interpreter_reuse_keeps_asteval_builtins() -> None:
    """同一表达式二次求值（解释器缓存复用）不得丢失 asteval 内置函数。

    回归：复用时整体替换 symtable 曾使白名单外内置函数（如 round）
    从第二次求值起 NameError，结果随缓存状态漂移。
    """
    expr = "round(close)"
    expected = [round(f["close"].iloc[-1]) for f in (_mk_frame(1), _mk_frame(2), _mk_frame(3))]
    for seed, want in zip([1, 2, 3], expected):
        result = eval_expr(_mk_frame(seed), expr)
        assert len(result) == 60
        assert result.iloc[-1] == pytest.approx(want)
