"""全市场数据：股票池 + 全量日线批量并发下载（后台任务 + 进度）。"""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime
from typing import Any

import akshare as ak
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mqt.config import DATA_START
from mqt.data.markets import to_internal
from mqt.db.models import Bar, MarketTask, UniverseStock
from mqt.db.session import SessionLocal

logger = logging.getLogger(__name__)

_task_lock = threading.Lock()

# 下载任务线程用 daemon=True：进程可干净退出（否则 Ctrl-C / uvicorn --reload
# 会被下载阻塞到跑完）。安全性由三点保证：
# 1) 任务状态持久化在 market_tasks；
# 2) 下载幂等/可续跑（bars=update 增量、估值=只补落后标的、龙虎榜=逐日、
#    财务=按报告期 upsert）；
# 3) 启动新任务时回收残留 running（进程中断会被标记 failed）。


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


def refresh_universe(db: Session, market: str = "A") -> dict[str, object]:
    """刷新股票池。market=A 只动沪深；market=HK 只动港股（hk + 5 位）。

    池内但已不在列表的股票不删除，仅计入 delisted。
    """
    if market == "HK":
        return _refresh_hk_universe(db)
    df = _fetch_universe_df()
    if df is None or df.empty or "code" not in df.columns:
        raise RuntimeError("股票列表为空")

    existing = {
        s.symbol: s
        for s in db.scalars(select(UniverseStock).where(UniverseStock.market == "A"))
    }
    listed: set[str] = set()
    added = 0
    renamed = 0
    for _, row in df.iterrows():
        code = str(row["code"]).zfill(6)
        name = str(row.get("name", ""))
        listed.add(code)
        stock = existing.get(code)
        if stock is None:
            db.add(UniverseStock(symbol=code, name=name, market="A"))
            added += 1
        elif name and stock.name != name:
            stock.name = name
            renamed += 1
    db.commit()
    delisted = sorted(set(existing) - listed)
    total = db.scalar(
        select(func.count()).select_from(UniverseStock).where(UniverseStock.market == "A")
    )
    return {"added": added, "renamed": renamed, "delisted": delisted, "total": total, "market": "A"}


def _hk_row_code_name(row) -> tuple[str, str] | None:
    data = row.to_dict() if hasattr(row, "to_dict") else dict(row)
    code = None
    name = ""
    for key in ("代码", "code", "symbol"):
        if key in data and data[key] is not None:
            code = str(data[key])
            break
    for key in ("名称", "name", "中文名称"):
        if key in data and data[key] is not None:
            name = str(data[key])
            break
    if not code:
        return None
    try:
        return to_internal(code), name
    except ValueError:
        return None


def _fetch_hk_universe_df():
    try:
        df = ak.stock_hk_spot_em()
        if df is not None and not df.empty:
            return df
    except Exception as exc:  # noqa: BLE001
        logger.warning("港股东财列表失败，改用新浪: %s", exc)
    df = ak.stock_hk_spot()
    if df is None or df.empty:
        raise RuntimeError("港股列表为空")
    return df


def _refresh_hk_universe(db: Session) -> dict[str, object]:
    df = _fetch_hk_universe_df()
    existing = {
        s.symbol: s
        for s in db.scalars(select(UniverseStock).where(UniverseStock.market == "HK"))
    }
    listed: set[str] = set()
    added = 0
    renamed = 0
    for _, row in df.iterrows():
        parsed = _hk_row_code_name(row)
        if parsed is None:
            continue
        code, name = parsed
        listed.add(code)
        stock = existing.get(code)
        if stock is None:
            db.add(UniverseStock(symbol=code, name=name, market="HK"))
            added += 1
        elif name and stock.name != name:
            stock.name = name
            renamed += 1
    db.commit()
    delisted = sorted(set(existing) - listed)
    total = db.scalar(
        select(func.count()).select_from(UniverseStock).where(UniverseStock.market == "HK")
    )
    return {"added": added, "renamed": renamed, "delisted": delisted, "total": total, "market": "HK"}


