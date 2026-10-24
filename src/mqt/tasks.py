"""统一后台任务：一套生命周期，两个任务表各接一个适配器。

问题（审计 A8）：下载任务（MarketTask，`universe._new_download_task`）与研究
任务（MiningTask，`mining._spawn_task`）各自实现了一遍"建任务 → 起线程 →
独占会话 → 进度落库 → 终态/异常"，两条链路的回收策略、超时、异常语义还不一致。

本模块把生命周期收敛为 `run_async(store, ...)`，差异全部下沉到 TaskStore：
- 回收（reap）：下载=独占生命周期锁后回收残留；研究=仅回收 >30 分钟
- 守卫（guard）：下载=同一时刻只允许一个任务；研究=允许并发
- 字段：两张表字段不同
"""

from __future__ import annotations

import atexit
import contextvars
import logging
import queue
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from mqt.config import research_workers
from mqt.errors import ConflictError

logger = logging.getLogger(__name__)

Body = Callable[[Session, Callable[..., None]], Any]
QueueName = Literal["research", "download"]


class TaskCancelled(Exception):
    """任务收到取消请求（协作式：在 report 或显式检查点退出）。"""


class CancelToken:
    """单任务取消信号；body 内可通过 `mqt.tasks.cancelled()` 轮询。"""

    __slots__ = ("_event",)

    def __init__(self) -> None:
        self._event = threading.Event()

    def request(self) -> None:
        self._event.set()

    @property
    def requested(self) -> bool:
        return self._event.is_set()


_CURRENT: contextvars.ContextVar[CancelToken | None] = contextvars.ContextVar(
    "mqt_task_cancel", default=None
)


def cancelled() -> bool:
    """当前任务线程是否收到取消请求（非任务线程恒为 False）。"""
    token = _CURRENT.get()
    return bool(token and token.requested)


def raise_if_cancelled() -> None:
    if cancelled():
        raise TaskCancelled("任务已取消")


class TaskStore(Protocol):
    """任务表适配器：把生命周期钩子映射到具体表。"""

    label: str
    queue: QueueName

    def acquire(self, session: Session) -> Callable[[], None]: ...
    def reap(self, session: Session) -> None: ...
    def guard(self, session: Session) -> None: ...
    def create(self, session: Session, kind: str, total: int) -> int: ...
    def set_progress(self, session: Session, task_id: int, done: int, message: str | None) -> None: ...
    def finish(self, session: Session, task_id: int, message: str, result: Any) -> None: ...
    def fail(self, session: Session, task_id: int, message: str) -> None: ...
    def request_cancel(self, session: Session, task_id: int, message: str) -> None: ...
    def cancel(self, session: Session, task_id: int, message: str) -> None: ...


class _Job:
    """队列中的可取消任务：未开始时取消由提交方收尾，已开始则由线程收尾。"""

    def __init__(self, fn: Callable[[], None]) -> None:
        self._fn = fn
        self._lock = threading.Lock()
        self._started = False
        self._cancelled = False

    def cancel(self) -> bool:
        with self._lock:
            if self._started:
                return False
            self._cancelled = True
            return True

    def run(self) -> None:
        with self._lock:
            if self._cancelled:
                return
            self._started = True
        self._fn()


