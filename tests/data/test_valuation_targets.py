"""估值下载目标：无数据或估值末日落后于日线末日则续尾巴。"""

from __future__ import annotations

from datetime import date

from mqt.data.universe import _pick_valuation_targets
from mqt.db.models import UniverseStock


def _stock(symbol: str, *, market: str = "A", last_bar: date | None = None) -> UniverseStock:
    return UniverseStock(symbol=symbol, name="x", market=market, last_bar_date=last_bar)


def test_pick_valuation_targets_includes_missing_and_stale_tails() -> None:
    universe = [
        _stock("000001", last_bar=date(2026, 9, 2)),
        _stock("000002", last_bar=date(2026, 9, 2)),
        _stock("600519", last_bar=date(2026, 9, 2)),
        _stock("hk00700", market="HK", last_bar=date(2026, 9, 3)),
    ]
    val_last = {
        "000002": date(2026, 8, 15),
        "600519": date(2026, 9, 2),
        "hk00700": date(2026, 8, 1),
    }
    bar_last = {s.symbol: s.last_bar_date for s in universe}
    got = _pick_valuation_targets(universe, val_last, bar_last)
    assert got == ["000001", "000002"]


def test_pick_valuation_targets_empty_when_all_fresh() -> None:
    universe = [_stock("600519", last_bar=date(2026, 9, 2))]
    got = _pick_valuation_targets(
        universe,
        {"600519": date(2026, 9, 2)},
        {"600519": date(2026, 9, 2)},
    )
    assert got == []


def test_financial_quarters_expands_to_quarter_ends() -> None:
    from datetime import date

    from mqt.data.universe import _financial_quarters

    got = _financial_quarters(2024, date(2025, 6, 15))
    assert got == ["20240331", "20240630", "20240930", "20241231", "20250331"]


def test_financial_quarters_excludes_future() -> None:
    from datetime import date

    from mqt.data.universe import _financial_quarters

    got = _financial_quarters(2026, date(2026, 5, 1))
    assert got == ["20260331"]
