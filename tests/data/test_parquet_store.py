"""Parquet 分析层测试（隔离临时库 + 临时 parquet 目录）。"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.db.models import Bar, Base


@pytest.fixture
def tmp_env(tmp_path, monkeypatch):
    """临时 SQLite + 临时 parquet 目录。"""
    monkeypatch.setenv("MQT_PARQUET_DIR", str(tmp_path / "pq"))
    db_path = tmp_path / "t.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add_all(
        [
            Bar(symbol="X", date=date(2013, 6, 28), open=1, high=1, low=1, close=1, volume=1, adjust="qfq"),
            Bar(symbol="X", date=date(2015, 6, 30), open=2, high=2, low=2, close=2, volume=2, adjust="qfq"),
            Bar(symbol="Y", date=date(2020, 1, 2), open=3, high=3, low=3, close=3, volume=3, adjust="qfq"),
        ]
    )
    session.commit()
    session.close()
    yield str(db_path)
    engine.dispose()


def test_export_bars_writes_parquet_and_meta(tmp_env, monkeypatch) -> None:
    from mqt.data import parquet_store as ps

    out = ps.export_all(tmp_env, start="20140101")
    assert ps.bars_parquet().exists()
    # 只导出 2014 起：2013 行被排除
    bar_rows = [t for t in out["tables"] if t["table"] == "bars"][0]
    assert bar_rows["rows"] == 2
    assert ps.parquet_max_date("bars") == "2020-01-02"


def test_bars_source_prefers_fresh_parquet(tmp_env) -> None:
    from mqt.data import parquet_store as ps

    ps.export_all(tmp_env, start="20140101")
    src = ps.bars_source_sql(tmp_env, current_max="2020-01-02")
    assert "read_parquet" in src
    # Parquet 落后于仓库 → 回退 sqlite_scan
    src_stale = ps.bars_source_sql(tmp_env, current_max="2026-01-01")
    assert "sqlite_scan" in src_stale


def test_bars_source_falls_back_without_parquet(tmp_env) -> None:
    from mqt.data import parquet_store as ps

    src = ps.bars_source_sql(tmp_env, current_max="2026-01-01")
    assert "sqlite_scan" in src


def test_history_correction_invalidates_snapshot_and_is_idempotent(tmp_env) -> None:
    from mqt.data import parquet_store as ps
    from mqt.data.warehouse import get_bars, upsert_bars

    ps.export_all(tmp_env, start="20140101")
    engine = create_engine(f"sqlite:///{tmp_env}")
    with sessionmaker(bind=engine)() as db:
        row = {"date": "2015-06-30", "open": 9, "high": 9, "low": 9, "close": 9, "volume": 2}
        assert upsert_bars(db, "X", [row]) == 0
        assert get_bars(db, "X")[-1]["close"] == 9
        token = ps.bars_revision(tmp_env)
        assert "sqlite_scan" in ps.bars_source_sql(tmp_env, current_max="2020-01-02")
        assert upsert_bars(db, "X", [row]) == 0
        assert ps.bars_revision(tmp_env) == token
    ps.export_all(tmp_env, start="20140101")
    assert "read_parquet" in ps.bars_source_sql(tmp_env, current_max="2020-01-02")
    engine.dispose()
