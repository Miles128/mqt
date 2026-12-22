"""API 进程内自动补数：A 股股票池 → 日线增量 → 龙虎榜续尾巴 → 估值续尾巴。"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mqt.data.constituents import (
    AUTO_INDICES,
    constituent_status,
    constituents_refresh_due,
    refresh_index_constituents,
)
from mqt.data.universe import (
    current_task,
    refresh_universe,
    start_lhb_download,
    start_market_download,
    start_valuation_download,
)
from mqt.db.models import Bar, LhbDetail, MarketTask, UniverseStock
from mqt.db.session import SessionLocal

logger = logging.getLogger(__name__)

SH = ZoneInfo("Asia/Shanghai")
CLOSE = (16, 30)
POLL_SEC = 900

_state: dict[str, Any] = {"last_success": None, "last_error": None, "last_result": None}
_stop = threading.Event()


def auto_download_enabled() -> bool:
    """自动补数默认关闭（见 mqt.config.auto_download_enabled）。"""
    from mqt.config import auto_download_enabled as _enabled

    return _enabled()


def _today_sh() -> date:
    return datetime.now(SH).date()


def _prev_weekday(day: date) -> date:
    day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def expected_session(now: datetime) -> date:
    """应已落地日线的最近 A 股交易日（工作日近似，节假日会多拉一次）。"""
    local = now.astimezone(SH)
    day = local.date()
    if local.weekday() >= 5 or (local.hour, local.minute) < CLOSE:
        return _prev_weekday(day)
    return day


def should_run_auto_sync(
    now: datetime,
    *,
    last_bar: date | None,
    last_success: date | None,
    task_running: bool,
) -> bool:
    if task_running:
        return False
    local = now.astimezone(SH)
    today = local.date()
    if last_success == today:
        return False
    session = expected_session(now)
    if last_bar is None or last_bar < session:
        return True
    return local.weekday() < 5 and (local.hour, local.minute) >= CLOSE


def lhb_auto_start(last_lhb: date | None, today: date, lookback_days: int = 30) -> str:
    start = today - timedelta(days=lookback_days) if last_lhb is None else last_lhb
    return start.strftime("%Y%m%d")


def auto_sync_status() -> dict[str, object]:
    success = _state["last_success"]
    return {
        "enabled": auto_download_enabled(),
        "last_success": success.isoformat() if isinstance(success, date) else None,
        "last_error": _state["last_error"],
    }


def _task_running(db: Session) -> bool:
    task = current_task(db)
    return bool(task and task.get("status") == "running")


def _max_a_bar_date(db: Session) -> date | None:
    return db.scalar(
        select(func.max(Bar.date))
        .select_from(Bar)
        .join(UniverseStock, UniverseStock.symbol == Bar.symbol)
        .where(UniverseStock.market == "A")
    )


def _max_lhb_date(db: Session) -> date | None:
    return db.scalar(select(func.max(LhbDetail.date)))


def _constituents_due(db: Session, today: date) -> bool:
    """任一自动跟踪指数超过 30 天没快照就刷新（指数调整是低频事件）。"""
    latest = {
        row["index_code"]: date.fromisoformat(row["last_as_of"])
        for row in constituent_status(db)
        if row.get("last_as_of")
    }
    return any(constituents_refresh_due(latest.get(code), today) for code in AUTO_INDICES)


def _wait_task(db: Session, task_id: int, poll_sec: float = 5.0) -> MarketTask:
    while True:
        db.expire_all()
        task = db.get(MarketTask, task_id)
        if task is None:
            raise RuntimeError(f"任务 #{task_id} 不存在")
        if task.status in {"done", "failed"}:
            return task
        time.sleep(poll_sec)


def run_auto_sync(db: Session) -> dict[str, object]:
    """串行补 A 股。已有下载任务则跳过。

    补数链收尾显式做维护（缓存淘汰 + Parquet 重导 + 主库滚动备份）：
    不依赖下载任务 on_success 回调——回调只在任务成功终态后触发，链里任一
    非致命异常或残留 running 都会让维护整天空转。
    """
    if _task_running(db):
        return {"ok": False, "skipped": "running"}

    steps: list[str] = []
    try:
        refresh_universe(db, market="A")
        steps.append("universe")
    except Exception as exc:  # noqa: BLE001
        logger.warning("自动同步刷新股票池失败，继续用现有池: %s", exc)

    try:
        if _constituents_due(db, _today_sh()):
            refresh_index_constituents(db, AUTO_INDICES)
            steps.append("constituents")
    except Exception as exc:  # noqa: BLE001
        logger.warning("自动同步指数成分股失败，保留既有快照: %s", exc)

    try:
        # 维护统一在整条链末尾做一次（maintenance=False 关闭单任务回调，避免重复重导）
        bars = start_market_download(
            db, workers=6, mode="update", market="A", maintenance=False
        )
        waited = _wait_task(db, bars.id)
        steps.append("bars")
        if waited.status == "failed":
            return {"ok": False, "step": "bars", "message": waited.message, "steps": steps}
    except RuntimeError as exc:
        return {"ok": False, "step": "bars", "message": str(exc), "steps": steps}

    try:
        lhb = start_lhb_download(db, workers=2, start=lhb_auto_start(_max_lhb_date(db), _today_sh()))
        waited = _wait_task(db, lhb.id)
        steps.append("lhb")
        if waited.status == "failed":
            logger.warning("自动同步龙虎榜失败: %s", waited.message)
    except RuntimeError as exc:
        logger.info("自动同步跳过龙虎榜: %s", exc)

    failure: dict[str, object] | None = None
    try:
        val = start_valuation_download(db, workers=6, maintenance=False)
        waited = _wait_task(db, val.id)
        steps.append("valuation")
        if waited.status == "failed":
            failure = {"ok": False, "step": "valuation", "message": waited.message, "steps": steps}
    except RuntimeError as exc:
        logger.info("自动同步跳过估值: %s", exc)
        steps.append("valuation_skip")

    result: dict[str, object] = failure or {"ok": True, "steps": steps}
    if auto_maintenance_enabled():
        result["maintenance"] = _post_sync_maintenance()
    return result


def auto_maintenance_enabled() -> bool:
    from mqt.config import auto_maintenance_enabled as _enabled

    return _enabled()


def _post_sync_maintenance() -> dict[str, object]:
    """补数链收尾维护：缓存淘汰 + Parquet 重导 + 滚动备份（失败不影响补数结果）。"""
    from mqt.config import DATA_START
    from mqt.data.maintenance import post_download_maintenance
    from mqt.db.session import _DATABASE_URL

    db_path = _DATABASE_URL.removeprefix("sqlite:///")
    try:
        out = post_download_maintenance(db_path, current_start=DATA_START)
        parquet = out.get("parquet", {})
        cache = out.get("cache", {})
        return {
            "ok": "error" not in parquet,
            "cache_removed": out.get("cache_prune", {}).get("removed_rows"),
            "cache": cache,
            "parquet_rows": [t.get("rows") for t in parquet.get("tables", [])],
            "parquet_error": parquet.get("error"),
            "backup": out.get("backup"),
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("补数后维护失败（不影响补数结果）: %s", exc)
        return {"ok": False, "error": str(exc)[:200]}


def _tick() -> None:
    db = SessionLocal()
    try:
        now = datetime.now(SH)
        if not should_run_auto_sync(
            now,
            last_bar=_max_a_bar_date(db),
            last_success=_state["last_success"],
            task_running=_task_running(db),
        ):
            return
        logger.info("自动同步开始 last_bar=%s", _max_a_bar_date(db))
        result = run_auto_sync(db)
        _state["last_result"] = result
        if result.get("ok"):
            _state["last_success"] = _today_sh()
            _state["last_error"] = None
        else:
            _state["last_error"] = str(result.get("message") or result.get("skipped") or result)
        logger.info("自动同步结束 %s", result)
    finally:
        db.close()


def _loop() -> None:
    _stop.wait(20)
    while not _stop.is_set():
        try:
            _tick()
        except Exception:  # noqa: BLE001
            logger.exception("自动同步循环异常")
            _state["last_error"] = "loop"
        _stop.wait(POLL_SEC)


def start_auto_sync_loop() -> None:
    if not auto_download_enabled():
        logger.info("自动下载关闭（MQT_AUTO_DOWNLOAD / pytest）")
        return
    threading.Thread(target=_loop, name="mqt-auto-sync", daemon=True).start()
    logger.info("自动下载已开启：启动补齐 + 每个交易日 16:30 后串行同步 A 股")