class _DaemonPool:
    """固定大小的 daemon 线程池。

    不用 ThreadPoolExecutor：其 atexit 钩子会 join 所有 worker，长任务（LSTM 数分钟）
    会拖住进程退出；这里保持 daemon 语义，Ctrl-C 可立即退出。
    """

    def __init__(self, name: str, size: int) -> None:
        self._name = name
        self._size = max(1, size)
        self._queue: queue.Queue[_Job | None] = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()

    def submit(self, fn: Callable[[], None]) -> _Job:
        self._ensure_started()
        job = _Job(fn)
        self._queue.put(job)
        return job

    def _ensure_started(self) -> None:
        with self._lock:
            if self._threads:
                return
            for index in range(self._size):
                thread = threading.Thread(
                    target=self._loop,
                    daemon=True,
                    name=f"mqt-{self._name}-{index}",
                )
                thread.start()
                self._threads.append(thread)

    def _loop(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                return
            try:
                job.run()
            except BaseException:  # noqa: BLE001 - 单任务异常不能杀死 worker
                logger.exception("%s 线程池任务未捕获异常", self._name)

    def shutdown(self, wait: bool = False) -> None:
        with self._lock:
            threads, self._threads = self._threads, []
            for _ in threads:
                self._queue.put(None)
        if wait:
            for thread in threads:
                thread.join(timeout=1)


_POOLS: dict[QueueName, _DaemonPool] = {}
_POOLS_LOCK = threading.Lock()


def _pool(name: QueueName) -> _DaemonPool:
    with _POOLS_LOCK:
        pool = _POOLS.get(name)
        if pool is None:
            pool = _DaemonPool(name, 1 if name == "download" else research_workers())
            _POOLS[name] = pool
        return pool


def _submit(name: QueueName, fn: Callable[[], None]) -> _Job:
    """提交入口（测试可 monkeypatch 以模拟线程启动失败）。"""
    return _pool(name).submit(fn)


def shutdown_tasks(wait: bool = False) -> None:
    with _POOLS_LOCK:
        pools = list(_POOLS.values())
        _POOLS.clear()
    for pool in pools:
        pool.shutdown(wait=wait)


atexit.register(shutdown_tasks)


@dataclass
class _ActiveTask:
    task_id: int
    store: TaskStore
    db_factory: Callable[[], Session]
    release: Callable[[], None]
    token: CancelToken
    job: _Job | None = None


# 两个任务表各自从 1 编号，必须带队列名做键，否则下载任务 3 会覆盖研究任务 3。
_ActiveKey = tuple[QueueName, int]


_ACTIVE: dict[_ActiveKey, _ActiveTask] = {}
_ACTIVE_LOCK = threading.Lock()


def run_async(
    store: TaskStore,
    *,
    kind: str,
    total: int,
    body: Body,
    db_factory: Callable[[], Session],
    on_success: Callable[[], None] | None = None,
    queue_name: QueueName | None = None,
) -> int:
    """建任务并提交到有界线程池执行 body(session, report) → 返回 task_id。

    body 返回值为任务结果（下载类可忽略；研究类写入 result）。
    on_success：任务成功后的副作用（如下载后维护），在终态写入之后调用。
    """
    queue = queue_name or store.queue
    boot = db_factory()
    def release() -> None:
        pass
    try:
        release = store.acquire(boot)
        store.reap(boot)
        store.guard(boot)
        task_id = store.create(boot, kind, total)
    except BaseException:
        release()
        raise
    finally:
        boot.close()

    token = CancelToken()
    record = _ActiveTask(
        task_id=task_id,
        store=store,
        db_factory=db_factory,
        release=release,
        token=token,
    )
    key: _ActiveKey = (queue, task_id)
    with _ACTIVE_LOCK:
        _ACTIVE[key] = record

    def _run() -> None:
        _CURRENT.set(token)
        session = None
        try:
            raise_if_cancelled()
            session = db_factory()

            def report(done: int, message: str | None = None) -> None:
                raise_if_cancelled()
                store.set_progress(session, task_id, done, message)

            result = body(session, report)
            raise_if_cancelled()
            store.finish(session, task_id, _message_of(result), result)
            if on_success is not None:
                try:
                    on_success()
                except Exception:
                    logger.exception("任务 %s 已完成，后维护失败", task_id)
        except TaskCancelled:
            logger.info("%s 任务 %s 已取消", store.label, task_id)
            _mark_cancelled(store, task_id, session, db_factory)
        except Exception as exc:  # noqa: BLE001
            logger.exception("%s 任务 %s 异常", store.label, task_id)
            try:
                if session is None:
                    session = db_factory()
                session.rollback()
                store.fail(session, task_id, str(exc)[:400])
            except Exception:  # noqa: BLE001
                logger.exception("%s 任务 %s 失败态写入失败", store.label, task_id)
        finally:
            try:
                if session is not None:
                    session.close()
            finally:
                release()
                with _ACTIVE_LOCK:
                    _ACTIVE.pop(key, None)

    try:
        record.job = _submit(queue, _run)
    except BaseException:
        with _ACTIVE_LOCK:
            _ACTIVE.pop(key, None)
        try:
            with db_factory() as session:
                store.fail(session, task_id, "后台线程启动失败")
        finally:
            release()
        raise
    return task_id


def _mark_cancelled(
    store: TaskStore,
    task_id: int,
    session: Session | None,
    db_factory: Callable[[], Session],
) -> None:
    try:
        if session is None:
            session = db_factory()
        session.rollback()
        store.cancel(session, task_id, "任务已取消")
    except Exception:  # noqa: BLE001
        logger.exception("%s 任务 %s 取消态写入失败", store.label, task_id)


def cancel_task(
    task_id: int,
    *,
    queue_name: QueueName = "research",
    reason: str = "任务已取消",
) -> bool:
    """请求取消任务；未开始的任务立即收尾，运行中的任务在下一个检查点退出。"""
    key: _ActiveKey = (queue_name, task_id)
    with _ACTIVE_LOCK:
        record = _ACTIVE.get(key)
    if record is None:
        return False
    record.token.request()
    job = record.job
    if job is not None and job.cancel():
        try:
            with record.db_factory() as session:
                record.store.cancel(session, task_id, f"{reason}（未开始）")
        finally:
            record.release()
            with _ACTIVE_LOCK:
                _ACTIVE.pop(key, None)
        return True
    try:
        with record.db_factory() as session:
            record.store.request_cancel(session, task_id, "取消请求已提交，等待当前步骤结束")
    except Exception:  # noqa: BLE001
        logger.exception("任务 %s 取消请求落库失败", task_id)
    return True


def recover_stale_tasks(
    db_factory: Callable[[], Session],
    *,
    mining_stale_minutes: int = 30,
) -> dict[str, str]:
    """进程启动时回收残留任务，而不是等下一次提交才顺手清理。

    下载任务：先尝试拿文件锁；拿不到说明另一个进程正在下载，跳过，
    绝不能误杀活任务。拿到锁则说明本进程接管，所有残留 running 均已死。
    研究任务：按 started_at 超时回收（允许并发，无法用锁判定存活）。
    """
    out: dict[str, str] = {}
    with db_factory() as session:
        market = MarketTaskStore()
        try:
            release = market.acquire(session)
        except ConflictError:
            out["market"] = "busy"
        else:
            try:
                market.reap(session)
                out["market"] = "recovered"
            finally:
                release()
        MiningTaskStore(stale_minutes=mining_stale_minutes).reap(session)
        out["mining"] = "recovered"
    return out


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
    queue: QueueName = "download"
    _memory_lock = threading.Lock()
    _leased = False

    def acquire(self, session: Session) -> Callable[[], None]:
        """文件锁跨线程/进程生效；进程退出由 OS 释放，不以时间猜测存活。"""
        import fcntl
        from pathlib import Path

        database = session.get_bind().url.database
        if not database or database == ":memory:":
            if not self._memory_lock.acquire(blocking=False):
                raise ConflictError("已有下载任务进行中，请稍后再试")
            unlock = self._memory_lock.release
        else:
            handle = Path(str(Path(database).resolve()) + ".download.lock").open("a+")
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                handle.close()
                raise ConflictError("已有下载任务进行中，请稍后再试") from None
            except BaseException:
                handle.close()
                raise
            unlock = handle.close
        self._leased = True

        def release():
            self._leased = False
            unlock()

        return release

    def reap(self, session: Session) -> None:
        if not self._leased:
            return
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
            raise ConflictError("已有下载任务进行中，请稍后再试")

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

    def request_cancel(self, session: Session, task_id: int, message: str) -> None:
        from mqt.db.models import MarketTask

        row = session.get(MarketTask, task_id)
        if row is None or row.status != "running":
            return
        row.message = message
        session.commit()

    def cancel(self, session: Session, task_id: int, message: str) -> None:
        from mqt.db.models import MarketTask

        row = session.get(MarketTask, task_id)
        if row is None:
            return
        row.status = "cancelled"
        row.message = message
        row.finished_at = datetime.now(UTC)
        session.commit()


# ── 研究任务（MiningTask）────────────────────────────────
class MiningTaskStore:
    """研究任务适配器：仅回收超时残留（允许并发提交）。"""

    label = "研究"
    queue: QueueName = "research"

    def acquire(self, session: Session) -> Callable[[], None]:
        return lambda: None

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

    def request_cancel(self, session: Session, task_id: int, message: str) -> None:
        from mqt.db.models import MiningTask

        row = session.get(MiningTask, task_id)
        if row is None or row.status not in ("pending", "running"):
            return
        row.message = message
        session.commit()

    def cancel(self, session: Session, task_id: int, message: str) -> None:
        from mqt.db.models import MiningTask

        row = session.get(MiningTask, task_id)
        if row is None:
            return
        row.status = "cancelled"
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
