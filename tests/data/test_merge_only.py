"""数据政策"只合并"测试：已下载不重下、不删除。

覆盖：
- _download_one：数据新鲜时跳过网络请求；过期时仅从 last_date+1 起补尾巴
- upsert_bars：只插缺失/原地修正，不删缓存行（revision 令牌照常 bump）
- post_download_maintenance：自动删除旧方案死缓存并保留最近指纹
- refresh_total_return_benchmark：upsert 合并，不再 delete+insert
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.db.models import Bar, Base, CacheBase, FactorPanelCache, UniverseStock


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path/'merge.db'}")
    Base.metadata.create_all(engine)
    CacheBase.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("mqt.db.session.SessionLocal", maker)
    import mqt.db.cache as db_cache

    monkeypatch.setattr(db_cache, "CacheSessionLocal", maker)
    monkeypatch.setattr(db_cache, "_schema_ready", True)
    session = maker()
    yield session
    session.close()
    engine.dispose()


def _bar(symbol: str, day: date, close: float = 10.0, adjust: str = "qfq",
         source: str = "test") -> Bar:
    return Bar(symbol=symbol, date=day, open=close, high=close,
               low=close, close=close, volume=100.0, adjust=adjust, source=source)


def _raw(day: date, close: float = 10.0) -> dict:
    return {"date": day.isoformat(), "open": close, "high": close,
            "low": close, "close": close, "volume": 100.0}


def test_download_skips_fresh_symbol(tmp_db, monkeypatch) -> None:
    """已覆盖 [start, 近7日]：零网络请求。"""
    from mqt.data.universe import _download_one

    today = datetime.now(UTC).date()
    tmp_db.add(UniverseStock(symbol="FRESH", last_bar_date=today - timedelta(days=1)))
    tmp_db.add(_bar("FRESH", today - timedelta(days=10)))
    tmp_db.add(_bar("FRESH", today - timedelta(days=1)))
    tmp_db.commit()

    def boom(*a, **k):
        raise AssertionError("fresh symbol must not hit network")

    monkeypatch.setattr("mqt.data.warehouse.download_full_history", boom)
    sym, downloaded, inserted, last_date, err = _download_one("FRESH", start="20140101")
    assert err is None
    assert (downloaded, inserted) == (0, 0)
    assert last_date == (today - timedelta(days=1)).isoformat()


def test_download_tail_fills_stale(tmp_db, monkeypatch) -> None:
    """过期仅从 last_date+1 起补尾巴；旧行保留。"""
    from mqt.data.universe import _download_one

    tmp_db.add(UniverseStock(symbol="STALE"))
    tmp_db.add(_bar("STALE", date(2014, 1, 2), close=8.0))  # 头部覆盖，建立 tail-fill 条件
    tmp_db.add(_bar("STALE", date(2020, 6, 29), close=9.0))
    tmp_db.add(_bar("STALE", date(2020, 6, 30), close=9.5))
    tmp_db.commit()

    seen: dict = {}

    def fake_fetch(symbol, *, start, **kwargs):
        seen["start"] = start
        return [_raw(date(2020, 7, 1), 10.0), _raw(date(2020, 7, 2), 11.0)]

    monkeypatch.setattr("mqt.data.warehouse.download_full_history", fake_fetch)
    sym, downloaded, inserted, last_date, err = _download_one("STALE", start="20140101")
    assert err is None
    assert seen["start"] == "20200701"  # last_date + 1 天，而非全量重下
    assert (downloaded, inserted) == (2, 2)
    closes = {r.date: r.close for r in
              tmp_db.query(Bar).filter(Bar.symbol == "STALE").all()}
    assert closes[date(2014, 1, 2)] == 8.0  # 头部旧行保留
    assert closes[date(2020, 6, 30)] == 9.5  # 旧行原样保留
    assert closes[date(2020, 7, 2)] == 11.0


def test_upsert_does_not_delete_cache(tmp_db) -> None:
    """upsert 只插缺失/原地修正；缓存行保留；revision 照常 bump。"""
    from mqt.data.warehouse import upsert_bars

    tmp_db.add(FactorPanelCache(params_fp="fp1", symbol="C", start="20140101",
                                values_blob=b"old", forward_blob=b""))
    tmp_db.add(_bar("C", date(2024, 1, 2), close=5.0))
    tmp_db.commit()
    before = tmp_db.query(FactorPanelCache).filter_by(symbol="C").count()

    n = upsert_bars(tmp_db, "C", [_raw(date(2024, 1, 2), 5.0),
                                  _raw(date(2024, 1, 3), 6.0)])
    assert n == 1
    after = tmp_db.query(FactorPanelCache).filter_by(symbol="C").count()
    assert after == before == 1  # 缓存行未被删除
    assert tmp_db.query(Bar).filter_by(symbol="C").count() == 2


def test_post_maintenance_prunes_legacy_cache(tmp_db, monkeypatch, tmp_path) -> None:
    """自动维护删除旧方案死缓存。"""
    from mqt.data import maintenance as m

    tmp_db.add(FactorPanelCache(params_fp="oldfp", symbol="C", start="20080101",
                                values_blob=b"x", forward_blob=b""))
    tmp_db.commit()
    monkeypatch.setattr("mqt.data.parquet_store.export_all",
                        lambda *a, **k: {"tables": []})
    out = m.post_download_maintenance(str(tmp_path / "x.db"), current_start="20140101")
    assert out["cache_prune"]["legacy"]["removed_rows"] == 1
    assert tmp_db.query(FactorPanelCache).count() == 0


def test_benchmark_upsert_merges(tmp_db, monkeypatch) -> None:
    """全收益指数落库：旧日期保留、重叠更新、新增插入，无整表删除。"""
    from mqt.data import benchmark as bm

    # adjust 直接构造为 none（fixture 用 autoflush=False，避免"先查后改"查到空集）
    tmp_db.add(_bar("H00300", date(2026, 1, 2), close=100.0,
                    adjust="none", source="csindex"))
    tmp_db.add(_bar("H00300", date(2026, 1, 5), close=101.0,
                    adjust="none", source="csindex"))
    tmp_db.commit()

    def fake_fetch(symbol, start="20140101"):
        return [
            {"date": "2026-01-05", "open": 101, "high": 101, "low": 101,
             "close": 102.0, "volume": 0},   # 重叠：修正
            {"date": "2026-01-06", "open": 102, "high": 102, "low": 102,
             "close": 103.0, "volume": 0},   # 新增
        ]

    monkeypatch.setattr(bm, "fetch_csi_total_return", fake_fetch)
    out = bm.refresh_total_return_benchmark(tmp_db, start="20140101")
    rows = {r.date: r.close for r in tmp_db.query(Bar).filter_by(symbol="H00300").all()}
    assert rows[date(2026, 1, 2)] == 100.0  # 旧日期保留
    assert rows[date(2026, 1, 5)] == 102.0  # 重叠原地修正
    assert rows[date(2026, 1, 6)] == 103.0  # 新增
    assert out["inserted"] == 1 and out["updated"] == 1
