"""研究股票池：剔 ST + 市值分层 / 等距抽样，避免代码序截断。"""

from __future__ import annotations

from mqt.research.factor_service import select_research_universe


def test_select_research_universe_drops_st() -> None:
    stocks = [
        ("000001", "平安银行"),
        ("000002", "*ST示例"),
        ("600519", "贵州茅台"),
        ("600601", "ST中华"),
    ]
    assert select_research_universe(stocks, max_stocks=10) == ["000001", "600519"]


def test_select_research_universe_stride_covers_shanghai() -> None:
    # 代码序截断会拿走 000xxx，丢光 600xxx
    stocks = [(f"{i:06d}", f"深{i}") for i in range(3000)]
    stocks += [(f"{600000 + i}", f"沪{i}") for i in range(200)]
    picked = select_research_universe(stocks, max_stocks=300)
    sh = [s for s in picked if s.startswith("600")]
    assert len(picked) == 300
    assert len(sh) >= 10


def test_select_research_universe_stratifies_by_market_value() -> None:
    stocks = [(f"{i:06d}", f"N{i}") for i in range(100)]
    mv = {f"{i:06d}": float(i + 1) for i in range(100)}
    picked = select_research_universe(stocks, max_stocks=20, market_values=mv)
    assert len(picked) == 20
    values = [mv[s] for s in picked]
    # 五个市值层都应有代表：最小 20% 与最大 20% 都要出现
    assert min(values) <= 25
    assert max(values) >= 80
