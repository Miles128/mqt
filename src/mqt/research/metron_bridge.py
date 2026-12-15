"""MQT × Metron 桥接：把因子面板交给 Metron 做受约束模型选择。

分工：
- MQT 负责数据（panel_builder 全市场截面）与回测（vectorbt）。
- Metron 负责回答「这批因子里哪个预测模型最稳健，是不是搜出来的运气」。
- 两边 venv 的 pandas 版本不同（MQT 3.x / Metron 2.x），必须 subprocess 隔离，
  用 CSV + YAML + JSON 交换，绝不 import metron 到 MQT 进程。

硬边界：
- 面板的 fwd_ret 是未来收益标签，作为 outcome，绝不进 features。
- label_end / exec_buy_ok / exec_sell_ok 是执行约束元数据，不进 features。
- 时间列按 Panel 的 date 原样传给 Metron；切分由 Metron core 按时间点做，
  不用 MQT 的随机 K-fold，避免同截面股票被拆到 train/val 两侧。

用法：
    from mqt.research.metron_bridge import run_metron, metron_spec
    df = build_panel(...)                      # (date, symbol, fwd_ret, <factors>)
    result = run_metron(df, name="my_factor_select")
    print(result["summary"]["family"], result["report_md"][:500])
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path
from types import ModuleType

import pandas as pd
import yaml

# 元数据列：既不是因子也不是标签，Metron 不得当特征用。
META_COLS = {"date", "symbol", "fwd_ret", "label_end", "exec_buy_ok", "exec_sell_ok"}

DEFAULT_METRON_ROOT = Path.home() / "Documents" / "My Projects" / "Metron"


def _metron_root(metron_root: Path | None = None) -> Path:
    return metron_root or Path(os.environ.get("METRON_ROOT", str(DEFAULT_METRON_ROOT)))


def metron_python(metron_root: Path | None = None) -> Path:
    """Metron 的解释器。优先用环境变量覆盖，便于 CI / 换路径。"""
    root = _metron_root(metron_root)
    env_py = os.environ.get("METRON_PYTHON")
    py = Path(env_py) if env_py else root / ".venv" / "bin" / "python"
    if not py.exists():
        raise FileNotFoundError(f"Metron 解释器不存在: {py}；设 METRON_PYTHON 或 METRON_ROOT")
    return py


@lru_cache(maxsize=4)
def _load_contracts(root_str: str) -> ModuleType:
    """按文件路径加载 Metron 契约模块（纯 Pydantic，不 import metron 包）。

    MQT 与 Metron 的 pandas 版本不同，不能 import metron。契约层零 pandas、
    零 IO，单独加载安全。字段改名/删除 → MQT 测试立刻炸，而不是跑到一半才炸。
    """
    path = Path(root_str) / "metron" / "contracts.py"
    if not path.exists():
        raise FileNotFoundError(f"Metron 契约不存在: {path}；设 METRON_ROOT")
    spec = importlib.util.spec_from_file_location("metron_contracts_shared", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"加载 Metron 契约失败: {path}")
    module = importlib.util.module_from_spec(spec)
    # Pydantic 前向引用（ResearchResult.band_results）靠 sys.modules 解析命名空间。
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(spec.name, None)
        raise
    return module


def validate_spec(spec: dict, metron_root: Path | None = None) -> dict:
    """用 Metron 的原始 ResearchRequest 校验 spec，返回规范化后的 dict。"""
    contracts = _load_contracts(str(_metron_root(metron_root)))
    request = contracts.ResearchRequest.model_validate(spec)
    return request.model_dump(mode="json")


def select_features(df: pd.DataFrame, features: list[str] | None = None) -> list[str]:
    """从面板挑因子列。显式清单优先，否则取所有非元数据数值列。"""
    if features is not None:
        missing = [c for c in features if c not in df.columns]
        if missing:
            raise ValueError(f"特征列不存在: {missing}")
        leaked = [c for c in features if c in META_COLS]
        if leaked:
            raise ValueError(f"特征含标签/元数据列（禁止）: {leaked}")
        return features
    out = [
        c
        for c in df.columns
        if c not in META_COLS and pd.api.types.is_numeric_dtype(df[c])
    ]
    if not out:
        raise ValueError("面板中没有可用的数值因子列")
    return out


def metron_spec(
    df: pd.DataFrame,
    *,
    name: str = "mqt_factor_select",
    features: list[str] | None = None,
    outcome: str = "fwd_ret",
    max_trials: int = 20,
    train_min: int = 24,
    val_size: int = 6,
    test_size: int = 6,
    families: list[str] | None = None,
) -> dict:
    """把面板信息转成 ResearchRequest 字典。

    train_min / val_size / test_size 单位是「时间点数」不是行数：
    Metron 的面板切分按 date 分组，同一截面的所有股票同进同一段。
    """
    feats = select_features(df, features)
    if outcome not in df.columns:
        raise ValueError(f"标签列 {outcome!r} 不在面板里")
    if outcome in feats:
        raise ValueError("标签泄漏：outcome 出现在 features")
    if df[outcome].isna().all():
        raise ValueError(f"标签列 {outcome!r} 全为缺失——标签尚未到期，不能跑研究")

    dates = sorted(df["date"].dropna().astype(str).unique())
    if len(dates) < train_min + val_size + test_size:
        raise ValueError(
            f"截面时间点不足：{len(dates)} < {train_min}+{val_size}+{test_size}。"
            "Metron 用滚动起点按时间切分，不能按行硬凑。"
        )

    spec = {
        "name": name,
        "display_name": f"MQT 因子模型选择 · {name}",
        "research_question": "给定 MQT 因子面板，在受约束模型空间里选最稳健的预测模型，并防止选择层过拟合",
        "domain": "quant_factor",
        "dataset": {
            "uri": "injected:mqt_panel",
            "status": "ready",
            "frequency": "monthly",
            "time_col": "date",
            "entity_col": "symbol",
            "outcome": outcome,
            "features": feats,
            "cities": [],
            "notes": "MQT panel_builder 输出；fwd_ret 为未来收益标签，执行约束元数据未进特征。",
        },
        "split": {
            "kind": "rolling_origin",
            "train_min": train_min,
            "val_size": val_size,
            "test_size": test_size,
            "purge": 0,
            "embargo": 0,
        },
        "search": {
            "families": families or ["naive_mean", "ridge", "entity_fe", "ar", "arx"],
            "max_trials": max_trials,
            "penalty": "bic",
            "penalty_weight": 0.15,
        },
        "capabilities": {"allow_persistence": False, "allow_network": False},
    }
    # L3 契约共享：字段拼错/改名立刻在 MQT 侧报错，不再靠 subprocess 后端兜底。
    return validate_spec(spec)


def run_metron(
    df: pd.DataFrame,
    *,
    name: str = "mqt_factor_select",
    features: list[str] | None = None,
    metron_root: Path | None = None,
    out_dir: Path | None = None,
    timeout: int = 600,
    **spec_kwargs,
) -> dict:
    """跑一次 Metron 研究，返回 {summary, result, report_md, out_dir}。

    不落盘到 MQT 仓库（除非调用方给 out_dir）；默认临时目录跑完即删。
    报告要归档时显式传 out_dir，如 Path("data/research-evidence/metron-<name>")。
    """
    spec = metron_spec(df, name=name, features=features, **spec_kwargs)
    root = metron_root or Path(os.environ.get("METRON_ROOT", str(DEFAULT_METRON_ROOT)))
    py = metron_python(root)

    own_temp = out_dir is None
    tmp = tempfile.TemporaryDirectory(prefix="mqt-metron-") if own_temp else None
    work = Path(tmp.name) if tmp else Path(out_dir)
    work.mkdir(parents=True, exist_ok=True)

    try:
        # 未到期标签（最新截面的 fwd_ret 常为 NaN）必须显式丢弃。
        # core 不做缺失填充，bridge 也不能静默填 0——那等于伪造收益。
        needed = ["date", "symbol", spec["dataset"]["outcome"], *spec["dataset"]["features"]]
        clean = df[needed].replace([float("inf"), float("-inf")], pd.NA).dropna()
        n_dropped = len(df) - len(clean)
        if n_dropped:
            print(f"[metron_bridge] 丢弃 {n_dropped}/{len(df)} 行缺失/无穷值（多为未到期标签）")
        if clean.empty:
            raise ValueError("清洗后面板为空——没有可用于研究的完整样本")
        # 极端收益会让 RMSE 被单点主导。不 clip（那是掩盖数据错误），只告警。
        outcome = spec["dataset"]["outcome"]
        extreme = clean[outcome].abs() > 5.0  # 单截面收益 >500% 视为异常
        if extreme.any():
            print(
                f"[metron_bridge] 警告: {int(extreme.sum())} 行 |{outcome}|>5 "
                f"(max={clean[outcome].abs().max():.1f})，可能是新股/复权异常；未做裁剪"
            )

        spec_path = work / "spec.yaml"
        csv_path = work / "panel.csv"
        spec_path.write_text(yaml.safe_dump(spec, allow_unicode=True), encoding="utf-8")
        # 只写 Metron 契约需要的列，避免把 MQT 的元数据/大对象带过去。
        clean.to_csv(csv_path, index=False)

        proc = subprocess.run(
            [
                str(py),
                str(root / "runners" / "bridge_run.py"),
                "--spec", str(spec_path),
                "--csv", str(csv_path),
                "--out", str(work),
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"Metron 退出码 {proc.returncode}: {proc.stderr[-1200:] or proc.stdout[-1200:]}"
            )
        lines = [ln for ln in proc.stdout.strip().splitlines() if ln.startswith("{")]
        if not lines:
            raise RuntimeError(f"Metron 没返回 JSON 摘要: {proc.stdout[-500:]}")
        summary = json.loads(lines[-1])
        result = json.loads((work / "result.json").read_text(encoding="utf-8"))
        report_md = (work / "report.md").read_text(encoding="utf-8")
        return {
            "summary": summary,
            "result": result,
            "report_md": report_md,
            "out_dir": None if own_temp else str(work),
        }
    finally:
        if tmp is not None:
            tmp.cleanup()
