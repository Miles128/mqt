"""模拟盘：合成行情再平衡 + 盯市。"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from mqt.db.models import Bar, Base


@pytest.fixture
def db(tmp_path) -> Session:
    engine = create_engine(f"sqlite:///{tmp_path / 'paper.db'}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    for i, day in enumerate((date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4))):
        for sym, px0 in (("600000", 10.0), ("000001", 20.0)):
            px = px0 + i
            session.add(
                Bar(
                    symbol=sym,
                    date=day,
                    open=px,
                    high=px,
                    low=px,
                    close=px,
                    volume=1e6,
                    adjust="qfq",
                    source="test",
                )
            )
    session.commit()
    try:
        yield session
    finally:
        session.close()


def test_paper_rebalance_marks_equity(db: Session) -> None:
    from mqt.research.paper import rebalance, snapshot

    out = rebalance(db, {"600000": 0.5, "000001": 0.5}, as_of=date(2024, 1, 4))
    assert out["equity"] > 0
    assert len(out["positions"]) == 2
    snap = snapshot(db, date(2024, 1, 4))
    assert snap["account"]["cash"] >= 0
    assert abs(snap["equity"] - 100_000) < 50  # 整手数导致少量现金剩余


def test_weights_respect_cap_and_keep_cash(db):
    from mqt.research.paper import rebalance

    out = rebalance(db, {"600000": 0.5, "000001": 0.5}, as_of=date(2024, 1, 2))
    assert out["account"]["cash"] == pytest.approx(60_000)
    assert all(p["value"] == pytest.approx(20_000) for p in out["positions"])


def test_allocations_are_order_independent_and_use_same_base(db):
    from mqt.research.paper import get_or_create_account, rebalance

    account = get_or_create_account(db)
    account.max_weight = 1.0
    db.commit()
    a = rebalance(db, {"600000": 0.5, "000001": 0.5}, as_of=date(2024, 1, 2))
    b = rebalance(db, {"000001": 0.5, "600000": 0.5}, as_of=date(2024, 1, 2))
    for out in (a, b):
        assert out["account"]["cash"] == 0
        assert all(p["value"] == 50_000 for p in out["positions"])


def test_partial_allocation_preserves_requested_cash(db):
    from mqt.research.paper import rebalance

    out = rebalance(db, {"600000": 0.1}, as_of=date(2024, 1, 2))
    assert out["account"]["cash"] == 90_000


@pytest.mark.parametrize("weight", [float("nan"), float("inf"), -1])
def test_reject_invalid_weights(db, weight):
    from mqt.research.paper import rebalance

    with pytest.raises(ValueError, match="权重"):
        rebalance(db, {"600000": weight})
