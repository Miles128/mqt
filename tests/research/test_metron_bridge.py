"""MQT × Metron 桥接测试：字段映射、标签隔离、进程隔离、失败兜底。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from mqt.research.metron_bridge import (  # noqa: E402
    META_COLS,
    metron_python,
    metron_spec,
    run_metron,
    select_features,
    validate_spec,
)


@pytest.fixture
def panel() -> pd.DataFrame:
    rng = np.random.default_rng(7)
    dates = pd.date_range("2020-01-31", "2026-10-31", freq="ME").strftime("%Y-%m-%d").tolist()
    syms = ["000001", "600519", "300750"]
    rows = []
    for d in dates:
        for s in syms:
            f1, f2 = rng.normal(), rng.normal()
            rows.append(
                dict(
                    date=d,
                    symbol=s,
                    f1=f1,
                    f2=f2,
                    fwd_ret=0.01 * f1 + rng.normal(scale=0.02),
                    label_end=None,
                    exec_buy_ok=True,
                    exec_sell_ok=True,
                )
            )
    return pd.DataFrame(rows)


def test_meta_cols_never_features(panel: pd.DataFrame) -> None:
    feats = select_features(panel)
    assert "fwd_ret" not in feats
    assert "label_end" not in feats
    assert "exec_buy_ok" not in feats
    assert "date" not in feats
    assert set(feats) == {"f1", "f2"}


def test_explicit_feature_leak_blocked(panel: pd.DataFrame) -> None:
    with pytest.raises(ValueError, match="标签/元数据"):
        select_features(panel, ["f1", "fwd_ret"])
    with pytest.raises(ValueError, match="不存在"):
        select_features(panel, ["no_such_col"])


def test_spec_panel_semantics(panel: pd.DataFrame) -> None:
    spec = metron_spec(panel, train_min=30, val_size=10, test_size=10)
    ds, sp = spec["dataset"], spec["split"]
    assert ds["time_col"] == "date"
    assert ds["entity_col"] == "symbol"
    assert ds["outcome"] == "fwd_ret"
    assert "fwd_ret" not in ds["features"]
    assert sp["kind"] == "rolling_origin"
    assert "grouped_kfold" not in sp["kind"]


def test_spec_rejects_short_time_axis(panel: pd.DataFrame) -> None:
    with pytest.raises(ValueError, match="时间点不足"):
        metron_spec(panel.head(60), train_min=30, val_size=10, test_size=30)


def test_spec_validates_against_metron_contract(panel: pd.DataFrame) -> None:
    """L3：MQT 侧用 Metron 原始契约校验，字段改名立刻炸。"""
    spec = metron_spec(panel, train_min=30, val_size=10, test_size=10)
    assert spec["capabilities"]["allow_persistence"] is False
    assert spec["capabilities"]["allow_network"] is False
    assert "step" not in spec["split"]  # 旧字段已废弃，不得靠 pydantic 静默吞掉
    # 反向验证：构造一个 Metron 契约不认识的字段必须报错。
    bad = json.loads(json.dumps(spec))
    bad["dataset"]["outcome"] = "fwd_ret"
    bad["dataset"]["features"] = ["fwd_ret"]  # 契约层禁止标签泄漏
    with pytest.raises(Exception, match="标签泄漏"):
        validate_spec(bad)


def test_metron_python_exists() -> None:
    py = metron_python()
    assert py.exists(), f"Metron venv 不存在: {py}"


@pytest.mark.slow
def test_end_to_end_bridge(panel: pd.DataFrame) -> None:
    """真跑一次 subprocess 链路。CI 无 Metron venv 时跳过。"""
    try:
        metron_python()
    except FileNotFoundError:
        pytest.skip("Metron venv 未配置")
    out = run_metron(
        panel,
        name="bridge_test",
        train_min=30,
        val_size=10,
        test_size=10,
        max_trials=6,
    )
    assert out["summary"]["status"] == "passed"
    assert out["summary"]["family"]
    assert "Metron 模型选择报告" in out["report_md"]
    assert out["result"]["request_name"] == "bridge_test"
    assert "MQT 因子模型选择 · bridge_test" in out["report_md"]
    # 临时目录已清理，只有显式 out_dir 才保留。
    assert out["out_dir"] is None
