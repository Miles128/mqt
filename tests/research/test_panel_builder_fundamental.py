"""面板基本面列批量合并测试（临时 SQLite，monkeypatch SessionLocal）。"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.db.models import Bar, Base, Financial, ValuationBar
from mqt.research.panel_builder import _preload_bars


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'fund.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("mqt.db.session.SessionLocal", TestSession)
    session = TestSession()

    days = pd.bdate_range("2025-01-02", periods=160)
    for sym in ("000001", "000002"):
        for i, day in enumerate(days):
            session.add(
                Bar(
                    symbol=sym,
                    date=day.date(),
                    open=10.0 + i * 0.1,
                    high=10.0 + i * 0.1,
                    low=9.0 + i * 0.1,
                    close=10.0 + i * 0.1,
                    volume=1e6,
                )
            )
    # 估值：日频（000001 有，000002 无 → 合并后 000002 缺列）
    for i, day in enumerate(days):
        session.add(
            ValuationBar(symbol="000001", date=day.date(), total_mv=1e10 + i * 1e8)
        )
    # 财务：季频，公告日后生效（2/20 公告 Q4 年报）
    session.add(
        Financial(
            symbol="000001",
            report_date=date(2024, 12, 31),
            announce_date=date(2025, 2, 20),
            metrics={"eps": 1.2, "roe": 15.0, "其他指标": 99},
        )
    )
    session.commit()
    yield session
    session.close()


def test_preload_merges_valuation_and_financial(db) -> None:
    cache = _preload_bars(["000001", "000002"], fundamental_cols=("total_mv", "eps"))
    assert set(cache) == {"000001", "000002"}

    df = cache["000001"]
    assert "total_mv" in df.columns
    assert "eps" in df.columns
    # 市值日频 ffill：最新一天有值
    assert pd.notna(df["total_mv"].iloc[-1])
    # 财务公告日对齐：公告前（2/19 前）eps 为 NaN，公告后为 1.2
    feb = df.index[df.index < pd.Timestamp("2025-02-20")]
    after = df.index[df.index >= pd.Timestamp("2025-02-20")]
    assert df.loc[feb, "eps"].isna().all() if len(feb) else True
    assert (df.loc[after, "eps"] == 1.2).all()

    df2 = cache["000002"]
    assert "total_mv" not in df2.columns  # 无估值数据的股票不注入该列
    assert "eps" not in df2.columns


def test_preload_without_fundamental_cols(db) -> None:
    cache = _preload_bars(["000001"])
    assert "total_mv" not in cache["000001"].columns
    assert "eps" not in cache["000001"].columns
