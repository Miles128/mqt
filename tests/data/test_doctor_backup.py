"""doctor（数据体检）与 backup/restore（备份恢复）测试，均用隔离临时库。"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.config import DATA_START
from mqt.db.models import Bar, Base, CacheBase, FactorPanelCache, Financial, ValuationBar


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path/'d.db'}")
    Base.metadata.create_all(engine)
    CacheBase.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    import mqt.db.cache as db_cache

    monkeypatch.setattr(db_cache, "CacheSessionLocal", maker)
    monkeypatch.setattr(db_cache, "_schema_ready", True)
    session = maker()
    yield session
    session.close()
    engine.dispose()


def _level(result, check: str) -> str:
    return next(f["level"] for f in result["findings"] if f["check"] == check)


def test_doctor_flags_structural_ohlc_error(db) -> None:
    from mqt.data.doctor import run_checks

    db.add(Bar(symbol="X", date=date(2026, 1, 5), open=1, high=10, low=8, close=99, volume=1))
    db.commit()
    result = run_checks(db)
    assert _level(result, "bars OHLC 结构性非法") == "error"
    assert result["status"] == "error"


def test_doctor_ok_on_clean_data(db) -> None:
    from mqt.data.doctor import run_checks

    db.add_all([
        Bar(symbol="X", date=date(2026, 1, 5), open=10, high=11, low=9, close=10, volume=1),
        ValuationBar(symbol="X", date=date(2026, 1, 5), total_mv=1e9, pb=-2.0),  # 负 PB 合法
        Financial(symbol="X", report_date=date(2025, 12, 31),
                  announce_date=date(2026, 4, 30), metrics={"roe": 10.0}),
    ])
    db.commit()
    result = run_checks(db)
    assert _level(result, "bars OHLC 结构性非法") == "ok"
    assert _level(result, "valuation 市值为 0") == "ok"
    assert _level(result, "valuation 负 PB（合法）") == "ok"


def test_doctor_flags_dead_cache_and_bad_announce(db) -> None:
    from mqt.data.doctor import run_checks

    db.add(FactorPanelCache(params_fp="old", symbol="X", start="20080101", horizon=20,
                            factor_keys_json="[]", dates_json="[]",
                            values_blob=b"", forward_blob=b""))
    db.add(Financial(symbol="X", report_date=date(2026, 3, 31),
                     announce_date=date(2026, 1, 1), metrics={}))  # 公告早于报告期
    db.commit()
    result = run_checks(db)
    assert _level(result, "研究缓存死指纹") == "warn"
    assert _level(result, "financials 公告日逻辑") == "error"
    assert DATA_START == "20140101"


def test_backup_verify_restore_roundtrip(tmp_path) -> None:
    from mqt.data.backup import backup, restore, verify

    db_path = tmp_path / "src.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as s:
        s.add(Bar(symbol="AAA", date=date(2026, 1, 5), open=1, high=1, low=1, close=1, volume=1))
        s.commit()

        snap = tmp_path / "snap.db"
        info = backup(s, str(db_path), out=str(snap))
        assert info["mb"] > 0
        assert verify(str(snap))["missing"] == []

        # 破坏当前库（删数据），再恢复
        s.query(Bar).delete()
        s.commit()
        assert s.query(Bar).count() == 0

        out = restore(str(db_path), str(snap))
        assert out["safety_backup"] is not None
    engine.dispose()

    engine2 = create_engine(f"sqlite:///{db_path}")
    with sessionmaker(bind=engine2)() as s2:
        assert s2.query(Bar).count() == 1
    engine2.dispose()


def test_restore_rejects_invalid_backup(db, tmp_path) -> None:
    from mqt.data.backup import restore

    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a database")
    with pytest.raises(Exception):
        restore(str(tmp_path / "target.db"), str(junk))


def test_doctor_flags_missing_schema_and_constituents(db) -> None:
    from mqt.data.doctor import run_checks

    result = run_checks(db)
    assert _level(result, "schema 版本") == "warn"
    assert _level(result, "指数成分股快照") == "warn"


def test_rotate_backups_keeps_newest_mqt_only(tmp_path) -> None:
    from mqt.data.backup import rotate_backups

    for name in ("mqt-20260101-000000.db", "mqt-20260102-000000.db",
                 "mqt-20260103-000000.db", "pre-restore-20260101-000000.db"):
        (tmp_path / name).write_bytes(b"x")
    removed = rotate_backups(tmp_path, keep=2)
    assert removed == ["mqt-20260101-000000.db"]
    left = sorted(p.name for p in tmp_path.iterdir())
    assert left == ["mqt-20260102-000000.db", "mqt-20260103-000000.db",
                    "pre-restore-20260101-000000.db"]
