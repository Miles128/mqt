"""全市场数据：股票池 + 全量日线批量并发下载（后台任务 + 进度）。"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime
from typing import Any

import akshare as ak
from sqlalchemy import select
from sqlalchemy.orm import Session

from mqt.db.models import MarketTask, UniverseStock
from mqt.db.session import SessionLocal

logger = logging.getLogger(__name__)

_task_lock = threading.Lock()


def _fetch_universe_df(timeout: int = 60) -> Any:
    """股票代码列表（东财 code_name 分页接口，加超时）。"""
    from concurrent.futures import ThreadPoolExecutor
    from concurrent.futures import TimeoutError as FutureTimeout

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(ak.stock_info_a_code_name)
        try:
            return future.result(timeout=timeout)
        except FutureTimeout:
            raise RuntimeError("股票列表获取超时") from None


def refresh_universe(db: Session) -> dict[str, object]:
    """全市场股票池（东财代码列表，~5500 只沪深 A 股）。

    更新已有股票的名称；池内但已不在列表的股票（疑似退市）不删除，
    仅计入 delisted 供提示（历史 bars 与回测仍依赖它们）。
    """
    df = _fetch_universe_df()
    if df is None or df.empty or "code" not in df.columns:
        raise RuntimeError("股票列表为空")

    existing = {s.symbol: s for s in db.scalars(select(UniverseStock)).all()}
    listed: set[str] = set()
    added = 0
    renamed = 0
    for _, row in df.iterrows():
        code = str(row["code"]).zfill(6)
        name = str(row.get("name", ""))
        listed.add(code)
        stock = existing.get(code)
        if stock is None:
            db.add(UniverseStock(symbol=code, name=name))
            added += 1
        elif name and stock.name != name:
            stock.name = name
            renamed += 1
    db.commit()
    delisted = sorted(set(existing) - listed)
    total = db.query(UniverseStock).count()
    return {"added": added, "renamed": renamed, "delisted": delisted, "total": total}


def universe_status(db: Session) -> dict[str, object]:
    from mqt.db.models import Bar

    total = db.query(UniverseStock).count()
    with_bars = (
        db.query(Bar.symbol).distinct().count()
    )
    return {"total": total, "with_bars": with_bars}


_DEFAULT_BARS_START = "20230101"  # 全市场默认近 3 年（3200 万行量级可控）


def _download_one(symbol: str, start: str = _DEFAULT_BARS_START) -> tuple[str, int, int, Any, str | None]:
    """进程池 worker：单只股票下载入库（akshare 新浪接口用 mini_racer JS 引擎，
    多线程并发会崩溃，必须多进程隔离）。返回 (symbol, 下载数, 新增数, 最新日期, 错误)。"""
    from mqt.data.warehouse import download_full_history, symbol_status, upsert_bars
    from mqt.db.models import UniverseStock
    from mqt.db.session import SessionLocal

    session = SessionLocal()
    try:
        bars = download_full_history(symbol, start=start, fallback=False)
        inserted = upsert_bars(session, symbol, bars)
        st = symbol_status(session, symbol)
        last_date = st["last_date"] if st else None
        stock = session.get(UniverseStock, symbol)
        if stock and last_date:
            from datetime import date as date_type

            stock.last_bar_date = date_type.fromisoformat(last_date)
        session.commit()
        return symbol, len(bars), inserted, last_date, None
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        return symbol, 0, 0, None, str(exc)[:200]
    finally:
        session.close()


def _pick_targets(
    universe: list[UniverseStock], symbols: list[str] | None, mode: str
) -> list[str]:
    """下载目标选择：missing=仅无数据股票；update=全部（增量补最新行情）。"""
    if mode == "missing":
        targets = [s.symbol for s in universe if s.last_bar_date is None]
    elif mode == "update":
        targets = [s.symbol for s in universe]
    else:
        raise ValueError(f"未知下载模式: {mode}")
    if symbols:
        allowed = set(symbols)
        targets = [s for s in targets if s in allowed]
    return targets


def start_market_download(
    db: Session,
    *,
    symbols: list[str] | None = None,
    workers: int = 8,
    mode: str = "missing",
) -> MarketTask:
    """后台线程启动全市场日线下载（进程内单任务，进度写 market_tasks）。

    mode：missing=只下载无数据的股票；update=全量增量更新（补最新行情）。
    """
    # 回收残留 running 任务（进程中断导致的状态残留）
    from sqlalchemy import update

    db.execute(
        update(MarketTask)
        .where(MarketTask.status == "running")
        .values(status="failed", message="进程中断，任务已回收")
    )
    db.commit()
    task = db.query(MarketTask).filter(MarketTask.status == "running").first()
    if task:
        raise RuntimeError("已有下载任务进行中，请稍后再试")
    universe = list(db.scalars(select(UniverseStock).order_by(UniverseStock.symbol)))
    targets = _pick_targets(universe, symbols, mode)
    if not targets:
        raise RuntimeError("股票池为空，请先刷新股票池")
    task = MarketTask(kind=f"bars:{mode}", total=len(targets), status="running")
    db.add(task)
    db.commit()
    db.refresh(task)
    task_id = task.id

    def _run() -> None:
        from concurrent.futures import ProcessPoolExecutor, as_completed

        db = SessionLocal()
        done = 0
        try:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(_download_one, s): s for s in targets}
                errors: list[str] = []
                for future in as_completed(futures):
                    symbol, n, inserted, last_date, error = future.result()
                    done += 1
                    if error:
                        errors.append(f"{symbol}: {error}")
                    if done % 100 == 0:
                        with _task_lock:
                            task = db.get(MarketTask, task_id)
                            task.done = done
                            db.commit()
                        logger.info("全市场下载进度 %d/%d", done, len(targets))
            with _task_lock:
                task = db.get(MarketTask, task_id)
                task.done = done
                task.status = "done"
                task.finished_at = datetime.now(UTC)
                task.message = (
                    f"完成 {done}/{len(targets)}，失败 {len(errors)}"
                    + (f"：{'; '.join(errors[:5])}" if errors else "")
                )
                db.commit()
        except Exception as exc:  # noqa: BLE001
            logger.exception("全市场下载任务异常")
            with _task_lock:
                task = db.get(MarketTask, task_id)
                if task:
                    task.status = "failed"
                    task.message = str(exc)[:400]
                    task.finished_at = datetime.now(UTC)
                    db.commit()
        finally:
            db.close()

    threading.Thread(target=_run, daemon=False).start()
    return task


def current_task(db: Session) -> dict[str, object] | None:
    task = db.query(MarketTask).order_by(MarketTask.started_at.desc()).first()
    return task.to_dict() if task else None
