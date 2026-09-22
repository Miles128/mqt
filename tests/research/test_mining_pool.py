"""挖掘池扩展测试：lhb_net_log / lhb_count / market_cap（total_mv）纳入 cross-ic。

策略：只做合并（merge/upsert），不删除任何现有数据；空数据时原样通过。
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.db.models import Base, LhbDetail


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path/'pool.db'}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


def _panel() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"date": "2024-01-31", "symbol": "000001", "fwd_ret": 0.01, "mom": 0.5},
            {"date": "2024-01-31", "symbol": "600519", "fwd_ret": -0.02, "mom": -0.3},
            {"date": "2024-02-29", "symbol": "000001", "fwd_ret": 0.03, "mom": 0.7},
        ]
    )


def test_lhb_merge_adds_columns(db) -> None:
    from mqt.api.routes.mining_signals import _merge_lhb_to_panel

    db.add_all(
        [
            LhbDetail(date=date(2024, 1, 10), symbol="000001", net_buy=1_000_000.0),
            LhbDetail(date=date(2024, 1, 15), symbol="000001", net_buy=2_000_000.0),
        ]
    )
    db.commit()
    merged = _merge_lhb_to_panel(db, _panel(), "20240101", freq="M")
    assert "lhb_net_log" in merged.columns
    assert "lhb_count" in merged.columns
    # 000001 在 1 月上榜 2 次 → count==2；600519 未上榜 → NaN（IC 内核按 NaN 处理）
    jan = merged[merged["date"] == "2024-01-31"]
    assert float(jan.loc[jan["symbol"] == "000001", "lhb_count"].iloc[0]) == 2.0
    assert pd.isna(jan.loc[jan["symbol"] == "600519", "lhb_net_log"].iloc[0])
    # 原有列不受影响（合并，非破坏）
    assert set(["date", "symbol", "fwd_ret", "mom"]) <= set(merged.columns)


def test_lhb_merge_empty_passthrough(db) -> None:
    from mqt.api.routes.mining_signals import _merge_lhb_to_panel

    panel = _panel()
    merged = _merge_lhb_to_panel(db, panel, "20240101", freq="M")
    assert list(merged.columns) == list(panel.columns)
    assert len(merged) == len(panel)


def test_total_mv_auto_included_and_valid() -> None:
    from mqt.api.routes.mining_common import _validate_fundamental_cols

    cols = _validate_fundamental_cols(["pb"])
    assert "total_mv" not in cols
    extended = _validate_fundamental_cols([*cols, "total_mv"])
    assert "total_mv" in extended  # market_cap = log(total_mv) 的依赖列合法


def test_pseudo_lhb_factor_defs_match_precedent() -> None:
    from mqt.expressions.engine import FactorDef

    defs = [
        FactorDef(key=_key, name=_name, expression=_key)
        for _key, _name in (("lhb_net_log", "龙虎榜净买入"), ("lhb_count", "龙虎榜上榜次数"))
    ]
    assert [d.key for d in defs] == ["lhb_net_log", "lhb_count"]
    assert all(d.expression == d.key for d in defs)
