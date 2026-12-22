"""QuantTrade CLI — 数据仓库维护入口（不依赖 Web/API）。"""

from __future__ import annotations

import argparse
import logging
import sys

from mqt.config import DATA_START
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


def _prune(before: str, yes: bool) -> None:
    from mqt.config import DATA_START
    from mqt.data.maintenance import cache_stats, prune_before
    from mqt.db.cache import get_cache_session

    init_db()
    db = get_session()
    cache = get_cache_session()
    try:
        if not yes:
            ans = input(f"将删除 {before} 之前的全部行情/估值/财务数据，确认？[y/N] ")
            if ans.strip().lower() not in ("y", "yes"):
                print("已取消")
                return
        removed = prune_before(db, before)
        for table, n in removed.items():
            print(f"  {table}: 删除 {n:,} 行")
        print(f"完成。建议执行 mqt compact 回收空间。当前默认起点 DATA_START={DATA_START}")
        print("缓存概况:", cache_stats(cache))
    finally:
        cache.close()
        db.close()


def _compact(vacuum: bool, keep_cache: int) -> None:
    from mqt.config import DATA_START
    from mqt.data.maintenance import (
        cache_stats,
        compact,
        freelist_ratio,
        maintain_panel_cache,
    )
    from mqt.db.cache import get_cache_session

    init_db()
    db = get_session()
    cache = get_cache_session()
    try:
        before = cache_stats(cache)
        cache_result = maintain_panel_cache(cache, current_start=DATA_START, keep=keep_cache)
        legacy, evicted = cache_result["legacy"], cache_result["evicted"]
        if vacuum:
            # 缓存库淘汰后也有空闲页：一并 VACUUM（独立文件，不影响主库）
            from sqlalchemy import text

            cache.commit()
            cache.execute(text("VACUUM"))
            cache.commit()
        result = compact(db, vacuum=vacuum)
        after = cache_stats(cache)
        print(f"研究缓存: {before['fingerprints']} 指纹 / {before['blob_mb']} MB → "
              f"{after['fingerprints']} 指纹 / {after['blob_mb']} MB")
        print(f"死缓存清理(旧方案): 删除 {legacy['removed_rows']:,} 行")
        print(f"LRU 淘汰: 删除 {evicted['removed_fingerprints']} 指纹 / {evicted['removed_rows']:,} 行")
        print(f"主库空闲页占比: {freelist_ratio(db)} | 空间回收: {result}")
    finally:
        cache.close()
        db.close()


def _cache_migrate(vacuum: bool) -> int:
    """把主库旧 factor_panel_cache 表搬到独立缓存库并删表（一次性迁移）。"""
    from mqt.data.cache_migrate import migrate_legacy_panel_cache
    from mqt.db.session import _DATABASE_URL

    init_db()
    db_path = _DATABASE_URL.removeprefix("sqlite:///")
    result = migrate_legacy_panel_cache(db_path, vacuum=vacuum)
    if result["status"] == "no_legacy_table":
        print("主库无旧 factor_panel_cache 表，无需迁移")
        return 0
    print(
        f"已迁移 {result['copied']:,} 行 → {result['cache_file']}"
        f"（缓存库共 {result['cache_rows']:,} 行）；主库旧表已删除"
        + ("并 VACUUM" if result.get("vacuumed") else "")
    )
    return 0


def _cache_report(limit: int, as_json: bool) -> None:
    import json

    from mqt.data.maintenance import cache_report, cache_stats
    from mqt.db.cache import get_cache_session

    init_db()
    cache = get_cache_session()
    try:
        stats = cache_stats(cache)
        rows = cache_report(cache, limit=limit)
    finally:
        cache.close()
    if as_json:
        print(json.dumps({"stats": stats, "fingerprints": rows}, ensure_ascii=False, indent=2))
        return
    print(
        f"研究缓存：{stats['fingerprints']} 指纹 / {stats['rows']:,} 行 / "
        f"{stats['blob_mb']} MB"
    )
    for row in rows:
        print(
            f"  {row['params_fp']}  {row['rows']:>5} 行  {row['mb']:>7.1f} MB  "
            f"{row['factors']:>2} 因子  start={row['start']}  "
            f"末日 {row['last_bar_min']}~{row['last_bar_max']}  写入 {row['computed_at']}"
        )


def _export_parquet(start: str) -> None:
    from mqt.data.parquet_store import export_all
    from mqt.db.session import _DATABASE_URL

    db_path = _DATABASE_URL.replace("sqlite:///", "")
    result = export_all(db_path, start=start)
    for t in result["tables"]:
        print(f"  {t['table']}: {t['rows']:,} 行 → {t['path']}（{t['mb']} MB）")
    print(f"meta: {result['meta']}")


def _schema(as_json: bool) -> int:
    import json

    from mqt.db.schema import schema_info

    init_db()
    db = get_session()
    try:
        info = schema_info(db)
    finally:
        db.close()
    if as_json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(
            f"schema v{info['stored_version'] or '?'}（代码 v{info['schema_version']}）· "
            f"{info['tables']} 表 · {info.get('db_mb', 0)} MB"
        )
        if info["missing_core_tables"]:
            print(f"缺少核心表: {info['missing_core_tables']}")
    return 1 if info["missing_core_tables"] else 0


