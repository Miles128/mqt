"""universe 下载目标选择单测（纯逻辑，不触网）。"""

from __future__ import annotations

from datetime import date

import pytest

from mqt.data.universe import _pick_targets
from mqt.db.models import UniverseStock


def _stock(symbol: str, last_bar_date: date | None) -> UniverseStock:
    return UniverseStock(symbol=symbol, name="", last_bar_date=last_bar_date)


def test_pick_targets_missing_only() -> None:
    universe = [_stock("000001", None), _stock("000002", date(2026, 8, 10))]
    assert _pick_targets(universe, None, "missing") == ["000001"]


def test_pick_targets_update_all() -> None:
    universe = [_stock("000001", None), _stock("000002", date(2026, 8, 10))]
    assert _pick_targets(universe, None, "update") == ["000001", "000002"]


def test_pick_targets_symbols_filter() -> None:
    universe = [_stock("000001", None), _stock("000002", date(2026, 8, 10))]
    assert _pick_targets(universe, ["000002"], "update") == ["000002"]
    assert _pick_targets(universe, ["999999"], "missing") == []


def test_pick_targets_unknown_mode() -> None:
    with pytest.raises(ValueError, match="未知下载模式"):
        _pick_targets([], None, "bogus")


def test_hk_row_code_name_normalizes() -> None:
    import pandas as pd

    from mqt.data.universe import _hk_row_code_name

    row = pd.Series({"代码": "700", "名称": "腾讯控股"})
    assert _hk_row_code_name(row) == ("hk00700", "腾讯控股")
