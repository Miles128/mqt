"""基本面/行业数据管道与合并测试（合成数据 + 规则近似公告日）。"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from mqt.data.fundamental import (
    _default_announce_date,
    enrich_fundamental_columns,
)
from mqt.db.models import Financial, ValuationBar
from mqt.db.session import SessionLocal, init_db


@pytest.fixture
def db():
    init_db()
    session = SessionLocal()
    from mqt.db.models import Bar

    session.query(Bar).filter(Bar.symbol == "TESTF").delete()
    session.query(ValuationBar).filter(ValuationBar.symbol == "TESTF").delete()
    session.query(Financial).filter(Financial.symbol == "TESTF").delete()
    session.commit()
    yield session
    session.close()


def test_default_announce_dates() -> None:
    assert _default_announce_date(date(2025, 12, 31)) == date(2026, 4, 30)
    assert _default_announce_date(date(2025, 3, 31)) == date(2025, 4, 30)
    assert _default_announce_date(date(2025, 6, 30)) == date(2025, 8, 31)
    assert _default_announce_date(date(2025, 9, 30)) == date(2025, 10, 31)


def test_enrich_valuation_and_financial(db) -> None:
    db.add_all(
        [
            ValuationBar(symbol="TESTF", date=date(2026, 6, 1), pe_ttm=15.0, pb=2.0),
            ValuationBar(symbol="TESTF", date=date(2026, 6, 2), pe_ttm=16.0, pb=2.1),
            Financial(
                symbol="TESTF",
                report_date=date(2025, 12, 31),
                announce_date=date(2026, 4, 30),
                metrics={"roe": 20.0, "revenue_yoy": 5.0},
            ),
            Financial(
                symbol="TESTF",
                report_date=date(2026, 3, 31),
                announce_date=date(2026, 4, 30),
                metrics={"roe": 6.0, "revenue_yoy": 8.0},
            ),
        ]
    )
    db.commit()
    bars = pd.DataFrame(
        [
            {"date": "2026-04-01", "close": 100.0},
            {"date": "2026-05-01", "close": 101.0},
            {"date": "2026-06-01", "close": 102.0},
            {"date": "2026-06-02", "close": 103.0},
        ]
    )
    out = enrich_fundamental_columns(db, bars, "TESTF")
    # 4/1 早于公告日：财务用不到 2025 年报？不——公告 4/30，4/1 无财务 ✓；估值 6/1 起
    assert out.loc[0, "roe"] is None or pd.isna(out.loc[0, "roe"])
    assert pd.isna(out.loc[0, "pe_ttm"])
    # 5/1：财务应生效（公告 4/30 已过），估值仍无（6/1 才开始）
    assert out.loc[1, "roe"] == pytest.approx(6.0)
    assert pd.isna(out.loc[1, "pe_ttm"])
    # 6/1 与 6/2：估值逐日、财务保持前值
    assert out.loc[2, "pe_ttm"] == pytest.approx(15.0)
    assert out.loc[3, "pe_ttm"] == pytest.approx(16.0)
    assert out.loc[3, "roe"] == pytest.approx(6.0)


def test_enrich_no_data(db) -> None:
    bars = pd.DataFrame([{"date": "2026-01-01", "close": 100.0}])
    out = enrich_fundamental_columns(db, bars, "NO_SUCH_SYMBOL")
    assert "close" in out.columns
    assert "pe_ttm" not in out.columns