def universe_status(db: Session) -> dict[str, object]:

    a_total = db.scalar(
        select(func.count()).select_from(UniverseStock).where(UniverseStock.market == "A")
    ) or 0
    hk_total = db.scalar(
        select(func.count()).select_from(UniverseStock).where(UniverseStock.market == "HK")
    ) or 0
    a_symbols = select(UniverseStock.symbol).where(UniverseStock.market == "A")
    hk_symbols = select(UniverseStock.symbol).where(UniverseStock.market == "HK")
    a_bars = db.scalar(select(func.count(func.distinct(Bar.symbol))).where(Bar.symbol.in_(a_symbols))) or 0
    hk_bars = db.scalar(select(func.count(func.distinct(Bar.symbol))).where(Bar.symbol.in_(hk_symbols))) or 0
    return {
        "total": a_total,
        "with_bars": a_bars,
        "hk_total": hk_total,
        "hk_with_bars": hk_bars,
    }


_DEFAULT_BARS_START = DATA_START  # PRD：仅保留 2014 年以来数据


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


def _pick_valuation_targets(
    universe: list[UniverseStock],
    val_last: dict[str, object],
    bar_last: dict[str, object],
) -> list[str]:
    """估值目标：无估值，或估值末日早于该票日线末日。港股不走 A 股估值源。"""
    targets: list[str] = []
    for stock in universe:
        if getattr(stock, "market", "A") == "HK":
            continue
        last_val = val_last.get(stock.symbol)
        last_bar = bar_last.get(stock.symbol) or stock.last_bar_date
        if last_val is None:
            targets.append(stock.symbol)
        elif last_bar is not None and last_val < last_bar:
            targets.append(stock.symbol)
    return targets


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
    start: str = _DEFAULT_BARS_START,
    market: str = "A",
) -> MarketTask:
    """后台线程启动全市场日线下载（进程内单任务，进度写 market_tasks）。

    mode：missing=只下载无数据的股票；update=全量增量更新（补最新行情）。
    start：起始日（yyyyMMdd）。请求早于 2019 时走东财历史回溯（新浪上限）。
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
    universe = list(
        db.scalars(
            select(UniverseStock)
            .where(UniverseStock.market == market)
            .order_by(UniverseStock.symbol)
        )
    )
    targets = _pick_targets(universe, symbols, mode)
    if not targets:
        raise RuntimeError("股票池为空，请先刷新股票池")
    task = MarketTask(kind=f"bars:{market}:{mode}:{start}", total=len(targets), status="running")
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
                futures = {pool.submit(_download_one, s, start): s for s in targets}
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
            _run_post_maintenance("日线下载")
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

    threading.Thread(target=_run, daemon=True).start()
    return task


def _run_post_maintenance(label: str) -> None:
    """下载完成后自动维护：清理死缓存 + 重导 Parquet（保持分析层与仓库同步）。

    开关 MQT_AUTO_MAINTENANCE（默认开）；pytest 环境跳过。VACUUM 不在此触发
    （需独占锁），仅做廉价的缓存清理与 Parquet 重导。
    """
    import os

    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    raw = os.environ.get("MQT_AUTO_MAINTENANCE", "1").strip().lower()
    if raw not in {"1", "true", "yes", "on"}:
        return
    try:
        from mqt.config import DATA_START
        from mqt.data.maintenance import post_download_maintenance
        from mqt.db.session import _DATABASE_URL

        db_path = _DATABASE_URL.replace("sqlite:///", "")
        result = post_download_maintenance(db_path, current_start=DATA_START)
        logger.info(
            "%s 后维护: 清理死缓存 %s 行, Parquet %s",
            label,
            result.get("legacy_cache", {}).get("removed_rows"),
            [t.get("rows") for t in result.get("parquet", {}).get("tables", [])],
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("%s 后维护失败（不影响下载结果）: %s", label, exc)


def current_task(db: Session) -> dict[str, object] | None:
    task = db.query(MarketTask).order_by(MarketTask.started_at.desc()).first()
    return task.to_dict() if task else None


def _download_lhb_day(day) -> tuple[int, int, str | None]:
    """龙虎榜单日下载 worker（进程池隔离东财接口）。"""
    from mqt.data.lhb import fetch_lhb_daily, upsert_lhb
    from mqt.db.session import SessionLocal

    session = SessionLocal()
    try:
        rows = fetch_lhb_daily(day)
        inserted = upsert_lhb(session, rows)
        return inserted, len(rows), None
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        return 0, 0, str(exc)[:200]
    finally:
        session.close()


def start_lhb_download(db: Session, *, start: str = "20210101", workers: int = 2) -> MarketTask:
    """后台线程批量下载龙虎榜每日明细（东财，逐日接口）。"""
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
    from mqt.data.lhb import _trading_days

    days = _trading_days(start, datetime.now(UTC).strftime("%Y%m%d"))
    if not days:
        raise RuntimeError("无交易日区间")
    task = MarketTask(kind="lhb", total=len(days), status="running")
    db.add(task)
    db.commit()
    db.refresh(task)
    task_id = task.id

    def _run() -> None:
        import time
        from concurrent.futures import ProcessPoolExecutor, as_completed

        db = SessionLocal()
        done = 0
        last_progress = time.time()
        try:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                pending = {pool.submit(_download_lhb_day, d): d for d in days}
                while pending:
                    for future in as_completed(list(pending), timeout=300):
                        inserted, fetched, error = future.result()
                        done += 1
                        last_progress = time.time()
                        pending.pop(future, None)
                        if error:
                            logger.warning("龙虎榜 %s: %s", pending.get(future, "?"), error)
                        if done % 50 == 0:
                            with _task_lock:
                                task = db.get(MarketTask, task_id)
                                task.done = done
                                db.commit()
                            logger.info("龙虎榜下载进度 %d/%d", done, len(days))
                    if time.time() - last_progress > 1200:
                        raise TimeoutError("龙虎榜下载 20 分钟无进展")
            with _task_lock:
                task = db.get(MarketTask, task_id)
                task.done = done
                task.status = "done"
                task.finished_at = datetime.now(UTC)
                task.message = f"完成 {done}/{len(days)} 个交易日"
                db.commit()
        except Exception as exc:  # noqa: BLE001
            logger.exception("龙虎榜下载任务异常")
            with _task_lock:
                task = db.get(MarketTask, task_id)
                if task:
                    task.status = "failed"
                    task.message = str(exc)[:400]
                    task.finished_at = datetime.now(UTC)
                    db.commit()
        finally:
            db.close()

    threading.Thread(target=_run, daemon=True).start()
    return task


def _download_valuation_one(symbol: str) -> tuple[str, int, str | None]:
    """进程池 worker：单只股票估值下载入库（PE_TTM/PB/总市值，百度股市通）。"""
    from mqt.data.fundamental import refresh_valuation
    from mqt.db.session import SessionLocal

    session = SessionLocal()
    try:
        result = refresh_valuation(session, symbol)
        return symbol, int(result["inserted"]), None
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        return symbol, 0, str(exc)[:200]
    finally:
        session.close()


def start_valuation_download(db: Session, *, workers: int = 8) -> MarketTask:
    """后台线程批量下载全市场估值数据（进程内单任务，进度写 market_tasks）。

    目标：无估值，或估值末日落后于该票日线（续尾巴）。港股跳过。
    看门狗：10 分钟无进展判定 worker 死亡 → 任务标记 failed，已下载部分保留。
    """
    from sqlalchemy import func, update

    from mqt.db.models import ValuationBar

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
    val_last = dict(
        db.execute(select(ValuationBar.symbol, func.max(ValuationBar.date)).group_by(ValuationBar.symbol)).all()
    )
    bar_last = dict(db.execute(select(Bar.symbol, func.max(Bar.date)).group_by(Bar.symbol)).all())
    targets = _pick_valuation_targets(universe, val_last, bar_last)
    if not targets:
        raise RuntimeError("股票池为空或估值已与日线对齐")
    task = MarketTask(kind="valuation", total=len(targets), status="running")
    db.add(task)
    db.commit()
    db.refresh(task)
    task_id = task.id

    def _run() -> None:
        import time
        from concurrent.futures import ProcessPoolExecutor, as_completed

        db = SessionLocal()
        done = 0
        last_progress = time.time()
        try:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                pending = {pool.submit(_download_valuation_one, s): s for s in targets}
                errors: list[str] = []
                while pending:
                    for future in as_completed(list(pending), timeout=120):
                        symbol, inserted, error = future.result()
                        done += 1
                        last_progress = time.time()
                        pending.pop(future, None)
                        if error:
                            errors.append(f"{symbol}: {error}")
                        if done % 100 == 0:
                            with _task_lock:
                                task = db.get(MarketTask, task_id)
                                task.done = done
                                db.commit()
                            logger.info("估值下载进度 %d/%d", done, len(targets))
                    if time.time() - last_progress > 600:
                        raise TimeoutError("估值下载 10 分钟无进展（worker 疑似死亡，限流？）")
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
            _run_post_maintenance("估值下载")
        except Exception as exc:  # noqa: BLE001
            logger.exception("估值下载任务异常")
            with _task_lock:
                task = db.get(MarketTask, task_id)
                if task:
                    task.status = "failed"
                    task.message = str(exc)[:400]
                    task.finished_at = datetime.now(UTC)
                    db.commit()
        finally:
            db.close()

    threading.Thread(target=_run, daemon=True).start()
    return task


def _financial_quarters(start_year: int, end: object) -> list[str]:
    """起始年份至 end 的已到期报告期（YYYYMMDD，季末四期）。"""
    from datetime import date as date_type

    assert isinstance(end, date_type)
    out: list[str] = []
    for year in range(start_year, end.year + 1):
        for month, day in ((3, 31), (6, 30), (9, 30), (12, 31)):
            if date_type(year, month, day) <= end:
                out.append(f"{year}{month:02d}{day:02d}")
    return out


def start_financial_download(db: Session, *, start_year: int = 2018) -> MarketTask:
    """后台线程批量下载全市场财务（季频，东财业绩报表 bulk，一次一季全市场）。

    数据源 ak.stock_yjbb_em(date=报告期)：单次请求返回该季度全部股票
    （~5900 行），含 EPS/ROE/毛利率/营收增速/净利增速/每股净资产/经营现金流
    与真实公告日期——远优于逐股新浪接口（5539 次请求、易触发限流）。

    幂等：按 (symbol, report_date) upsert，可重复续跑；结束后回填 eps_yoy。
    """
    from sqlalchemy import update

    from mqt.data.fundamental import (
        backfill_eps_yoy,
        fetch_financial_quarter,
        upsert_financial_rows,
    )

    db.execute(
        update(MarketTask)
        .where(MarketTask.status == "running")
        .values(status="failed", message="进程中断，任务已回收")
    )
    db.commit()
    task = db.query(MarketTask).filter(MarketTask.status == "running").first()
    if task:
        raise RuntimeError("已有下载任务进行中，请稍后再试")
    quarters = _financial_quarters(start_year, datetime.now(UTC).date())
    if not quarters:
        raise RuntimeError("无报告期区间")
    task = MarketTask(kind="financial", total=len(quarters), status="running")
    db.add(task)
    db.commit()
    db.refresh(task)
    task_id = task.id

    def _run() -> None:
        db = SessionLocal()
        done = 0
        inserted_total = 0
        try:
            # 东财业绩报表含北交所/新三板/B 股（83xx/87xx/9xxxx 等，单季逾万行）：
            # 研究池为沪深 A 股 → 只保留池内代码，避免无关数据入库膨胀
            allowed = {
                row[0]
                for row in db.execute(
                    select(UniverseStock.symbol).where(UniverseStock.market != "HK")
                ).all()
            }
            for quarter in quarters:
                rows = [r for r in fetch_financial_quarter(quarter) if r["symbol"] in allowed]
                inserted_total += upsert_financial_rows(db, rows)
                done += 1
                with _task_lock:
                    task = db.get(MarketTask, task_id)
                    task.done = done
                    task.message = f"{quarter}: {len(rows)} 只，累计新增 {inserted_total}"
                    db.commit()
                logger.info("财务下载 %d/%d（%s）", done, len(quarters), quarter)
            updated = backfill_eps_yoy(db)
            with _task_lock:
                task = db.get(MarketTask, task_id)
                task.status = "done"
                task.finished_at = datetime.now(UTC)
                task.message = (
                    f"完成 {done}/{len(quarters)} 报告期，新增 {inserted_total} 行，"
                    f"eps_yoy {updated} 行"
                )
                db.commit()
        except Exception as exc:  # noqa: BLE001
            logger.exception("财务下载任务异常")
            with _task_lock:
                task = db.get(MarketTask, task_id)
                if task:
                    task.status = "failed"
                    task.message = str(exc)[:400]
                    task.finished_at = datetime.now(UTC)
                    db.commit()
        finally:
            db.close()

    threading.Thread(target=_run, daemon=True).start()
    return task
