"""QuantTrade CLI — 数据仓库维护入口（不依赖 Web/API）。"""

from __future__ import annotations

import argparse
import logging
import sys

from mqt.db.session import get_session, init_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-5s %(name)s | %(message)s")


def _refresh(symbols: list[str]) -> None:
    from mqt.data.warehouse import refill_symbol

    init_db()
    db = get_session()
    for symbol in symbols:
        result = refill_symbol(db, symbol)
        print(
            f"[{symbol}] 下载 {result['downloaded']} 根，新增 {result['inserted']} 根"
            f"（仓库 {result['status']}）"
        )


def _status() -> None:
    from mqt.data.warehouse import warehouse_status

    init_db()
    db = get_session()
    rows = warehouse_status(db)
    if not rows:
        print("仓库为空。示例：mqt refresh 600519 000001")
        return
    for row in rows:
        print(
            f"[{row['symbol']}] {row['first_date']} ~ {row['last_date']} 共 {row['bar_count']} 根"
        )


def _universe_refresh() -> None:
    from mqt.data.universe import refresh_universe

    init_db()
    db = get_session()
    result = refresh_universe(db)
    print(
        f"股票池 {result['total']} 只（新增 {result['added']}，改名 {result['renamed']}，"
        f"疑似退市 {len(result['delisted'])}）"
    )
    if result["delisted"]:
        print("疑似退市: " + ", ".join(result["delisted"][:20]))


def _universe_download(workers: int, mode: str) -> None:
    import time

    from mqt.data.universe import current_task, start_market_download

    init_db()
    db = get_session()
    try:
        task = start_market_download(db, workers=workers, mode=mode)
    except RuntimeError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    print(f"下载任务 #{task.id} 已启动（{task.total} 只，mode={mode}）")
    while True:
        time.sleep(5)
        db.expire_all()
        status = current_task(db)
        if status is None:
            break
        print(f"进度 {status['done']}/{status['total']} · {status['status']}")
        if status["status"] in ("done", "failed"):
            print(status["message"])
            break


def main() -> int:
    parser = argparse.ArgumentParser(prog="mqt", description="QuantTrade 数据仓库 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    refresh = sub.add_parser("refresh", help="下载/补齐指定标的全量日线")
    refresh.add_argument("symbols", nargs="+", help="股票代码，如 600519")
    refresh.add_argument("--start", default="19900101", help="起始日期 YYYYMMDD")

    universe = sub.add_parser("universe", help="全市场股票池管理")
    universe_sub = universe.add_subparsers(dest="universe_cmd", required=True)
    universe_sub.add_parser("refresh", help="刷新股票池（更新名称/新增代码）")
    download = universe_sub.add_parser("download", help="全市场日线批量下载")
    download.add_argument("--workers", type=int, default=8, help="并发进程数")
    download.add_argument(
        "--mode", choices=["missing", "update"], default="missing",
        help="missing=只下载无数据股票；update=全量增量更新",
    )

    sub.add_parser("status", help="仓库状态")

    args = parser.parse_args()
    try:
        if args.cmd == "refresh":
            _refresh(args.symbols)
        elif args.cmd == "universe":
            if args.universe_cmd == "refresh":
                _universe_refresh()
            else:
                _universe_download(args.workers, args.mode)
        else:
            _status()
    except Exception as exc:  # noqa: BLE001
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
