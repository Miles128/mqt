"""扫描器：最新截面条件过滤。"""

from __future__ import annotations

import pandas as pd
import pytest

from mqt.research.screener import screen_snapshot


def _panel() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "date": ["2024-01-31"] * 5 + ["2023-12-29"] * 2,
            "symbol": ["A", "B", "C", "D", "E", "A", "B"],
            "mom": [0.2, 0.1, -0.1, 0.3, 0.05, 9.0, 8.0],
            "vol20": [0.4, 0.8, 0.2, 1.5, 0.3, 0.1, 0.1],
        }
    )


def test_screen_latest_top_n_then_lt() -> None:
    out = screen_snapshot(
        _panel(),
        [{"key": "mom", "op": "top_n", "n": 3}, {"key": "vol20", "op": "lt", "value": 1.0}],
    )
    assert list(out["symbol"]) == ["A", "B"]
    assert out.attrs["as_of"] == "2024-01-31"


def test_screen_rejects_more_than_three() -> None:
    with pytest.raises(ValueError, match="最多 3"):
        screen_snapshot(_panel(), [{"key": "mom", "op": "gt", "value": 0}] * 4)
