"""研究调度：判断新数据是否已形成新的月末截面，避免每天重复跑重研究。"""

from __future__ import annotations

import calendar
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mqt.db.models import Bar, MiningTask, UniverseStock


def _a_share_dates(db: Session, days: int = 45) -> list[date]:
    max_date = db.scalar(
        select(func.max(Bar.date))
        .select_from(Bar)
        .join(UniverseStock, UniverseStock.symbol == Bar.symbol)
        .where(UniverseStock.market == "A")
    )
    if max_date is None:
        return []
    cutoff = max_date - timedelta(days=days)
    rows = db.execute(
        select(Bar.date)
        .select_from(Bar)
        .join(UniverseStock, UniverseStock.symbol == Bar.symbol)
        .where(UniverseStock.market == "A", Bar.date >= cutoff)
        .group_by(Bar.date)
        .order_by(Bar.date)
    ).all()
    return [row[0] for row in rows]


def latest_month_section(db: Session) -> date | None:
    """最新一个「走到月末附近」的交易日；没走完的当月不算新截面。"""
    dates = _a_share_dates(db)
    if not dates:
        return None
    by_month: dict[tuple[int, int], list[date]] = {}
    for day in dates:
        by_month.setdefault((day.year, day.month), []).append(day)
    for (year, month) in sorted(by_month, reverse=True):
        last = max(by_month[(year, month)])
        month_end = date(year, month, calendar.monthrange(year, month)[1])
        if (month_end - last).days <= 5:
            return last
    return None


def last_researched_section(db: Session) -> date | None:
    task = db.scalar(
        select(MiningTask)
        .where(MiningTask.kind == "regime", MiningTask.status == "done")
        .order_by(MiningTask.id.desc())
        .limit(1)
    )
    if task is None:
        return None
    result = task.result if isinstance(task.result, dict) else {}
    view = result.get("out_of_sample") if isinstance(result.get("out_of_sample"), dict) else result
    monthly = view.get("monthly") if isinstance(view, dict) else None
    if not isinstance(monthly, list) or not monthly:
        return None
    day = monthly[-1].get("date") if isinstance(monthly[-1], dict) else None
    try:
        return date.fromisoformat(str(day)[:10])
    except ValueError:
        return None


def research_due(db: Session, now: date | None = None) -> tuple[bool, dict[str, object]]:
    latest = latest_month_section(db)
    researched = last_researched_section(db)
    dates = _a_share_dates(db)
    data_max = dates[-1] if dates else None
    stale = data_max is not None and ((now or date.today()) - data_max).days > 10
    due = latest is not None and (researched is None or latest > researched) and not stale
    return due, {
        "latest_section": latest.isoformat() if latest else None,
        "last_researched": researched.isoformat() if researched else None,
        "data_max": data_max.isoformat() if data_max else None,
        "data_stale": stale,
    }
