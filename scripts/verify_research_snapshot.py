"""只读冻结行情样本，绕过面板缓存重算两次并记录完整复现凭据。

python scripts/verify_research_snapshot.py --database mqt.db --out /tmp/mqt-evidence --stocks 600
python scripts/verify_research_snapshot.py --out /tmp/mqt-evidence --verify

这是固定技术因子样本的正确性/运行验证，不复现历史 v7 默认因子池或全市场收益。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
import time
import warnings
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def code_hash() -> str:
    digest = hashlib.sha256()
    for path in sorted((ROOT / "src" / "mqt").rglob("*.py")):
        digest.update(str(path.relative_to(ROOT)).encode())
        digest.update(path.read_bytes())
    digest.update(Path(__file__).read_bytes())
    return digest.hexdigest()


def freeze(database: Path, out: Path, stocks: int, start: str, end: str) -> dict:
    """一个只读事务内固定股票清单、行情和指数，生产数据库不写入。"""
    if stocks < 60:
        raise ValueError("至少 60 只股票，避免 IC 截面不足")
    out.mkdir(parents=True, exist_ok=True)
    if (out / "manifest.json").exists():
        raise ValueError("快照已存在；使用 --verify 或另选输出目录")
    with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        pool = [
            r[0]
            for r in db.execute(
                "SELECT symbol FROM universe WHERE market='A' AND last_bar_date IS NOT NULL ORDER BY symbol"
            )
        ]
        if len(pool) < stocks:
            raise ValueError(f"已有行情股票仅 {len(pool)} 只，不足 {stocks}")
        symbols = [pool[i] for i in np.linspace(0, len(pool) - 1, stocks, dtype=int)]
        chunks = []
        for offset in range(0, len(symbols), 200):
            batch = symbols[offset : offset + 200]
            query = (
                "SELECT symbol,date,open,high,low,close,volume,amount FROM bars "
                f"WHERE adjust='qfq' AND symbol IN ({','.join('?' for _ in batch)}) "
                "AND date>=? AND date<=? ORDER BY symbol,date"
            )
            warmup = (pd.Timestamp(start) - pd.Timedelta(days=400)).strftime("%Y-%m-%d")
            chunks.append(pd.read_sql_query(query, db, params=[*batch, warmup, end]))
        bars = pd.concat(chunks, ignore_index=True)
        bench = pd.read_sql_query(
            "SELECT symbol,date,close FROM bars WHERE "
            "((symbol='H00300' AND adjust='none') OR (symbol='000300' AND adjust='qfq')) "
            "AND date>=? AND date<=? ORDER BY symbol,date",
            db,
            params=[start, end],
        )
    bars.to_csv(out / "bars.csv.gz", index=False, float_format="%.17g")
    bench.to_csv(out / "benchmark.csv.gz", index=False, float_format="%.17g")
    manifest = {
        "schema_version": 1,
        "scope": "fixed technical-factor sample; not historical v7 replication",
        "git_head": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "source_sha256": code_hash(),
        "symbols": symbols,
        "source_database": str(database.resolve()),
        "source_rows": len(bars),
        "files": {name: sha256(out / name) for name in ("bars.csv.gz", "benchmark.csv.gz")},
        "parameters": {
            "start": start,
            "end": end,
            "freq": "M",
            "horizon": 20,
            "train_frac": 0.6,
            "top_k": 20,
            "fee": 0.0003,
            "slippage": 0.0,
            "stamp": 0.0005,
            "account_size": 1e6,
            "impact_k": 0.5,
            "window": 12,
            "min_abs_ic": 0.03,
        },
        "factor_expressions": {
            "momentum": "close / close.shift(20) - 1",
            "reversal": "close.shift(20) / close - 1",
            "vol20": "close.pct_change().rolling(20).std() * sqrt(252)",
            "liquidity": "amount.rolling(20).mean() / 1e8",
        },
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return manifest


def compute(out: Path, manifest: dict) -> dict:
    from mqt.expressions.engine import FactorDef
    from mqt.research.factor_combo import combo_weights
    from mqt.research.factor_refine import split_panel
    from mqt.research.factor_timing import factor_timing
    from mqt.research.ic_report import cross_sectional_ic_report
    from mqt.research.panel_builder import _compute_panel, _rows_to_frame
    from mqt.research.regime_combo import regime_combo3, regime_labels3
    from mqt.research.tradable import trading_day_forward

    for name, expected in manifest["files"].items():
        if sha256(out / name) != expected:
            raise ValueError(f"冻结数据哈希不一致: {name}")
    bars = pd.read_csv(out / "bars.csv.gz", dtype={"symbol": str}, parse_dates=["date"])
    benchmark = pd.read_csv(out / "benchmark.csv.gz", dtype={"symbol": str}, parse_dates=["date"])
    params = manifest["parameters"]
    factors = [
        FactorDef(key, key, expression)
        for key, expression in manifest["factor_expressions"].items()
    ]
    rows = []
    for symbol, group in bars.groupby("symbol", sort=True):
        row = _compute_panel(
            symbol,
            group.set_index("date"),
            params["horizon"],
            start=params["start"],
            freq=params["freq"],
            factors=factors,
        )
        if row is not None:
            rows.append(row)
    panel = _rows_to_frame(rows)
    if panel is None:
        raise ValueError("冻结样本面板为空")
    # 不完整尾部只作可用性检查，不参与已实现收益的样本外评估。
    panel = panel.dropna(subset=["fwd_ret"])
    train, test = split_panel(panel, params["train_frac"])
    price = benchmark[benchmark["symbol"] == "000300"]
    total = benchmark[benchmark["symbol"] == "H00300"]
    index_bars = total if not total.empty else price
    if price.empty or index_bars.empty:
        raise ValueError("冻结样本缺沪深300 基准")
    close = index_bars.set_index("date")["close"]
    index = {
        day: trading_day_forward(close, pd.Timestamp(day), params["horizon"])
        for day in panel["date"].unique()
    }
    report = cross_sectional_ic_report(train, factors, min_abs_ic=0)
    weights = combo_weights(report)
    if not weights:
        raise ValueError("训练截面不足 50 只或无有效因子 IC；请增加 --stocks")
    keys = [f.key for f in factors]
    common = {
        key: params[key]
        for key in ("top_k", "fee", "slippage", "stamp", "account_size", "impact_k")
    }
    regime = regime_combo3(
        test,
        bull_keys=keys,
        bear_keys=keys,
        chop_keys=keys,
        bull_weights=weights,
        bear_weights=weights,
        chop_weights=weights,
        regime=regime_labels3(price),
        index_fwd=index,
        **common,
    )
    timing = factor_timing(
        panel,
        keys,
        window=params["window"],
        min_abs_ic=params["min_abs_ic"],
        train_frac=params["train_frac"],
        index_fwd=index,
        **common,
    )
    timing = timing["out_of_sample"]
    return {
        "panel_rows": len(panel),
        "panel_stocks": len(rows),
        "benchmark_kind": "total_return" if not total.empty else "price",
        "label_timing": train.attrs["label_timing"],
        "regime_weights": weights,
        "regime": {key: regime[key] for key in ("months", "metrics", "monthly")},
        "timing": {key: timing[key] for key in ("months", "metrics", "monthly", "label_timing")},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=ROOT / "mqt.db")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stocks", type=int, default=600)
    parser.add_argument("--start", default="2014-01-01")
    parser.add_argument("--end", default="2026-09-25")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    manifest = (
        json.loads((args.out / "manifest.json").read_text())
        if args.verify
        else freeze(args.database, args.out, args.stocks, args.start, args.end)
    )
    if manifest["source_sha256"] != code_hash():
        raise ValueError("源代码与冻结版本不一致，请恢复对应版本或新建快照")
    results, elapsed = [], []
    warning_counts: Counter[str] = Counter()
    for _ in range(2):
        start = time.perf_counter()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            results.append(compute(args.out, manifest))
        warning_counts.update(f"{w.category.__name__}: {w.message}" for w in caught)
        elapsed.append(time.perf_counter() - start)
    canonical = [json.dumps(r, sort_keys=True, allow_nan=False) for r in results]
    if canonical[0] != canonical[1]:
        raise ValueError("两次独立构建／计算结果不一致")
    evidence = {
        "warnings": dict(warning_counts),
        "reproducible": True,
        "elapsed_seconds": elapsed,
        "manifest": manifest,
        "result_sha256": hashlib.sha256(canonical[0].encode()).hexdigest(),
        "result": results[0],
    }
    (args.out / "verification.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n"
    )
    print(
        json.dumps(
            {key: evidence[key] for key in ("reproducible", "elapsed_seconds", "result_sha256")},
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
