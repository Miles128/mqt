"""统一后台任务：一套生命周期，两个任务表各接一个适配器。

问题（审计 A8）：下载任务（MarketTask，`universe._new_download_task`）与研究
任务（MiningTask，`mining._spawn_task`）各自实现了一遍"建任务 → 起线程 →
独占会话 → 进度落库 → 终态/异常"，两条链路的回收策略、超时、异常语义还不一致。

本模块把生命周期收敛为 `run_async(store, ...)`，差异全部下沉到 TaskStore：
- 回收（reap）：下载=回收所有残留 running；研究=仅回收 >30 分钟
- 守卫（guard）：下载=同一时刻只允许一个任务；研究=允许并发
- 字段：两张表字段不同
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import select, update
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

Body = Callable[[Session, Callable[..., None]], Any]


class TaskStore(Protocol):
    """任务表适配器：把生命周期钩子映射到具体表。"""

    label: str

    def reap(self, session: Session) -> None: ...
    def guard(self, session: Session) -> None: ...
    def create(self, session: Session, kind: str, total: int) -> int: ...
    def set_progress(self, session: Session, task_id: int, done: int, message: str | None) -> None: ...
    def finish(self, session: Session, task_id: int, message: str, result: Any) -> None: ...
    def fail(self, session: Session, task_id: int, message: str) -> None: ...


def run_async(
    store: TaskStore,
    *,
    kind: str,
    total: int,
    body: Body,
    db_factory: Callable[[], Session],
    on_success: Callable[[], None] | None = None,
) -> int:
    """建任务并起 daemon 线程执行 body(session, report) → 返回 task_id。

    body 返回值为任务结果（下载类可忽略；研究类写入 result）。
    on_success：任务成功后的副作用（如下载后维护），在终态写入之后调用。
    """
    boot = db_factory()
    try:
        store.reap(boot)
        store.guard(boot)
        task_id = store.create(boot, kind, total)
    finally:
        boot.close()

    def _run() -> None:
        session = db_factory()
        try:
            def report(done: int, message: str | None = None) -> None:
                store.set_progress(session, task_id, done, message)

            result = body(session, report)
            store.finish(session, task_id, _message_of(result), result)
            if on_success is not None:
                on_success()
        except Exception as exc:  # noqa: BLE001
            logger.exception("%s 任务 %s 异常", store.label, task_id)
            try:
                session.rollback()
                store.fail(session, task_id, str(exc)[:400])
            except Exception:  # noqa: BLE001
                logger.exception("%s 任务 %s 失败态写入失败", store.label, task_id)
        finally:
            session.close()

    threading.Thread(target=_run, daemon=True).start()
    return task_id


def _message_of(result: Any) -> str:
    """body 返回值 → 任务 message（字符串直接用；dict 取 message 字段；否则空）。"""
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        return str(result.get("message", ""))
    return ""


# ── 下载任务（MarketTask）────────────────────────────────
class MarketTaskStore:
    """下载任务适配器：回收全部残留 running + 单任务守卫。"""

    label = "下载"

    def reap(self, session: Session) -> None:
        from mqt.db.models import MarketTask

        session.execute(
            update(MarketTask)
            .where(MarketTask.status == "running")
            .values(status="failed", message="进程中断，任务已回收")
        )
        session.commit()

    def guard(self, session: Session) -> None:
        from mqt.db.models import MarketTask

        if session.query(MarketTask).filter(MarketTask.status == "running").first():
            raise RuntimeError("已有下载任务进行中，请稍后再试")

    def create(self, session: Session, kind: str, total: int) -> int:
        from mqt.db.models import MarketTask

        task = MarketTask(kind=kind, total=total, status="running")
        session.add(task)
        session.commit()
        session.refresh(task)
        return int(task.id)

    def set_progress(self, session: Session, task_id: int, done: int, message: str | None) -> None:
        from mqt.db.models import MarketTask

        row = session.get(MarketTask, task_id)
        if row is None:
            return
        row.done = done
        if message is not None:
            row.message = message
        session.commit()

    def finish(self, session: Session, task_id: int, message: str, result: Any) -> None:
        from mqt.db.models import MarketTask

        row = session.get(MarketTask, task_id)
        if row is None:
            return
        row.status = "done"
        row.finished_at = datetime.now(UTC)
        row.message = message
        if row.total:
            row.done = row.total
        session.commit()

    def fail(self, session: Session, task_id: int, message: str) -> None:
        from mqt.db.models import MarketTask

        row = session.get(MarketTask, task_id)
        if row is None:
            return
        row.status = "failed"
        row.message = message
        row.finished_at = datetime.now(UTC)
        session.commit()


# ── 研究任务（MiningTask）────────────────────────────────
class MiningTaskStore:
    """研究任务适配器：仅回收超时残留（允许并发提交）。"""

    label = "研究"

    def __init__(self, *, stale_minutes: int = 30, initial_message: str = "") -> None:
        self.stale_minutes = stale_minutes
        self.initial_message = initial_message

    def reap(self, session: Session) -> None:
        from mqt.db.models import MiningTask

        cutoff = datetime.now(UTC) - timedelta(minutes=self.stale_minutes)
        session.execute(
            update(MiningTask)
            .where(
                MiningTask.status.in_(["pending", "running"]),
                MiningTask.started_at < cutoff,
            )
            .values(status="failed", message="任务超时或进程中断，已回收")
        )
        session.commit()

    def guard(self, session: Session) -> None:  # 允许并发
        return None

    def create(self, session: Session, kind: str, total: int) -> int:
        from mqt.db.models import MiningTask

        task = MiningTask(kind=kind, status="pending", message=self.initial_message)
        session.add(task)
        session.commit()
        session.refresh(task)
        return int(task.id)

    def set_progress(self, session: Session, task_id: int, done: int, message: str | None) -> None:
        from mqt.db.models import MiningTask

        row = session.get(MiningTask, task_id)
        if row is None:
            return
        row.status = "running"
        if message is not None:
            row.message = message
        session.commit()

    def finish(self, session: Session, task_id: int, message: str, result: Any) -> None:
        from mqt.db.models import MiningTask

        row = session.get(MiningTask, task_id)
        if row is None:
            return
        row.status = "done"
        row.result = result
        row.message = message
        row.finished_at = datetime.now(UTC)
        session.commit()

    def fail(self, session: Session, task_id: int, message: str) -> None:
        from mqt.db.models import MiningTask

        row = session.get(MiningTask, task_id)
        if row is None:
            return
        row.status = "failed"
        row.message = message
        row.finished_at = datetime.now(UTC)
        session.commit()


def recent_task(db: Session) -> dict[str, object] | None:
    """最近一次任务（下载/研究取更新时间较晚者）。"""
    from mqt.db.models import MarketTask, MiningTask

    market = db.scalars(select(MarketTask).order_by(MarketTask.started_at.desc()).limit(1)).first()
    mining = db.scalars(select(MiningTask).order_by(MiningTask.started_at.desc()).limit(1)).first()
    if market is None:
        return mining.to_dict() if mining else None
    if mining is None:
        return market.to_dict()
    return (market if market.started_at >= mining.started_at else mining).to_dict()
