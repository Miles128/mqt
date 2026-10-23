"""指数成分股快照：离线解析 + upsert/时点查询。"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.data.constituents import (
    constituent_status,
    constituents_as_of,
    constituents_refresh_due,
    normalise_constituents,
    refresh_index_constituents,
)
from mqt.db.models import Base


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _frame(codes: list[str], day: str = "2026-10-08") -> pd.DataFrame:
    return pd.DataFrame(
        {
            "日期": [day] * len(codes),
            "成分券代码": codes,
            "成分券名称": [f"股票{c}" for c in codes],
            "权重": [1.0 / len(codes)] * len(codes),
        }
    )


def test_normalise_accepts_csindex_columns() -> None:
    day, rows = normalise_constituents(_frame(["600519", "000001"]))
    assert day == date(2026, 10, 8)
    assert [r["symbol"] for r in rows] == ["600519", "000001"]
    assert rows[0]["weight"] == pytest.approx(0.5)


def test_refresh_and_query_as_of(db) -> None:
    out = refresh_index_constituents(
        db, ["000300"], as_of=date(2025, 1, 31), fetcher=lambda _: _frame(["600519"])
    )
    assert out["snapshots"]["000300"]["added"] == 1
    refresh_index_constituents(
        db, ["000300"], as_of=date(2026, 1, 31), fetcher=lambda _: _frame(["600519", "000001"])
    )
    old = constituents_as_of(db, "000300", date(2025, 6, 30))
    assert old["as_of"] == "2025-01-31" and old["proxy"] is True
    assert old["symbols"] == ["600519"]
    latest = constituents_as_of(db, "000300", date(2026, 6, 30))
    assert latest["symbols"] == ["000001", "600519"]
    status = constituent_status(db)
    assert status[0]["snapshots"] == 2 and status[0]["latest_rows"] == 2


def test_refresh_upserts_same_snapshot(db) -> None:
    refresh_index_constituents(
        db, ["000300"], as_of=date(2026, 1, 31), fetcher=lambda _: _frame(["600519"])
    )
    out = refresh_index_constituents(
        db, ["000300"], as_of=date(2026, 1, 31), fetcher=lambda _: _frame(["600519", "000001"])
    )
    assert out["snapshots"]["000300"]["added"] == 1
    assert out["snapshots"]["000300"]["updated"] == 1
    assert constituents_as_of(db, "000300")["count"] == 2


def test_constituents_refresh_due_is_monthly() -> None:
    assert constituents_refresh_due(None, date(2026, 10, 24))
    assert not constituents_refresh_due(date(2026, 10, 1), date(2026, 10, 24))
    assert constituents_refresh_due(date(2026, 9, 1), date(2026, 10, 1))
