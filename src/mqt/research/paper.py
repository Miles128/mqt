"""模拟盘：本地成交 + 按收盘盯市。

费用与交易单位口径与回测对齐：双边佣金 0.03%（买入并入成交价、卖出从
所得扣除），卖出印花税 0.05%；买入按 100 股整手向下取整，资金不足时
再按可用现金收缩手数。
"""

from __future__ import annotations

from datetime import date
from math import isfinite

from sqlalchemy import select
from sqlalchemy.orm import Session

from mqt.data.warehouse import get_bars
from mqt.db.models import PaperAccount, PaperEquity, PaperFill, PaperPosition

LOT_SIZE = 100
COMMISSION = 0.0003
STAMP_DUTY = 0.0005


def get_or_create_account(db: Session) -> PaperAccount:
    row = db.scalars(select(PaperAccount).order_by(PaperAccount.id)).first()
    if row is None:
        row = PaperAccount()
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def _last_close(db: Session, symbol: str, as_of: date | None = None) -> float | None:
    bars = get_bars(db, symbol, end=as_of, limit=5)
    if not bars:
        return None
    return float(bars[-1]["close"])


def snapshot(db: Session, as_of: date | None = None) -> dict[str, object]:
    account = get_or_create_account(db)
    positions = db.scalars(
        select(PaperPosition).where(PaperPosition.account_id == account.id)
    ).all()
    holdings: list[dict[str, object]] = []
    market = 0.0
    day = as_of
    for pos in positions:
        close = _last_close(db, pos.symbol, as_of)
        value = (close or 0.0) * pos.shares
        market += value
        pnl = (close / pos.cost - 1) if close and pos.cost else None
        holdings.append(
            {
                "symbol": pos.symbol,
                "shares": pos.shares,
                "cost": pos.cost,
                "close": close,
                "value": round(value, 2),
                "pnl": round(pnl, 4) if pnl is not None else None,
            }
        )
        if close and day is None:
            last = get_bars(db, pos.symbol, limit=1)
            if last:
                day = date.fromisoformat(str(last[-1]["date"])[:10])
    equity = account.cash + market
    return {
        "account": account.to_dict(),
        "equity": round(equity, 2),
        "market_value": round(market, 2),
        "as_of": day.isoformat() if day else None,
        "positions": holdings,
    }


def rebalance(
    db: Session,
    weights: dict[str, float],
    *,
    as_of: date | None = None,
) -> dict[str, object]:
    account = get_or_create_account(db)
    # 空权重 = 清仓（全部转为现金）：下方会先平掉所有持仓、再按（空）权重买入
    if any(not isfinite(w) or w < 0 for w in weights.values()):
        raise ValueError("权重必须为有限非负数")
    total = sum(weights.values())
    if weights and total <= 0:
        raise ValueError("权重和必须为正")
    capped: dict[str, float] = {}
    if weights:
        capped = {s: min(w / max(total, 1.0), account.max_weight) for s, w in weights.items() if w > 0}

    snap = snapshot(db, as_of)
    day = date.fromisoformat(str(snap["as_of"])) if snap["as_of"] else (as_of or date.today())

    # 止损：亏损超过阈值先清仓
    for pos in list(snap["positions"]):
        pnl = pos.get("pnl")
        if pnl is not None and float(pnl) <= account.stop_loss:
            _flatten(db, account, str(pos["symbol"]), day, note="止损")
            capped.pop(str(pos["symbol"]), None)

    account = get_or_create_account(db)
    existing = db.scalars(
        select(PaperPosition).where(PaperPosition.account_id == account.id)
    ).all()
    for pos in existing:
        _flatten(db, account, pos.symbol, day, note="再平衡卖出")

    db.refresh(account)
    allocation_base = float(snap["equity"])
    for symbol, weight in sorted(capped.items()):
        price = _last_close(db, symbol, as_of)
        if price is None or price <= 0:
            continue
        budget = allocation_base * weight
        shares = int(budget / price / LOT_SIZE) * LOT_SIZE
        # 资金不足时按可用现金（含佣金）收缩手数，避免满仓时末票买不进
        afford = int(account.cash / (price * (1 + COMMISSION)) / LOT_SIZE) * LOT_SIZE
        shares = min(shares, afford)
        if shares <= 0:
            continue
        cost = shares * price * (1 + COMMISSION)
        account.cash -= cost
        db.add(
            PaperPosition(account_id=account.id, symbol=symbol, shares=float(shares), cost=price)
        )
        db.add(
            PaperFill(
                account_id=account.id,
                symbol=symbol,
                side="buy",
                shares=float(shares),
                price=price,
                date=day,
                note="再平衡买入",
            )
        )
    db.commit()
    return settle(db, as_of=day)


def _flatten(db: Session, account: PaperAccount, symbol: str, day: date, note: str) -> None:
    pos = db.get(PaperPosition, (account.id, symbol))
    if pos is None:
        return
    price = _last_close(db, symbol, day) or pos.cost
    account.cash += pos.shares * price * (1 - COMMISSION - STAMP_DUTY)
    db.add(
        PaperFill(
            account_id=account.id,
            symbol=symbol,
            side="sell",
            shares=pos.shares,
            price=price,
            date=day,
            note=note,
        )
    )
    db.delete(pos)
    db.flush()


def settle(db: Session, as_of: date | None = None) -> dict[str, object]:
    snap = snapshot(db, as_of)
    account = get_or_create_account(db)
    day = date.fromisoformat(str(snap["as_of"])) if snap["as_of"] else (as_of or date.today())
    row = db.get(PaperEquity, (account.id, day))
    if row is None:
        row = PaperEquity(account_id=account.id, date=day, equity=0, cash=0)
        db.add(row)
    row.equity = float(snap["equity"])
    row.cash = account.cash
    db.commit()
    curve = db.scalars(
        select(PaperEquity)
        .where(PaperEquity.account_id == account.id)
        .order_by(PaperEquity.date)
    ).all()
    fills = db.scalars(
        select(PaperFill)
        .where(PaperFill.account_id == account.id)
        .order_by(PaperFill.id.desc())
        .limit(50)
    ).all()
    snap["equity_curve"] = [
        {"time": r.date.isoformat(), "value": r.equity} for r in curve
    ]
    snap["fills"] = [
        {
            "symbol": f.symbol,
            "side": f.side,
            "shares": f.shares,
            "price": f.price,
            "date": f.date.isoformat(),
            "note": f.note,
        }
        for f in fills
    ]
    return snap
