"""数据访问层测试：DuckDB 与 sqlite3 两条读取路径必须逐值且逐 dtype 等价。

背景：此前两条回退路径 dtype 不同（date: datetime vs str、change_pct:
float64 vs object），duckdb 静默回退会改变研究结果的语义。repository 统一
归一化后，本测试锁定该保证。
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest
from sqlalchemy import create_engine

from mqt.data.repository import BAR_COLUMNS, _read_via_duckdb, _read_via_sqlite3, read_bars_bulk
from mqt.db.models import Bar, Base


@pytest.fixture
def db_path(tmp_path, monkeypatch) -> str:
    monkeypatch.setenv("MQT_PARQUET_DIR", str(tmp_path / "pq"))  # 无 Parquet → 走 sqlite_scan
    path = tmp_path / "r.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    from sqlalchemy.orm import sessionmaker

    with sessionmaker(bind=engine)() as s:
        s.add_all(
            [
                Bar(symbol="AAA", date=date(2024, 1, 2), open=10, high=11, low=9,
                    close=10.5, volume=1000, amount=10500, change_pct=5.0, adjust="qfq"),
                Bar(symbol="AAA", date=date(2024, 1, 3), open=10.5, high=12, low=10,
                    close=11.5, volume=1200, amount=None, change_pct=None, adjust="qfq"),
                Bar(symbol="BBB", date=date(2024, 1, 2), open=20, high=21, low=19,
                    close=20.5, volume=800, amount=16400, change_pct=-1.5, adjust="qfq"),
            ]
        )
        s.commit()
    engine.dispose()
    return str(path)


def test_two_paths_equivalent_after_normalisation(db_path: str) -> None:
    left = _read_via_duckdb(db_path, ["AAA", "BBB"], "20240101")
    right = _read_via_sqlite3(db_path, ["AAA", "BBB"], "20240101")

    ld, rd = left.reset_index(drop=True), right.reset_index(drop=True)
    assert list(ld.columns) == BAR_COLUMNS
    pd.testing.assert_frame_equal(
        ld.astype({"date": "datetime64[ns]"}),
        rd.astype({"date": "datetime64[ns]"}),
    )


def test_read_bars_bulk_normalises_dtypes(db_path: str) -> None:
    frame = read_bars_bulk(db_path, ["AAA", "BBB"], "20240101")
    assert frame is not None
    assert str(frame["date"].dtype).startswith("datetime64")
    for col in ("open", "high", "low", "close", "volume", "amount", "change_pct"):
        assert frame[col].dtype == "float64", col
    # 空值保持 NaN（而非 None/object）
    assert frame["change_pct"].isna().sum() == 1


def test_read_bars_bulk_returns_none_without_data(db_path: str) -> None:
    assert read_bars_bulk(db_path, ["ZZZ"], "20240101") is None


def test_benchmark_symbol_prefers_total_return(db_path, tmp_path) -> None:
    """有全收益指数时优先用之（含分红），否则回退价格指数。"""
    from datetime import date as _date

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from mqt.data.benchmark import TOTAL_RETURN_SYMBOLS, benchmark_symbol
    from mqt.db.models import Bar, Base

    engine = create_engine(f"sqlite:///{tmp_path/'b.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as s:
        # 只有价格指数 → 回退
        assert benchmark_symbol(s) == ("000300", "price")
        # 加入全收益指数 → 优先
        s.add(Bar(symbol=TOTAL_RETURN_SYMBOLS["000300"], date=_date(2024, 1, 2),
                  open=1, high=1, low=1, close=1, volume=0, adjust="none", source="csindex"))
        s.commit()
        assert benchmark_symbol(s) == (TOTAL_RETURN_SYMBOLS["000300"], "total_return")
    engine.dispose()


def test_fetch_csi_total_return_shape(monkeypatch) -> None:
    """分块拉取 + 归一化为 bars 行（mock akshare，不联网）。"""
    import pandas as pd

    from mqt.data import benchmark as bm

    def fake(symbol, start_date, end_date):  # noqa: ARG001
        return pd.DataFrame({"日期": ["2024-01-02", "2024-01-03"], "收盘": [100.0, 101.0]})

    import akshare as ak

    monkeypatch.setattr(ak, "stock_zh_index_hist_csindex", fake)
    bars = bm.fetch_csi_total_return("H00300", start="2024")
    assert bars and bars[0]["date"] == "2024-01-02"
    assert bars[0]["close"] == 100.0 and bars[-1]["close"] == 101.0
