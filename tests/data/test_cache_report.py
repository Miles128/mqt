"""研究缓存明细：按指纹聚合体积/覆盖期/因子数。"""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.data.maintenance import cache_report
from mqt.db.models import CacheBase, FactorPanelCache


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    CacheBase.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def test_cache_report_groups_by_fingerprint(db) -> None:
    db.add_all(
        [
            FactorPanelCache(
                params_fp="a" * 32,
                symbol="600519",
                start="20140101",
                factor_keys_json='["mom20", "vol20"]',
                values_blob=b"x" * 100,
                forward_blob=b"y" * 50,
                max_bar_date=date(2026, 10, 1),
                computed_at=datetime(2026, 10, 2),
            ),
            FactorPanelCache(
                params_fp="a" * 32,
                symbol="000001",
                start="20140101",
                factor_keys_json='["mom20", "vol20"]',
                values_blob=b"x" * 100,
                forward_blob=b"y" * 50,
                max_bar_date=date(2026, 10, 2),
                computed_at=datetime(2026, 10, 2),
            ),
            FactorPanelCache(
                params_fp="b" * 32,
                symbol="600519",
                start="20140101",
                factor_keys_json='["mom20"]',
                values_blob=b"x" * 10,
                computed_at=datetime(2026, 10, 1),
            ),
        ]
    )
    db.commit()
    rows = cache_report(db)
    assert [r["params_fp"] for r in rows] == ["a" * 32, "b" * 32]
    assert rows[0]["rows"] == 2
    assert rows[0]["factors"] == 2
    assert rows[0]["last_bar_max"] == "2026-10-02"
    assert rows[0]["mb"] == 0.0
