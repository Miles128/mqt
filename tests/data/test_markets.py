"""港股代码与 A 股隔离（不触网）。"""

from __future__ import annotations

import pandas as pd
import pytest

from mqt.data.markets import HK_PREFIX, is_hk, to_internal, to_vendor
from mqt.data.warehouse import download_full_history


def test_hk_internal_avoids_a_share_collision() -> None:
    assert to_internal("700") == "hk00700"
    assert to_internal("00700") == "hk00700"
    assert to_internal("hk00700") == "hk00700"
    assert to_vendor("hk00700") == "00700"
    assert is_hk("hk00700")
    assert not is_hk("000001")
    assert HK_PREFIX == "hk"


def test_to_internal_rejects_blank() -> None:
    with pytest.raises(ValueError):
        to_internal("")


def test_download_full_history_hk_uses_hk_api(monkeypatch) -> None:
    calls: list[str] = []

    def fake_daily(symbol: str, adjust: str = "") -> pd.DataFrame:
        calls.append(symbol)
        return pd.DataFrame(
            {
                "date": ["2026-09-02", "2026-09-03"],
                "open": [10.0, 11.0],
                "high": [10.5, 11.2],
                "low": [9.8, 10.9],
                "close": [10.2, 11.0],
                "volume": [1e6, 1.1e6],
                "amount": [1e7, 1.2e7],
            }
        )

    def boom(*_a, **_k):
        raise AssertionError("A 股接口不应被港股调用")

    monkeypatch.setattr("mqt.data.warehouse.ak.stock_hk_daily", fake_daily)
    monkeypatch.setattr("mqt.data.warehouse.ak.stock_zh_a_daily", boom)
    monkeypatch.setattr("mqt.data.warehouse.ak.stock_zh_a_hist", boom)

    bars = download_full_history("hk00700", start="20260901", end="20260903")
    assert calls == ["00700"]
    assert [b["date"] for b in bars] == ["2026-09-02", "2026-09-03"]
    assert bars[-1]["close"] == 11.0


def test_download_full_history_a_share_unchanged(monkeypatch) -> None:
    def fake_a(symbol: str, adjust: str = "qfq") -> pd.DataFrame:
        assert symbol == "sz000002"
        return pd.DataFrame(
            {
                "date": ["2026-09-02"],
                "open": [10.0],
                "high": [10.0],
                "low": [10.0],
                "close": [10.0],
                "volume": [1e6],
            }
        )

    monkeypatch.setattr("mqt.data.warehouse.ak.stock_zh_a_daily", fake_a)
    bars = download_full_history("000002", start="20260901", end="20260903", fallback=False)
    assert bars[0]["close"] == 10.0