def _doctor(as_json: bool) -> int:
    import json

    from mqt.data.doctor import run_checks
    from mqt.db.cache import get_cache_session

    init_db()
    db = get_session()
    cache = get_cache_session()
    try:
        result = run_checks(db, cache_db=cache)
    finally:
        cache.close()
        db.close()
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        mark = {"ok": "✓", "warn": "⚠", "error": "✗"}
        print(f"仓库体检：{result['status'].upper()}（{result['checked_at']}）")
        for f in result["findings"]:
            detail = f" — {f['detail']}" if f["detail"] else ""
            print(f"  {mark[f['level']]} {f['check']}: {f['count']}{detail}")
    return 1 if result["status"] == "error" else 0


def _backup(out: str | None) -> None:
    from mqt.data.backup import backup

    init_db()
    db = get_session()
    try:
        r = backup(db, "mqt.db", out=out)
    finally:
        db.close()
    print(f"备份完成：{r['path']}（{r['mb']} MB）")
    if r.get("removed"):
        print(f"滚动清理旧备份：{', '.join(r['removed'])}")


def _restore(src: str, yes: bool) -> None:
    from mqt.data.backup import restore, verify

    info = verify(src)
    if info["missing"]:
        print(f"错误：备份缺少必需表 {info['missing']}", file=sys.stderr)
        raise SystemExit(1)
    if not yes:
        ans = input(f"将用 {src} 覆盖当前 mqt.db（会先自动留一份 pre-restore 备份），确认？[y/N] ")
        if ans.strip().lower() not in ("y", "yes"):
            print("已取消")
            return
    print("恢复结果:", restore("mqt.db", src))


def _constituents_refresh(indices: list[str]) -> None:
    from mqt.data.constituents import refresh_index_constituents

    init_db()
    db = get_session()
    try:
        result = refresh_index_constituents(db, indices)
        for code, row in result["snapshots"].items():
            print(
                f"[{code}] 快照 {row['as_of']}：{row['rows']} 只"
                f"（新增 {row['added']}，更新 {row['updated']}）"
            )
    finally:
        db.close()


def _constituents_status() -> None:
    from mqt.data.constituents import constituent_status

    init_db()
    db = get_session()
    try:
        rows = constituent_status(db)
    finally:
        db.close()
    if not rows:
        print("暂无指数成分股快照。示例：mqt constituents refresh --index 000300")
        return
    for row in rows:
        print(
            f"[{row['index_code']}] {row['snapshots']} 份快照 · "
            f"{row['first_as_of']} ~ {row['last_as_of']} · 最新 {row['latest_rows']} 只"
        )


def _recover_stale_tasks() -> dict[str, str]:
    """CLI 启动时回收残留 running 任务（能拿到下载锁才回收，绝不误杀活任务）。"""
    from mqt.db.session import SessionLocal
    from mqt.tasks import recover_stale_tasks

    try:
        return recover_stale_tasks(SessionLocal)
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("残留任务回收失败: %s", exc)
        return {}


def _daily_update(as_json: bool = False) -> int:
    """收盘后自动补数：股票池、日线增量、龙虎榜、估值、成分股。"""
    import json

    from mqt.data.auto_sync import run_auto_sync
    from mqt.db.session import SessionLocal

    init_db()
    _recover_stale_tasks()
    with SessionLocal() as db:
        result = run_auto_sync(db)
    if as_json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        status = "完成" if result.get("ok") else "未完成"
        steps = " → ".join(str(step) for step in result.get("steps", []))
        message = result.get("message") or result.get("skipped") or ""
        print(f"每日补数{status}" + (f"：{steps}" if steps else "") + (f"（{message}）" if message else ""))
    return 0 if result.get("ok") else 1


