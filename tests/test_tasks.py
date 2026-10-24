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
            if row and row.status in ("done", "failed", "cancelled"):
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


def test_running_download_cannot_be_reaped_by_new_submission(maker):
    from threading import Event

    from mqt.errors import ConflictError
    from mqt.tasks import MarketTaskStore, run_async

    entered, unblock = Event(), Event()

    def body(session, report):
        entered.set()
        assert unblock.wait(5)
        return "ok"

    tid = run_async(MarketTaskStore(), kind="first", total=1, body=body, db_factory=maker)
    assert entered.wait(5)
    try:
        with pytest.raises(ConflictError):
            run_async(MarketTaskStore(), kind="second", total=1, body=lambda s, r: "bad", db_factory=maker)
        with maker() as db:
            assert db.get(MarketTask, tid).status == "running"
            assert db.query(MarketTask).count() == 1
    finally:
        unblock.set()
    assert _wait(maker, MarketTask, tid).status == "done"


def test_post_maintenance_error_does_not_undo_completed_task(maker):
    from mqt.tasks import MarketTaskStore, run_async

    def fail_hook():
        raise ValueError("maintenance failed")

    tid = run_async(MarketTaskStore(), kind="first", total=1, body=lambda s, r: "ok", db_factory=maker, on_success=fail_hook)
    row = _wait(maker, MarketTask, tid)
    assert row.status == "done"


def test_market_lease_excludes_other_process_and_releases(maker):
    import subprocess
    import sys

    from mqt.tasks import MarketTaskStore

    store = MarketTaskStore()
    with maker() as db:
        release = store.acquire(db)
        path = str(db.get_bind().url.database) + ".download.lock"
    script = """
import fcntl, sys
with open(sys.argv[1], 'a+') as handle:
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(3)
"""
    try:
        assert subprocess.run([sys.executable, "-c", script, path], timeout=5).returncode == 3
    finally:
        release()
    assert subprocess.run([sys.executable, "-c", script, path], timeout=5).returncode == 0


def test_failed_thread_start_releases_lease(maker, monkeypatch):
    from mqt.tasks import MarketTaskStore, run_async

    def fail_submit(_name, _fn):
        raise RuntimeError("cannot start")

    with monkeypatch.context() as patch:
        patch.setattr("mqt.tasks._submit", fail_submit)
        with pytest.raises(RuntimeError, match="cannot start"):
            run_async(MarketTaskStore(), kind="bad", total=1, body=lambda s, r: "", db_factory=maker)
    tid = run_async(MarketTaskStore(), kind="good", total=1, body=lambda s, r: "", db_factory=maker)
    assert _wait(maker, MarketTask, tid).status == "done"


def test_recover_stale_tasks_on_startup(maker) -> None:
    from datetime import UTC, datetime, timedelta

    from mqt.tasks import recover_stale_tasks

    old = datetime.now(UTC) - timedelta(hours=2)
    with maker() as s:
        s.add(MarketTask(kind="dead", total=1, status="running"))
        s.add(MiningTask(kind="old", status="running", started_at=old))
        s.add(MiningTask(kind="old_pending", status="pending", started_at=old))
        s.add(MiningTask(kind="live", status="pending"))
        s.commit()
    out = recover_stale_tasks(maker, mining_stale_minutes=30)
    assert out == {"market": "recovered", "mining": "recovered"}
    with maker() as s:
        assert s.query(MarketTask).one().status == "failed"
        old_rows = s.query(MiningTask).filter(MiningTask.kind.in_(["old", "old_pending"])).all()
        assert all(r.status == "failed" for r in old_rows)
        assert s.query(MiningTask).filter_by(kind="live").one().status == "pending"


def test_cancel_running_task_is_cooperative(maker) -> None:
    from threading import Event

    from mqt.tasks import MiningTaskStore, cancel_task, run_async, shutdown_tasks

    shutdown_tasks(wait=True)
    entered, release = Event(), Event()

    def body(_session, report):
        entered.set()
        for i in range(200):
            report(i)
            release.wait(0.01)
        return "不应完成"

    tid = run_async(MiningTaskStore(), kind="slow", total=200, body=body, db_factory=maker)
    assert entered.wait(5)
    assert cancel_task(tid)
    row = _wait(maker, MiningTask, tid)
    assert row.status == "cancelled"
    release.set()


def test_cancel_queued_task_skips_body(maker, monkeypatch) -> None:
    from threading import Event

    from mqt.tasks import MiningTaskStore, cancel_task, run_async, shutdown_tasks

    shutdown_tasks(wait=True)
    monkeypatch.setattr("mqt.tasks.research_workers", lambda: 1)
    blocker_entered, unblock = Event(), Event()
    ran: list[int] = []

    def blocker(_session, _report):
        blocker_entered.set()
        assert unblock.wait(5)
        return "ok"

    first = run_async(MiningTaskStore(), kind="blocker", total=1, body=blocker, db_factory=maker)
    assert blocker_entered.wait(5)
    second = run_async(
        MiningTaskStore(),
        kind="queued",
        total=1,
        body=lambda s, r: (ran.append(1), "不应执行")[1],
        db_factory=maker,
    )
    assert cancel_task(second)
    row = _wait(maker, MiningTask, second)
    assert row.status == "cancelled"
    assert ran == []
    unblock.set()
    assert _wait(maker, MiningTask, first).status == "done"


def test_same_task_id_in_two_tables_is_independent(maker) -> None:
    """下载表与研究表各自从 1 编号，取消必须按队列区分，不能误杀同名 ID。"""
    from threading import Event

    from mqt.tasks import (
        MarketTaskStore,
        MiningTaskStore,
        cancel_task,
        run_async,
        shutdown_tasks,
    )

    shutdown_tasks(wait=True)
    started, release = Event(), Event()

    def blocking(_session, report):
        started.set()
        for i in range(500):
            report(i)
            if release.wait(0.01):
                break
        return "ok"

    market_id = run_async(
        MarketTaskStore(),
        kind="market",
        total=1,
        body=blocking,
        db_factory=maker,
        queue_name="download",
    )
    mining_id = run_async(
        MiningTaskStore(), kind="research", total=1, body=blocking, db_factory=maker
    )
    assert started.wait(5)
    assert market_id == mining_id == 1

    assert cancel_task(mining_id)
    assert _wait(maker, MiningTask, mining_id).status == "cancelled"
    with maker() as session:
        assert session.get(MarketTask, market_id).status == "running"

    release.set()
    assert _wait(maker, MarketTask, market_id).status == "done"
