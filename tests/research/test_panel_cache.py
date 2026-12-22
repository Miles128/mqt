"""因子面板持久化缓存测试（临时 SQLite，隔离真实库）。"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.db.models import Bar, Base, UniverseStock
from mqt.expressions.engine import FactorDef
from mqt.research import cross_section as cs


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/cache_test.db")
    from mqt.db.models import CacheBase

    Base.metadata.create_all(engine)
    CacheBase.metadata.create_all(engine)  # 缓存表与主表同临时库（测试隔离）
    test_session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    import mqt.db.cache as db_cache
    import mqt.db.session as db_session

    monkeypatch.setattr(db_session, "SessionLocal", test_session)
    monkeypatch.setattr(db_cache, "CacheSessionLocal", test_session)
    monkeypatch.setattr(db_cache, "_schema_ready", True)

    session = test_session()
    rng = np.random.default_rng(42)
    for sym in ("S1", "S2"):
        session.add(UniverseStock(symbol=sym, name=sym, last_bar_date=date(2024, 12, 31)))
        dates = pd.bdate_range("2022-01-03", "2024-12-31")
        close = 10 + np.cumsum(rng.normal(0, 0.2, len(dates)))
        for i, d in enumerate(dates):
            session.add(
                Bar(
                    symbol=sym,
                    date=d.date(),
                    open=float(close[i] - 0.1),
                    high=float(close[i] + 0.3),
                    low=float(close[i] - 0.3),
                    close=float(close[i]),
                    volume=1e6,
                    amount=1e7,
                    adjust="qfq",
                )
            )
    session.commit()
    session.close()
    return test_session


FACTORS = [
    FactorDef("mom", "动量", "close / close.shift(20) - 1"),
    FactorDef("vol", "波动率", "close.pct_change().rolling(20).std()"),
]


def test_cache_roundtrip_equality(db) -> None:
    """二次调用应命中缓存，结果与首次完全一致。"""
    p1 = cs.build_panel_cached(["S1", "S2"], FACTORS, start="20230101", horizon=20)
    p2 = cs.build_panel_cached(["S1", "S2"], FACTORS, start="20230101", horizon=20)
    assert p1 is not None and p2 is not None
    assert len(p1) == len(p2)
    pd.testing.assert_frame_equal(p1, p2)
    assert p1["mom"].notna().sum() > 0, "因子列应有计算值"
    assert {"exec_buy_ok", "exec_sell_ok"} <= set(p2.columns), "缓存命中面板应保留执行约束列"


def test_cache_miss_on_new_params(db) -> None:
    """参数变化（horizon/start/因子集）→ 指纹不同 → 重新计算。"""
    p1 = cs.build_panel_cached(["S1", "S2"], FACTORS, start="20230101", horizon=20)
    p2 = cs.build_panel_cached(["S1", "S2"], FACTORS, start="20230101", horizon=40)
    assert p1 is not None and p2 is not None
    assert len(p1) == len(p2)


def test_stale_incremental_recompute(db) -> None:
    """universe.last_bar_date 推进 → 该 symbol 增量重算（其余命中）。"""
    p1 = cs.build_panel_cached(["S1", "S2"], FACTORS, start="20230101", horizon=20)
    session = db()
    s1 = session.get(UniverseStock, "S1")
    s1.last_bar_date = date(2025, 1, 31)
    session.commit()
    session.close()

    p2 = cs.build_panel_cached(["S1", "S2"], FACTORS, start="20230101", horizon=20)
    assert p1 is not None and p2 is not None
    assert len(p2) >= len(p1), "S1 数据推进后应有更多月末截面"


def test_refresh_force_recompute(db) -> None:
    """refresh=True → 全部重算并回写缓存。"""
    p1 = cs.build_panel_cached(["S1", "S2"], FACTORS, start="20230101", horizon=20)
    p2 = cs.build_panel_cached(["S1", "S2"], FACTORS, start="20230101", horizon=20, refresh=True)
    assert p1 is not None and p2 is not None
    pd.testing.assert_frame_equal(p1, p2)


def test_pack_unpack_roundtrip() -> None:
    """PanelRow → BLOB → PanelRow 无损（含 None 缺失值）。"""
    row = cs.PanelRow(
        symbol="S1",
        dates=["2023-01-31", "2023-02-28"],
        factor_values={"mom": [0.5, None], "vol": [None, 0.3]},
        forward_returns=[0.01, None],
        exec_buy_ok=[True, False],
        exec_sell_ok=[False, True],
    )
    dates_json, values_blob, forward_blob = cs._panel_row_pack(row, ["mom", "vol"])
    restored = cs._panel_row_unpack("S1", dates_json, values_blob, forward_blob, ["mom", "vol"])
    assert restored.dates == row.dates
    assert restored.exec_buy_ok == [True, False]
    assert restored.exec_sell_ok == [False, True]
    # v7 缓存保留原始计算精度。
    for key in row.factor_values:
        for a, b in zip(restored.factor_values[key], row.factor_values[key]):
            if b is None:
                assert a is None
            else:
                assert a == b
    for a, b in zip(restored.forward_returns, row.forward_returns):
        if b is None:
            assert a is None
        else:
            assert a == b


def test_params_fp_deterministic() -> None:
    fp1 = cs._params_fp(20, ["a", "b"])
    fp2 = cs._params_fp(20, ["b", "a"])
    fp3 = cs._params_fp(40, ["a", "b"])
    assert fp1 == fp2, "因子键顺序不应影响指纹"
    assert fp1 != fp3, "参数变化应改变指纹"
    assert len(fp1) == 16


def test_params_fp_sensitive_to_expression() -> None:
    """用户编辑自定义因子表达式（key 不变）应改变指纹，避免命中旧缓存。"""
    fp1 = cs._params_fp(20, ["mom=rsi(close,14)"])
    fp2 = cs._params_fp(20, ["mom=rsi(close,7)"])
    assert fp1 != fp2


def test_history_correction_recomputes_cached_panel(db) -> None:
    from mqt.data.warehouse import upsert_bars

    before = cs.build_panel_cached(["S1"], FACTORS, start="20230101", horizon=20)
    with db() as session:
        row = session.get(Bar, ("S1", date(2024, 6, 28)))
        corrected = row.to_dict()
        corrected["close"] *= 2
        upsert_bars(session, "S1", [corrected])
    stats = {}
    after = cs.build_panel_cached(["S1"], FACTORS, start="20230101", horizon=20, stats=stats)
    assert stats["hit"] == 0 and stats["computed"] == 1
    assert not before["mom"].equals(after["mom"])


def test_cache_preserves_exact_values_near_rank_ties(db, monkeypatch) -> None:
    from mqt.research import panel_cache

    row = cs.PanelRow("S1", ["2023-01-31"], {"mom": [1.00000001]},
                      [0.01000000001], ["2023-02-28"])
    monkeypatch.setattr(panel_cache, "_compute_rows", lambda *a, **k: [row])
    factors = [FactorDef("mom", "动量", "close")]
    cold = cs.build_panel_cached(["S1"], factors)
    warm = cs.build_panel_cached(["S1"], factors)
    pd.testing.assert_frame_equal(cold, warm, check_exact=True)


def test_partial_cache_update_keeps_requested_stock_order(db) -> None:
    cold = cs.build_panel_cached(["S1", "S2"], FACTORS, start="20230101")
    with db() as session:
        session.get(UniverseStock, "S1").last_bar_date = date(2025, 1, 31)
        session.commit()
    partial = cs.build_panel_cached(["S1", "S2"], FACTORS, start="20230101")
    pd.testing.assert_frame_equal(cold, partial, check_exact=True)


def test_legacy_float32_cache_is_readable() -> None:
    import json

    dates = ["2023-01-31", "2023-02-28"]
    values = np.array([[0.5], [np.nan]], dtype=np.float32).tobytes()
    forward = np.array([0.01, np.nan], dtype=np.float32).tobytes()
    for metadata in (dates, {"dates": dates, "label_ends": ["2023-02-28", None]}):
        row = cs._panel_row_unpack("S1", json.dumps(metadata), values, forward, ["mom"])
        assert row.factor_values == {"mom": [0.5, None]}
        assert row.forward_returns[0] == float(np.float32(0.01))
        assert row.forward_returns[1] is None
        assert row.exec_buy_ok is None and row.exec_sell_ok is None


def test_unpack_arrays_matches_list_unpack_with_start_slice() -> None:
    """缓存命中快路径（ndarray）与旧 list 路径数值/切片一致（含 float32 旧缓存）。"""
    from mqt.research.panel_cache import (
        _panel_row_unpack_arrays,
        _slice_row,
    )

    row = cs.PanelRow(
        symbol="S1",
        dates=["2023-01-31", "2023-02-28", "2023-03-31"],
        factor_values={"mom": [0.5, None, 0.25], "vol": [None, 0.3, 0.4]},
        forward_returns=[0.01, None, 0.02],
        label_ends=["2023-02-28", "2023-03-31", None],
        exec_buy_ok=[True, False, True],
        exec_sell_ok=[False, True, False],
    )
    import json

    dates_json, values_blob, forward_blob = cs._panel_row_pack(row, ["mom", "vol"])
    legacy_json = json.dumps({"dates": row.dates, "label_ends": row.label_ends, "dtype": "float32"})
    legacy_values = np.array([[0.5], [np.nan], [0.25]], dtype=np.float32).tobytes()
    legacy_fwd = np.array([0.01, np.nan, 0.02], dtype=np.float32).tobytes()
    for meta, vblob, fblob in (
        (dates_json, values_blob, forward_blob),
        (legacy_json, legacy_values, legacy_fwd),
    ):
        keys = ["mom", "vol"] if meta is dates_json else ["mom"]
        old = _slice_row(
            cs._panel_row_unpack("S1", meta, vblob, fblob, keys), "20230201"
        )
        new = _panel_row_unpack_arrays(
            "S1", meta, vblob, fblob, keys, start="20230201"
        )
        assert new.dates == old.dates == ["2023-02-28", "2023-03-31"]
        assert new.label_ends == old.label_ends
        if meta is dates_json:
            assert new.exec_buy_ok == old.exec_buy_ok == [False, True]
            assert new.exec_sell_ok == old.exec_sell_ok == [True, False]
        else:
            assert new.exec_buy_ok is None and old.exec_buy_ok is None
        for key in keys:
            for a, b in zip(new.factor_values[key], old.factor_values[key]):
                assert (b is None and np.isnan(a)) or a == b
        for a, b in zip(new.forward_returns, old.forward_returns):
            assert (b is None and np.isnan(a)) or a == b


def test_over_budget_skips_cache_and_uses_requested_start(monkeypatch) -> None:
    """超预算走直算时只跑请求窗口：日频请求不该把 12 年历史全算一遍。"""
    from mqt import config
    from mqt.research import panel_cache

    seen: dict[str, object] = {}

    def fake_rows(symbols, factors, **kwargs):
        seen.update(kwargs)
        return []

    monkeypatch.setattr(config, "panel_cache_budget_mb", lambda: 0)
    monkeypatch.setattr(panel_cache, "_compute_rows", fake_rows)
    assert panel_cache.build_panel_cached(["600000"], [], start="20240101", horizon=1, freq="D") is None
    assert seen["start"] == "20240101"
    assert seen["freq"] == "D"
