"""默认 v7 快照的只读输入、API 口径和跨进程结果门禁。"""

import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from mqt.api.routes import mining_signals
from mqt.db.models import Base, UniverseStock

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_regime_snapshot.py"
_spec = importlib.util.spec_from_file_location("regime_snapshot", _SCRIPT)
evidence = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(evidence)


def test_default_snapshot_freezes_pool_and_pb_without_writing_source(tmp_path):
    source = tmp_path / "source.db"
    engine = create_engine(f"sqlite:///{source}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([UniverseStock(symbol=f"{i:06d}", name="普通股票", market="A") for i in range(60)])
        db.add(UniverseStock(symbol="000099", name="*ST 排除", market="A"))
        db.commit()
    engine.dispose()
    before = evidence.sha256(source)
    out = tmp_path / "snapshot"
    manifest = evidence.freeze(source, out, 60)
    assert evidence.sha256(source) == before
    assert len(manifest["symbols"]) == 60
    assert "000099" not in manifest["symbols"]
    assert manifest["request"]["top_k"] == 30
    assert manifest["panel_policy"]["fundamental_cols"] == ["pb"]
    assert {"pb", "vol20", "vol", "market_cap"} <= {f["key"] for f in manifest["factor_definitions"]}
    assert all(evidence.sha256(out / name) == digest for name, digest in manifest["files"].items())
    with pytest.raises(ValueError, match="非空"):
        evidence.freeze(source, out, 60)
    (out / manifest["parts"][0]["bars"]).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="哈希不一致"):
        evidence.compute(out, manifest)


def test_snapshot_evaluation_matches_api_weights_costs_and_index(monkeypatch):
    rng = np.random.default_rng(20)
    dates = pd.bdate_range("2023-12-29", periods=10, freq="BME")
    rows = []
    for day in dates:
        for i in range(60):
            value = rng.normal()
            rows.append({"symbol": f"{i:06d}", "date": day,
                         "label_end": day + pd.offsets.BDay(5),
                         "fwd_ret": value * 0.02 + rng.normal(scale=0.01), "signal": value,
                         "vol20": 0.4, "liquidity": 1.0})
    panel = pd.DataFrame(rows)
    bench = pd.DataFrame({"symbol": "000300", "date": pd.bdate_range("2023-01-02", periods=650),
                          "close": np.linspace(100, 160, 650)})
    total = bench.assign(symbol="H00300", close=bench["close"] * np.linspace(1, 1.1, 650))
    factor = {"key": "signal", "name": "signal", "expression": "signal"}
    req = mining_signals.RegimeComboRequest(three_state=True, bull_keys=["signal"],
                                           bear_keys=["signal"], chop_keys=["signal"], async_run=False)
    manifest = {"request": req.model_dump(), "factor_definitions": [factor],
                "bull_keys": ["signal"], "bear_keys": ["signal"], "chop_keys": ["signal"],
                "regime_policy": {"ma_window": 200, "band_pct": 0.02, "confirm_days": 3},
                "scenarios": [1_000_000.0]}
    from mqt.expressions.engine import FactorDef

    monkeypatch.setattr(mining_signals, "universe_symbols", lambda *a, **k: [])
    monkeypatch.setattr(mining_signals, "resolve_factors", lambda *a: ([FactorDef(**factor)], []))
    monkeypatch.setattr(mining_signals, "get_cross_panel", lambda *a, **k: panel.copy())
    monkeypatch.setattr(mining_signals, "_merge_lhb_to_panel", lambda db, panel, *a, **k: panel)
    monkeypatch.setattr("mqt.data.warehouse.get_bars", lambda db, symbol, **k:
                        (total if symbol == "H00300" else bench).to_dict("records"))

    class ReadOnlyDB:
        def scalar(self, *_args, **_kwargs):
            return True

    expected = mining_signals._compute_regime_combo(ReadOnlyDB(), req)
    actual = evidence.evaluate(panel, pd.concat([bench, total]), manifest)
    scenario = actual["scenarios"]["1000000"]
    assert actual["label_timing"] == expected["label_timing"]
    for state in ("bull", "bear", "chop"):
        assert {k: round(v, 4) for k, v in actual["weights"][state].items()} == expected[f"{state}_weights"]
    for key in ("months", "metrics", "metrics_monthly", "monthly", "cost_model"):
        assert scenario[key] == expected[key]


def test_verify_rejects_changed_result_and_preserves_original_evidence(tmp_path, monkeypatch):
    manifest = {"source_sha256": "code-version"}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    baseline = tmp_path / "verification.json"
    baseline.write_text(json.dumps({"result_sha256": "old-result"}))
    original = baseline.read_bytes()
    monkeypatch.setattr(evidence, "code_hash", lambda: "code-version")
    monkeypatch.setattr(evidence, "compute", lambda *_args: {"result": 42})
    monkeypatch.setattr("sys.argv", [str(_SCRIPT), "--out", str(tmp_path), "--verify"])
    with pytest.raises(ValueError, match="已存复现证据"):
        evidence.main()
    assert baseline.read_bytes() == original
    assert not (tmp_path / "verification-latest.json").exists()


def test_verify_requires_prior_result(tmp_path, monkeypatch):
    (tmp_path / "manifest.json").write_text(json.dumps({"source_sha256": "code-version"}))
    monkeypatch.setattr(evidence, "code_hash", lambda: "code-version")
    monkeypatch.setattr("sys.argv", [str(_SCRIPT), "--out", str(tmp_path), "--verify"])
    with pytest.raises(ValueError, match="缺少首次复现结果"):
        evidence.main()
