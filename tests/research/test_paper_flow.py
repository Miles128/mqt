"""模拟盘冒烟测试（隔离临时库）：账户初始化 → 建仓 → 盯市 → 结算 → 清仓。

此前 paper_* 四表与 paper.py 完整实现但零使用零测试（死功能面）。
"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.db.models import Bar, Base, PaperAccount


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path/'p.db'}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    # 两只标的的日线（用于收盘盯市）
    session.add_all(
        [
            Bar(symbol="AAA", date=date(2026, 1, 5), open=10, high=10, low=10, close=10, volume=1, adjust="qfq"),
            Bar(symbol="AAA", date=date(2026, 1, 6), open=11, high=11, low=11, close=11, volume=1, adjust="qfq"),
            Bar(symbol="BBB", date=date(2026, 1, 5), open=20, high=20, low=20, close=20, volume=1, adjust="qfq"),
            Bar(symbol="BBB", date=date(2026, 1, 6), open=22, high=22, low=22, close=22, volume=1, adjust="qfq"),
        ]
    )
    session.commit()
    yield session
    session.close()
    engine.dispose()


def test_get_or_create_account_is_idempotent(db) -> None:
    from mqt.research.paper import get_or_create_account

    a1 = get_or_create_account(db)
    a2 = get_or_create_account(db)
    assert a1.id == a2.id
    assert db.query(PaperAccount).count() == 1


def test_rebalance_creates_positions_and_fills(db) -> None:
    from mqt.research.paper import rebalance, snapshot

    rebalance(db, as_of=date(2026, 1, 5), weights={"AAA": 0.5, "BBB": 0.5})
    snap = snapshot(db, as_of=date(2026, 1, 5))
    assert len(snap["positions"]) >= 1          # positions 为持仓明细列表
    assert {p["symbol"] for p in snap["positions"]} == {"AAA", "BBB"}
    assert snap["equity"] > 0


def test_settle_updates_equity_with_new_closes(db) -> None:
    from mqt.research.paper import rebalance, settle, snapshot

    rebalance(db, as_of=date(2026, 1, 5), weights={"AAA": 1.0})
    before = snapshot(db, as_of=date(2026, 1, 5))["equity"]
    settle(db, as_of=date(2026, 1, 6))  # AAA 10 → 11
    after = snapshot(db, as_of=date(2026, 1, 6))["equity"]
    assert after > before


def test_rebalance_to_empty_flattens(db) -> None:
    from mqt.research.paper import rebalance, snapshot

    rebalance(db, as_of=date(2026, 1, 5), weights={"AAA": 1.0})
    rebalance(db, as_of=date(2026, 1, 6), weights={})
    snap = snapshot(db, as_of=date(2026, 1, 6))
    assert snap["positions"] == []


def test_snapshot_without_account_returns_cash_only(db) -> None:
    from mqt.research.paper import snapshot

    snap = snapshot(db, as_of=date(2026, 1, 6))
    assert snap["positions"] == []
    assert snap["equity"] > 0
