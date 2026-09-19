"""两个研究任务强制交错，验证因子和行情都不串任务。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pandas as pd

from mqt.expressions.engine import FactorDef
from mqt.research import panel_builder as pb


def test_concurrent_panels_have_private_inputs(monkeypatch):
    barrier = Barrier(2)

    def preload(symbols, *, start, fundamental_cols):
        value = 10 if start == "20230101" else 20
        frame = pd.DataFrame({"close": value, "volume": 1000}, index=pd.bdate_range("2023-01-01", periods=500))
        barrier.wait(timeout=5)
        return {"S": frame}

    monkeypatch.setattr(pb, "_preload_bars", preload)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(pb.build_panel, ["S"], [FactorDef("a", "a", "close")], start="20230101")
        b = pool.submit(pb.build_panel, ["S"], [FactorDef("b", "b", "close * 2")], start="20240101")
        left, right = a.result(timeout=10), b.result(timeout=10)
    assert "a" in left and "b" not in left
    assert "b" in right and "a" not in right
    assert left["a"].eq(10).all()
    assert right["b"].eq(40).all()
