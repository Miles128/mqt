"""维护模块测试：缓存切片 / 数据裁剪 / 缓存淘汰（隔离临时库，不碰真实 mqt.db）。"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from mqt.db.models import Bar, Base, CacheBase, FactorPanelCache, ValuationBar
from mqt.research.panel_builder import PanelRow
from mqt.research.panel_cache import _slice_row


@pytest.fixture
def tmp_db(tmp_path):
    """独立 SQLite 临时库（不触碰真实数据）；缓存表同库隔离。"""
    engine = create_engine(f"sqlite:///{tmp_path/'t.db'}")
    Base.metadata.create_all(engine)
    CacheBase.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def test_slice_row_trims_to_start() -> None:
    row = PanelRow(
        symbol="X",
        dates=["2014-06-30", "2015-06-30", "2021-06-30", "2021-07-30"],
        factor_values={"f": [1.0, 2.0, 3.0, 4.0]},
        forward_returns=[0.1, 0.2, 0.3, 0.4],
    )
    out = _slice_row(row, "20210601")
    assert out.dates == ["2021-06-30", "2021-07-30"]
    assert out.factor_values["f"] == [3.0, 4.0]
    assert out.forward_returns == [0.3, 0.4]


def test_slice_row_noop_when_start_earlier() -> None:
    row = PanelRow(
        symbol="X",
        dates=["2021-06-30"],
        factor_values={"f": [1.0]},
        forward_returns=[0.1],
    )
    assert _slice_row(row, "20140101").dates == ["2021-06-30"]


def test_prune_before_deletes_old_rows(tmp_db) -> None:
    from mqt.data.maintenance import prune_before

    tmp_db.add_all(
        [
            Bar(symbol="X", date=date(2013, 6, 28), open=1, high=1, low=1, close=1, volume=1),
            Bar(symbol="X", date=date(2014, 6, 30), open=1, high=1, low=1, close=1, volume=1),
            ValuationBar(symbol="X", date=date(2013, 1, 2), pe_ttm=10),
            ValuationBar(symbol="X", date=date(2020, 1, 2), pe_ttm=10),
        ]
    )
    tmp_db.commit()
    removed = prune_before(tmp_db, "20140101")
    assert removed["bars"] == 1
    assert removed["valuation_bars"] == 1
    left = tmp_db.execute(text("SELECT date FROM bars")).fetchall()
    assert [r[0] for r in left] == ["2014-06-30"]


def test_prune_panel_cache_keeps_latest(tmp_db) -> None:
    from datetime import datetime, timedelta

    from mqt.data.maintenance import prune_panel_cache

    base = datetime(2026, 1, 1)
    for i, fp in enumerate(["aa", "bb", "cc"]):
        tmp_db.add(
            FactorPanelCache(
                params_fp=fp,
                symbol="X",
                start="20140101",
                horizon=20,
                factor_keys_json="[]",
                dates_json="[]",
                values_blob=b"",
                forward_blob=b"",
                computed_at=base + timedelta(days=i),
            )
        )
    tmp_db.commit()
    out = prune_panel_cache(tmp_db, keep=1)
    assert out["removed_fingerprints"] == 2
    assert out["kept"] == 1
    left = tmp_db.execute(text("SELECT DISTINCT params_fp FROM factor_panel_cache")).fetchall()
    assert [r[0] for r in left] == ["cc"]  # computed_at 最新者保留


def test_prune_legacy_cache_removes_non_current_start(tmp_db) -> None:
    """新方案 start 恒为 DATA_START；start 不同即为旧指纹（死缓存）。"""
    from mqt.data.maintenance import prune_legacy_cache

    for fp, start in [("old1", "20080101"), ("old2", "20210701"), ("new1", "20140101")]:
        tmp_db.add(
            FactorPanelCache(
                params_fp=fp, symbol="X", start=start, horizon=20,
                factor_keys_json="[]", dates_json="[]",
                values_blob=b"x", forward_blob=b"x",
            )
        )
    tmp_db.commit()
    out = prune_legacy_cache(tmp_db, current_start="20140101")
    assert out["removed_rows"] == 2
    left = tmp_db.execute(text("SELECT params_fp FROM factor_panel_cache")).fetchall()
    assert [r[0] for r in left] == ["new1"]


def test_post_download_maintenance_smoke(tmp_path, monkeypatch) -> None:
    """后维护：淘汰死缓存 + 重导 Parquet（隔离临时库/目录）。"""
    import pathlib

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from mqt.db import session as session_mod

    monkeypatch.setenv("MQT_PARQUET_DIR", str(tmp_path / "pq"))
    db_path = tmp_path / "m.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    CacheBase.metadata.create_all(engine)
    maker = sessionmaker(bind=engine)
    monkeypatch.setattr(session_mod, "SessionLocal", maker)
    import mqt.db.cache as db_cache

    monkeypatch.setattr(db_cache, "CacheSessionLocal", maker)
    monkeypatch.setattr(db_cache, "_schema_ready", True)

    with maker() as s:
        s.add(Bar(symbol="X", date=date(2015, 1, 5), open=1, high=1, low=1, close=1, volume=1, adjust="qfq"))
        s.add(FactorPanelCache(params_fp="old", symbol="X", start="20080101", horizon=20,
                               factor_keys_json="[]", dates_json="[]", values_blob=b"", forward_blob=b""))
        s.commit()

    from mqt.data.maintenance import post_download_maintenance

    out = post_download_maintenance(str(db_path), current_start="20140101")
    assert out["cache_prune"]["legacy"]["removed_rows"] == 1
    with maker() as s:
        assert s.execute(
            text("SELECT count(*) FROM factor_panel_cache")
        ).scalar() == 0
    assert pathlib.Path(out["parquet"]["tables"][0]["path"]).exists()
    assert pathlib.Path(out["backup"]["path"]).exists()
    engine.dispose()