def _research_refresh(force: bool, check: bool, stages: list[str]) -> int:
    """数据更新后按月运行研究链；默认只在出现新的月末截面时跑。"""
    import subprocess
    from pathlib import Path

    from mqt.db.session import SessionLocal
    from mqt.research.schedule import research_due

    init_db()
    _recover_stale_tasks()
    with SessionLocal() as db:
        from mqt.data.universe import current_task

        running = current_task(db)
        if running and running.get("status") == "running":
            print(f"数据任务 #{running.get('id')} 仍在运行，跳过本轮研究")
            return 0
        due, info = research_due(db)
    print(
        f"数据最新 {info['data_max'] or '—'} · 最新月末截面 {info['latest_section'] or '—'}"
        f" · 上次研究 {info['last_researched'] or '—'}"
        f" · 数据过期={'是' if info['data_stale'] else '否'} · 需要研究={'是' if due else '否'}"
    )
    if check:
        return 0
    if not force and not due:
        return 0
    root = Path(__file__).resolve().parents[2]
    cmd = [sys.executable, str(root / "scripts" / "research_chain.py"), "--stages", *stages]
    print("运行研究链：" + " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=root).returncode


def _benchmark_refresh(start: str) -> None:
    from mqt.data.benchmark import refresh_total_return_benchmark

    init_db()
    db = get_session()
    try:
        print("基准指数:", refresh_total_return_benchmark(db, start=start))
    finally:
        db.close()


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

    prune = sub.add_parser("prune", help="删除指定日期之前的数据（数据裁剪）")
    prune.add_argument("--before", default="20140101", help="cutoff YYYYMMDD（默认 20140101）")
    prune.add_argument("--yes", action="store_true", help="跳过确认")

    compact_cmd = sub.add_parser("compact", help="WAL 截断 + VACUUM + 研究缓存淘汰")
    compact_cmd.add_argument("--no-vacuum", action="store_true", help="只截断 WAL，不 VACUUM")
    compact_cmd.add_argument("--keep-cache", type=int, default=4, help="保留最近 N 个缓存指纹")

    cache_cmd = sub.add_parser("cache", help="研究缓存指纹明细")
    cache_cmd.add_argument("--limit", type=int, default=20, help="最多显示 N 个指纹")
    cache_cmd.add_argument("--json", action="store_true", help="输出 JSON")

    cache_migrate_cmd = sub.add_parser(
        "cache-migrate", help="把主库旧 factor_panel_cache 表迁到独立缓存库并删表"
    )
    cache_migrate_cmd.add_argument(
        "--no-vacuum", action="store_true", help="删旧表后不 VACUUM 主库"
    )

    schema_cmd = sub.add_parser("schema", help="数据库 schema 版本与核心表巡检")
    schema_cmd.add_argument("--json", action="store_true", help="输出 JSON")

    doctor = sub.add_parser("doctor", help="仓库体检（数据完整性巡检）")
    doctor.add_argument("--json", action="store_true", help="输出 JSON")

    backup_cmd = sub.add_parser("backup", help="一致性备份（VACUUM INTO）")
    backup_cmd.add_argument("--out", default=None, help="输出路径（默认 backups/mqt-<时间戳>.db）")

    restore_cmd = sub.add_parser("restore", help="从备份恢复（会先留 pre-restore 备份）")
    restore_cmd.add_argument("src", help="备份文件路径")
    restore_cmd.add_argument("--yes", action="store_true", help="跳过确认")

    cons_cmd = sub.add_parser("constituents", help="指数成分股快照（merge-only）")
    cons_sub = cons_cmd.add_subparsers(dest="constituents_cmd", required=True)
    cons_refresh = cons_sub.add_parser("refresh", help="刷新指数成分股快照")
    cons_refresh.add_argument(
        "--index", action="append", default=None, help="指数代码，可重复；默认 000300/000905/000852/000016"
    )
    cons_sub.add_parser("status", help="查看已积累的成分股快照")

    bench_cmd = sub.add_parser(
        "benchmark-refresh", help="拉取沪深300全收益指数（含分红）作为回测基准"
    )
    bench_cmd.add_argument("--start", default=DATA_START, help="起始日期 YYYYMMDD")

    parquet_cmd = sub.add_parser("export-parquet", help="导出 bars/valuation 为 Parquet（DuckDB 分析层）")
    parquet_cmd.add_argument("--start", default="20140101", help="起始日期 YYYYMMDD")

    daily = sub.add_parser("daily-update", help="每日收盘后自动补数（股票池/日线/龙虎榜/估值/成分股）")
    daily.add_argument("--json", action="store_true", help="输出 JSON 结果")

    research = sub.add_parser("research-refresh", help="出现新的月末截面时自动跑研究链")
    research.add_argument("--force", action="store_true", help="忽略月度去重，强制重跑")
    research.add_argument("--check", action="store_true", help="只打印是否到期，不执行")
    research.add_argument(
        "--stages",
        nargs="+",
        default=["cross_ic", "combo", "regime", "timing"],
        choices=["cross_ic", "combo", "regime", "timing"],
        help="研究链阶段，默认四件套",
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
        elif args.cmd == "prune":
            _prune(args.before, args.yes)
        elif args.cmd == "compact":
            _compact(not args.no_vacuum, args.keep_cache)
        elif args.cmd == "cache":
            _cache_report(args.limit, args.json)
        elif args.cmd == "cache-migrate":
            return _cache_migrate(not args.no_vacuum)
        elif args.cmd == "schema":
            return _schema(args.json)
        elif args.cmd == "doctor":
            return _doctor(args.json)
        elif args.cmd == "backup":
            _backup(args.out)
        elif args.cmd == "restore":
            _restore(args.src, args.yes)
        elif args.cmd == "constituents":
            if args.constituents_cmd == "refresh":
                _constituents_refresh(args.index or ["000300"])
            else:
                _constituents_status()
        elif args.cmd == "benchmark-refresh":
            _benchmark_refresh(args.start)
        elif args.cmd == "export-parquet":
            _export_parquet(args.start)
        elif args.cmd == "daily-update":
            return _daily_update(args.json)
        elif args.cmd == "research-refresh":
            return _research_refresh(args.force, args.check, args.stages)
        else:
            _status()
    except Exception as exc:  # noqa: BLE001
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
