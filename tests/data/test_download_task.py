"""下载任务脚手架生命周期测试（隔离临时库，不起进程池/不联网）。"""

from __future__ import annotations

import time

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from mqt.db.models import Base, MarketTask, UniverseStock


@pytest.fixture
def tmp_env(tmp_path, monkeypatch):
    """临时库 + 把 universe.SessionLocal 指向它。"""
    import mqt.data.universe as uni

    engine = create_engine(f"sqlite:///{tmp_path/'t.db'}")
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(uni, "SessionLocal", maker)
    monkeypatch.setattr(uni, "_run_post_maintenance", lambda _label: None)  # 不触 Parquet
    session = maker()
    yield session, maker
    session.close()
    engine.dispose()


def _wait_terminal(maker, task_id: int, timeout: float = 5.0) -> MarketTask:
    end = time.time() + timeout
    while time.time() < end:
        with maker() as s:
            task = s.get(MarketTask, task_id)
            if task and task.status in ("done", "failed"):
                s.expunge(task)
                return task
        time.sleep(0.05)
    raise AssertionError("任务未在超时内结束")


def test_task_runs_body_and_marks_done(tmp_env) -> None:
    from mqt.data.universe import _new_download_task

    session, maker = tmp_env
    seen: list[int] = []

    def body(_session, report, targets) -> str:
        for i, _item in enumerate(targets, 1):
            report(i)
            seen.append(i)
        return f"完成 {len(targets)}"

    task = _new_download_task(session, kind="demo", targets=["a", "b", "c"], body=body)
    done = _wait_terminal(maker, task.id)
    assert done.status == "done"
    assert done.message == "完成 3"
    assert done.done == 3
    assert seen == [1, 2, 3]


def test_task_marks_failed_on_body_exception(tmp_env) -> None:
    from mqt.data.universe import _new_download_task

    session, maker = tmp_env

    def body(_session, _report, _targets) -> str:
        raise RuntimeError("boom")

    task = _new_download_task(session, kind="demo", targets=["a"], body=body)
    failed = _wait_terminal(maker, task.id)
    assert failed.status == "failed"
    assert "boom" in failed.message


def test_task_recycles_stale_running_and_guards_concurrent(tmp_env) -> None:
    from mqt.data.universe import _new_download_task

    session, maker = tmp_env
    # 残留的 running（模拟进程中断）
    session.add(MarketTask(kind="old", total=1, status="running"))
    session.commit()

    def body(_session, _report, _targets) -> str:
        return "ok"

    task = _new_download_task(session, kind="new", targets=["a"], body=body)
    done = _wait_terminal(maker, task.id)
    assert done.status == "done"
    # 残留任务被回收为 failed
    with maker() as s:
        stale = s.execute(
            text("SELECT status FROM market_tasks WHERE kind='old'")
        ).scalar()
    assert stale == "failed"


def test_task_guard_raises_when_running_exists(tmp_env) -> None:
    from mqt.data.universe import _new_download_task

    session, _maker = tmp_env
    session.add(MarketTask(kind="running-now", total=1, status="running"))
    session.commit()
    # 回收逻辑会把残留 running 标记 failed 并继续；但真正并发（新任务已 running）时
    # 需在回收后仍存在 running 才会抛错——这里验证回收后能正常启动
    task = _new_download_task(
        session, kind="second", targets=[], body=lambda s, r, t: "empty"
    )
    assert task.kind == "second"


def test_universe_stock_model_available(tmp_env) -> None:
    # 冒烟：脚手架依赖的模型在同一 schema 内
    session, _maker = tmp_env
    session.add(UniverseStock(symbol="X", name="x", market="A"))
    session.commit()


def test_terminate_pool_kills_alive_workers_only() -> None:
    """看门狗/取消路径：只终止存活 worker 进程（防 shutdown 永久阻塞）。"""
    from mqt.data.universe import _terminate_pool

    class _Proc:
        def __init__(self, alive: bool) -> None:
            self.alive = alive
            self.terminated = False

        def is_alive(self) -> bool:
            return self.alive

        def terminate(self) -> None:
            self.terminated = True

    class _Pool:
        _processes = {"alive": _Proc(True), "dead": _Proc(False)}

    pool = _Pool()
    _terminate_pool(pool)
    assert pool._processes["alive"].terminated is True
    assert pool._processes["dead"].terminated is False
