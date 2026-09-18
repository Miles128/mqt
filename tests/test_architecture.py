"""架构分层守护：防止反向依赖（业务逻辑回流路由层）。

分层约定（单向）：
    api → research → data → db / expressions
即：data 不得依赖 api/research；research 不得依赖 api；
db 与 expressions 属底座，不得依赖上层。

背景：路由层曾膨胀到 1100+ 行（业务逻辑塞进 handler）。此测试把分层变成
可执行的约束，而非口头约定。
"""

from __future__ import annotations

import ast
import pathlib

_SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "mqt"

# 包前缀 → 禁止导入的包前缀
_FORBIDDEN: dict[str, tuple[str, ...]] = {
    "mqt.data": ("mqt.api", "mqt.research"),
    "mqt.research": ("mqt.api",),
    "mqt.expressions": ("mqt.api", "mqt.research", "mqt.data"),
    "mqt.db": ("mqt.api", "mqt.research", "mqt.data"),
}


def _module_name(path: pathlib.Path) -> str:
    rel = path.relative_to(_SRC.parent).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _imports(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text())
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
    return out


def test_no_reverse_layer_dependencies() -> None:
    violations: list[str] = []
    for path in sorted(_SRC.rglob("*.py")):
        module = _module_name(path)
        for prefix, banned in _FORBIDDEN.items():
            if module == prefix or module.startswith(prefix + "."):
                for imported in _imports(path):
                    for b in banned:
                        if imported == b or imported.startswith(b + "."):
                            violations.append(f"{module} → {imported}")
    assert not violations, "存在反向分层依赖：\n" + "\n".join(violations)


def test_routes_do_not_import_session_directly() -> None:
    """路由层用 Depends(get_session)，不自行开 SessionLocal（避免泄漏/绕过注入）。"""
    routes = _SRC / "api" / "routes"
    offenders = [
        str(p.relative_to(_SRC))
        for p in sorted(routes.rglob("*.py"))
        if any(i.endswith("SessionLocal") for i in _imports(p))
    ]
    assert not offenders, f"路由层不应直接导入 SessionLocal：{offenders}"


def test_no_duplicate_ic_implementations() -> None:
    """截面 IC 只在 kernels 实现一次：其他模块不得内联 Spearman 计算。

    否则会重现"4 份 IC 副本、口径可能漂移"的历史问题。
    """
    markers = ("x - x.mean()", "xm * xm", "xv - xv.mean()")
    offenders = []
    for path in sorted((_SRC / "research").rglob("*.py")):
        if path.name == "kernels.py":
            continue
        text = path.read_text()
        if any(m in text for m in markers):
            offenders.append(str(path.relative_to(_SRC)))
    assert not offenders, f"截面 IC 出现重复内联实现（应走 kernels）：{offenders}"


def test_ic_consumers_use_kernel() -> None:
    """IC 消费方必须引用内核，而非各自实现。"""
    consumers = {
        "research/ic_report.py": "cross_sectional_ic",
        "research/factor_timing.py": "cross_sectional_ic",
        "research/factor_refine.py": "cross_sectional_ic",
    }
    for rel, symbol in consumers.items():
        text = (_SRC / rel).read_text()
        assert symbol in text, f"{rel} 未使用内核 {symbol}"
