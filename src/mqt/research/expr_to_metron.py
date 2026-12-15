"""Qlib 式表达式 → Metron 特征集。

MQT 已有完整的表达式引擎（251 内置因子、依赖解析、公共子表达式、缓存），
不重写解析器。本模块做两件事：
1. 把表达式字符串 / FactorDef 列表求值成特征列，拼进面板；
2. 调用 Metron 的准入检查（进程内，纯函数，无版本冲突风险），
   把通过的特征集交给 run_metron。

为什么要准入检查：表达式可以无限生成候选因子，若不设门禁，
「搜 300 个表达式挑 IC 最高」本身就是选择层过拟合——Metron 的核心敌人。

用法：
    from mqt.research.expr_to_metron import eval_expressions, run_expr_metron
    panel = build_panel_cached(...)
    out = run_expr_metron(panel, expressions=["mom", "rank(close)"])
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from mqt.expressions.engine import eval_expr
from mqt.expressions.factors_registry import builtin_factors
from mqt.research.metron_bridge import META_COLS, run_metron

# Metron 的 features.py 是纯函数模块，无三方依赖冲突。
# 仍用子进程导入以彻底隔离两个 venv（pandas 3 vs pandas 2）。
_DEFAULT_METRON_ROOT = Path.home() / "Documents" / "My Projects" / "Metron"


def _metron_root(root: Path | None = None) -> Path:
    import os

    return root or Path(os.environ.get("METRON_ROOT", str(_DEFAULT_METRON_ROOT)))


def builtin_expression(key: str) -> str:
    for f in builtin_factors():
        if f.key == key:
            return f.expression
    raise KeyError(f"未知内置因子 {key!r}")


def eval_expressions(
    bars: pd.DataFrame,
    expressions: list[str],
    *,
    prefix: str = "expr_",
    drop_invalid: bool = True,
) -> pd.DataFrame:
    """在单只股票的 bars 上求值表达式，返回 (原列 + 表达式列)。

    bars 需含表达式引用的基础列（close/volume/...）。
    失败的表达式：drop_invalid=True 时跳过并告警，False 时抛错。
    不做前向填充——表达式算不出来的地方就是缺失。
    """
    out = bars.copy()
    for i, expr in enumerate(expressions):
        name = f"{prefix}{i}"
        try:
            series = eval_expr(bars, expr)
            if len(series) != len(bars):
                raise ValueError(f"长度不符 {len(series)} != {len(bars)}")
            out[name] = pd.to_numeric(series, errors="coerce").to_numpy()
        except Exception as exc:
            if not drop_invalid:
                raise
            print(f"[expr_to_metron] 表达式 {expr!r} 求值失败，跳过: {exc}")
    return out


def _audit_via_subprocess(
    df: pd.DataFrame, features: list[str], outcome: str, root: Path
) -> dict:
    """调 Metron venv 跑 features.audit_features，返回 JSON。"""
    import json
    import os
    import subprocess
    import tempfile

    py_env = os.environ.get("METRON_PYTHON")
    py = Path(py_env) if py_env else root / ".venv" / "bin" / "python"
    if not py.exists():
        raise FileNotFoundError(f"Metron 解释器不存在: {py}")

    with tempfile.TemporaryDirectory(prefix="mqt-expr-audit-") as td:
        work = Path(td)
        csv, out = work / "f.csv", work / "audit.json"
        df[features].to_csv(csv, index=False)
        code = (
            "import json,sys,pandas as pd;"
            f"sys.path.insert(0,{str(root)!r});"
            "from metron.features import audit_features;"
            f"d=pd.read_csv({str(csv)!r});"
            f"a=audit_features(d,{features!r},outcome={outcome!r});"
            f"open({str(out)!r},'w').write(json.dumps("
            "{'accepted':a.accepted,'rejected':a.rejected,'warnings':a.warnings}))"
        )
        proc = subprocess.run([str(py), "-c", code], capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError(f"Metron 准入检查失败: {proc.stderr[-800:]}")
        return json.loads(out.read_text(encoding="utf-8"))


def prepare_expression_panel(
    panel: pd.DataFrame,
    expressions: list[str] | None = None,
    *,
    outcome: str = "fwd_ret",
    metron_root: Path | None = None,
) -> tuple[pd.DataFrame, list[str]]:
    """把表达式求值结果接进 Metron 面板，并做特征准入。

    这里假设 panel 已经由 MQT 的 build_panel_cached 生成（含 date/symbol/fwd_ret）。
    expressions 为额外要追加的表达式；不传则用 panel 现有数值列。
    """
    df = panel.copy()
    if expressions:
        # 面板是长表（date×symbol），表达式要按 symbol 分组逐股求值，
        # 先按 symbol、date 排序保证 shift/rolling 语义正确。
        pieces = []
        for sym, g in df.groupby("symbol", sort=False):
            g = g.sort_values("date")
            pieces.append(eval_expressions(g, expressions))
        df = pd.concat(pieces, ignore_index=True)

    candidates = [c for c in df.columns if c not in META_COLS]
    root = _metron_root(metron_root)
    audit = _audit_via_subprocess(df, candidates, outcome, root)

    if audit["rejected"]:
        print(f"[expr_to_metron] 准入拒绝 {len(audit['rejected'])} 列: {audit['rejected']}")
    if audit["warnings"]:
        print(f"[expr_to_metron] 警告 {len(audit['warnings'])} 列: {audit['warnings']}")
    if not audit["accepted"]:
        raise ValueError("所有表达式特征都被准入检查拒绝，没有可研究的特征")
    return df, audit["accepted"]


def run_expr_metron(
    panel: pd.DataFrame,
    expressions: list[str] | None = None,
    *,
    name: str = "expr_factor_select",
    metron_root: Path | None = None,
    **kwargs,
) -> dict:
    """表达式 → 准入 → Metron 研究，一步到位。"""
    df, features = prepare_expression_panel(
        panel, expressions, metron_root=metron_root
    )
    return run_metron(
        df,
        name=name,
        features=features,
        metron_root=metron_root,
        **kwargs,
    )
