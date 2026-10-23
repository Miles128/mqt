"""实际落库复权口径、基准降级和缺期行为。"""

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from mqt.api.routes.mining_signals import _index_section_returns
from mqt.db.models import Bar, Base


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'benchmark.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _seed(db, symbol, adjust, closes):
    dates = pd.bdate_range("2024-01-02", periods=len(closes))
    db.add_all([Bar(symbol=symbol, adjust=adjust, date=day.date(), close=value,
                    open=value, high=value, low=value, volume=0)
                for day, value in zip(dates, closes, strict=True)])
    db.commit()
    return pd.DataFrame({"date": dates[:2]})


def test_reads_none_adjusted_total_return_instead_of_falling_back(db):
    panel = _seed(db, "H00300", "none", [100, 102, 104, 106])
    _seed(db, "000300", "qfq", [100, 101, 102, 103])
    stats = {}
    returns = _index_section_returns(db, panel, 1, stats=stats)
    assert returns[pd.Timestamp("2024-01-02")] == pytest.approx(0.02)
    assert stats == {"benchmark_symbol": "H00300", "benchmark_kind": "total_return"}


def test_price_fallback_is_reported_and_zero_return_preserved(db):
    panel = _seed(db, "000300", "qfq", [100, 100, 102])
    stats = {}
    returns = _index_section_returns(db, panel, 1, stats=stats)
    assert returns[pd.Timestamp("2024-01-02")] == 0
    assert stats == {"benchmark_symbol": "000300", "benchmark_kind": "price"}


def test_missing_benchmark_does_not_claim_an_index(db):
    stats = {}
    assert _index_section_returns(db, pd.DataFrame({"date": ["2024-01-02"]}), 1, stats=stats) == {}
    assert stats == {"benchmark_symbol": None, "benchmark_kind": "unavailable"}
