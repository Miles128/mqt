"""统一任务生命周期测试（run_async + 两个 TaskStore 适配器）。"""

from __future__ import annotations

import time

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.db.models import Base, MarketTask, MiningTask


@pytest.fixture
def maker(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path/'t.db'}")
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def _wait(maker, model, task_id, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        with maker() as s:
            row = s.get(model, task_id)
            if row and row.status in ("done", "failed"):
                s.expunge(row)
                return row
        time.sleep(0.05)
    raise AssertionError("任务未在超时内结束")


def test_market_store_lifecycle(maker) -> None:
    from mqt.tasks import MarketTaskStore, run_async

    seen: list[int] = []

    def body(session, report):
        for i in (1, 2, 3):
            report(i)
            seen.append(i)
        return "完成 3"

    tid = run_async(MarketTaskStore(), kind="demo", total=3, body=body, db_factory=maker)
    row = _wait(maker, MarketTask, tid)
    assert row.status == "done" and row.message == "完成 3" and row.done == 3
    assert seen == [1, 2, 3]


def test_market_store_guard_rejects_concurrent(maker) -> None:
    from mqt.tasks import MarketTaskStore

    with maker() as s:  # 先放一个 running（模拟进行中）
        s.add(MarketTask(kind="busy", total=1, status="running"))
        s.commit()
    # reap 会把残留 running 回收，因此不会误杀新任务；再次制造 running 后应被守卫拒绝
    store = MarketTaskStore()
    with maker() as s:
        store.reap(s)
        s.add(MarketTask(kind="busy2", total=1, status="running"))
        s.commit()
        with pytest.raises(RuntimeError, match="已有下载任务进行中"):
            store.guard(s)


def test_mining_store_allows_concurrency_and_records_result(maker) -> None:
    from mqt.tasks import MiningTaskStore, run_async

    store = MiningTaskStore(initial_message="计算中…")
    t1 = run_async(store, kind="a", total=1, body=lambda s, r: {"message": "ok1", "v": 1}, db_factory=maker)
    t2 = run_async(store, kind="b", total=1, body=lambda s, r: {"message": "ok2", "v": 2}, db_factory=maker)
    r1, r2 = _wait(maker, MiningTask, t1), _wait(maker, MiningTask, t2)
    assert (r1.status, r1.result["v"]) == ("done", 1)
    assert (r2.status, r2.result["v"]) == ("done", 2)


def test_run_async_marks_failed_on_exception(maker) -> None:
    from mqt.tasks import MiningTaskStore, run_async

    def boom(_session, _report):
        raise RuntimeError("解析失败")

    tid = run_async(MiningTaskStore(), kind="x", total=1, body=boom, db_factory=maker)
    row = _wait(maker, MiningTask, tid)
    assert row.status == "failed" and "解析失败" in row.message


def test_on_success_hook_runs_after_finish(maker) -> None:
    from mqt.tasks import MarketTaskStore, run_async

    calls: list[str] = []
    tid = run_async(
        MarketTaskStore(), kind="d", total=1,
        body=lambda s, r: "ok", db_factory=maker,
        on_success=lambda: calls.append("hook"),
    )
    _wait(maker, MarketTask, tid)
    assert calls == ["hook"]
