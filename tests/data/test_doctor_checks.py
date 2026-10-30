"""doctor 检查项测试：change_pct 真值覆盖。"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.db.models import Bar, Base


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'doctor.db'}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(
        Bar(symbol="600000", date=date(2024, 1, 2), open=1, high=1, low=1,
            close=1, volume=1, change_pct=2.5, adjust="qfq", source="t")
    )
    session.add(
        Bar(symbol="600000", date=date(2024, 1, 3), open=1, high=1, low=1,
            close=1, volume=1, change_pct=None, adjust="qfq", source="t")
    )
    session.add(
        Bar(symbol="000001", date=date(2024, 1, 2), open=1, high=1, low=1,
            close=1, volume=1, change_pct=None, adjust="qfq", source="t")
    )
    session.commit()
    try:
        yield session
    finally:
        session.close()


def _finding(report: dict, check: str) -> dict:
    return next(f for f in report["findings"] if f["check"] == check)


def test_change_pct_coverage_reported(db) -> None:
    from mqt.data.doctor import run_checks

    finding = _finding(run_checks(db), "bars 涨跌幅真值覆盖")
    assert finding["count"] == 1  # 3 行中 1 行有真值
    assert "1/2" in finding["detail"]


def test_change_pct_all_null_warns(tmp_path) -> None:
    from mqt.data.doctor import run_checks

    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(
        Bar(symbol="600000", date=date(2024, 1, 2), open=1, high=1, low=1,
            close=1, volume=1, change_pct=None, adjust="qfq", source="t")
    )
    session.commit()
    finding = _finding(run_checks(session), "bars 涨跌幅真值覆盖")
    assert finding["level"] == "warn"
    assert finding["count"] == 0
    session.close()
