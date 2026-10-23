"""冻结 v7 默认因子及原始数据，核对重算与面板缓存的结果。

python scripts/verify_regime_snapshot.py --out data/research-evidence/v7-20261008
python scripts/verify_regime_snapshot.py --out data/research-evidence/v7-20261008 --verify

生产库仅以只读事务访问；重算不连接生产库，不读写生产面板缓存。
股票池使用当前名单及当前市值抽样，不宣称历史成分股无幸存者偏差。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import sqlite3
import subprocess
import sys
import time
import warnings
from collections import Counter
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import duckdb
import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def code_hash() -> str:
    digest = hashlib.sha256()
    for path in sorted((ROOT / "src" / "mqt").rglob("*.py")):
        digest.update(str(path.relative_to(ROOT)).encode())
        digest.update(path.read_bytes())
    digest.update(Path(__file__).read_bytes())
    return digest.hexdigest()


def _write_parquet(frame: pd.DataFrame, path: Path) -> None:
    with duckdb.connect() as db:
        db.register("frozen_frame", frame)
        db.execute("COPY frozen_frame TO ? (FORMAT PARQUET)", [str(path)])


def _read_parquet(path: Path) -> pd.DataFrame:
    with duckdb.connect() as db:
        return db.execute("SELECT * FROM read_parquet(?)", [str(path)]).df()


def freeze(database: Path, out: Path, stocks: int = 5000) -> dict:
    from mqt.api.routes.mining_signals import (
        _DEFAULT_BEAR_KEYS,
        _DEFAULT_BULL_KEYS,
        _DEFAULT_CHOP_KEYS,
        RegimeComboRequest,
    )
    from mqt.research.factor_refine import DEFAULT_RISK_KEYS
    from mqt.research.factor_service import resolve_factors, universe_symbols

    req = RegimeComboRequest(max_stocks=stocks, three_state=True, async_run=False)
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError("快照目录非空；使用 --verify 或新目录")
    uri = database.resolve().as_uri() + "?mode=ro"
    engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True))
    files, parts = {}, []
    source_rows, valuation_rows = 0, 0
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA query_only=ON")
        connection.exec_driver_sql("BEGIN")
        with Session(bind=connection) as session:
            symbols = universe_symbols(session, stocks, None)
            all_factors, _ = resolve_factors(session)
        keys = set(_DEFAULT_BULL_KEYS + _DEFAULT_BEAR_KEYS + _DEFAULT_CHOP_KEYS)
        keys.update(DEFAULT_RISK_KEYS)
        factors = [f for f in all_factors if f.key in keys]
        if keys - {f.key for f in factors}:
            raise ValueError("默认因子定义不完整")
        db = connection.connection.driver_connection
        warmup = (pd.Timestamp(req.start) - pd.Timedelta(days=365)).strftime("%Y-%m-%d")
        for offset in range(0, len(symbols), 200):
            batch = symbols[offset : offset + 200]
            placeholders = ",".join("?" for _ in batch)
            bars = pd.read_sql_query(
                "SELECT symbol,date,open,high,low,close,volume,amount,change_pct FROM bars "
                f"WHERE adjust='qfq' AND symbol IN ({placeholders}) AND date>=? "
                "ORDER BY symbol,date", db, params=[*batch, warmup],
            )
            valuations = pd.read_sql_query(
                "SELECT symbol,date,pb FROM valuation_bars "
                f"WHERE symbol IN ({placeholders}) ORDER BY symbol,date", db, params=batch,
            )
            names = [f"bars-{offset // 200:03d}.parquet", f"pb-{offset // 200:03d}.parquet"]
            for frame, name in zip((bars, valuations), names, strict=True):
                _write_parquet(frame, out / name)
                files[name] = sha256(out / name)
            parts.append({"bars": names[0], "pb": names[1]})
            source_rows += len(bars)
            valuation_rows += len(valuations)
            print(f"freeze {min(offset + 200, len(symbols))}/{len(symbols)}", flush=True)
        benchmark = pd.read_sql_query(
            "SELECT symbol,date,close FROM bars WHERE "
            "(symbol='H00300' AND adjust='none') OR (symbol='000300' AND adjust='qfq') "
            "ORDER BY symbol,date", db,
        )
        _write_parquet(benchmark, out / "benchmark.parquet")
        files["benchmark.parquet"] = sha256(out / "benchmark.parquet")
    engine.dispose()
    manifest = {
        "schema_version": 1,
        "scope": "current v7 defaults; current universe; fresh64/cached64; legacy32/3000 controls",
        "source_database": str(database.resolve()),
        "source_sha256": code_hash(),
        "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "symbols": symbols,
        "source_rows": source_rows,
        "valuation_rows": valuation_rows,
        "files": files,
        "parts": parts,
        "request": req.model_dump(),
        "bull_keys": _DEFAULT_BULL_KEYS,
        "bear_keys": _DEFAULT_BEAR_KEYS,
        "chop_keys": _DEFAULT_CHOP_KEYS,
        "factor_definitions": [
            {"key": f.key, "name": f.name, "expression": f.render(),
             "group": f.group, "category": f.category} for f in factors
        ],
        "panel_policy": {"freq": "M", "horizon": 20, "per_stock_bar_limit": 3000,
                         "fundamental_cols": ["pb"], "warmup_days": 365},
        "regime_policy": {"ma_window": 200, "band_pct": 0.02, "confirm_days": 3},
        "scenarios": [0.0, 1_000_000.0, 100_000_000.0],
        "environment": {"python": sys.version, "sqlite": sqlite3.sqlite_version,
                        **{name: importlib.metadata.version(name)
                           for name in ("numpy", "pandas", "duckdb", "SQLAlchemy", "scikit-learn")}},
    }
    # 保留工作区源码，未提交改动也能在独立目录恢复和复算。
    with ZipFile(out / "source.zip", "w", compression=ZIP_DEFLATED) as archive:
        for path in sorted((ROOT / "src" / "mqt").rglob("*.py")):
            archive.write(path, path.relative_to(ROOT))
        archive.write(Path(__file__), Path(__file__).relative_to(ROOT))
    manifest["files"]["source.zip"] = sha256(out / "source.zip")
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return manifest


def build_rows(out: Path, manifest: dict) -> list:
    from mqt.expressions.engine import FactorDef
    from mqt.research.panel_builder import _compute_panel

    factors = [FactorDef(**f) for f in manifest["factor_definitions"]]
    rows = {}
    for part in manifest["parts"]:
        bars = _read_parquet(out / part["bars"])
        valuations = _read_parquet(out / part["pb"])
        bars["date"] = pd.to_datetime(bars["date"])
        valuations["date"] = pd.to_datetime(valuations["date"])
        pb = {symbol: group.set_index("date")["pb"].dropna()
              for symbol, group in valuations.groupby("symbol", sort=False)}
        for symbol, group in bars.groupby("symbol", sort=False):
            frame = group.set_index("date").iloc[-manifest["panel_policy"]["per_stock_bar_limit"]:]
            series = pb.get(symbol)
            if series is not None and not series.empty:
                frame["pb"] = series.reindex(frame.index).ffill()
            row = _compute_panel(symbol, frame, 20, manifest["request"]["start"], factors=factors)
            if row is not None:
                rows[symbol] = row
        print(f"build {len(rows)}/{len(manifest['symbols'])}", flush=True)
    return [rows[s] for s in manifest["symbols"] if s in rows]


def evaluate(panel: pd.DataFrame, benchmark: pd.DataFrame, manifest: dict) -> dict:
    from mqt.expressions.engine import FactorDef
    from mqt.research.factor_combo import combo_weights
    from mqt.research.factor_refine import split_panel
    from mqt.research.ic_report import cross_sectional_ic_report
    from mqt.research.kernels import monthly_grid_metrics
    from mqt.research.regime_combo import regime_combo3, regime_labels3
    from mqt.research.tradable import trading_day_forward

    req = manifest["request"]
    factors = [FactorDef(**f) for f in manifest["factor_definitions"]]
    train, test = split_panel(panel, req["train_frac"])
    report = cross_sectional_ic_report(train, factors, min_abs_ic=0)
    weights = {
        state: combo_weights([r for r in report if r["factor"] in manifest[f"{state}_keys"]])
        for state in ("bull", "bear", "chop")
    }
    if not all(weights.values()):
        raise ValueError("IC 报告缺少默认 regime 因子")
    price = benchmark[benchmark["symbol"] == "000300"].tail(5000)
    total = benchmark[benchmark["symbol"] == "H00300"].tail(8000)
    chosen = total if not total.empty else price.tail(8000)
    if price.empty:
        raise ValueError("缺沪深300 价格指数，无法判定状态")
    close = chosen.set_index(pd.to_datetime(chosen["date"]))["close"].astype(float)
    index = {day: trading_day_forward(close, pd.Timestamp(day), req["horizon"])
             for day in test["date"].unique()}
    regime = regime_labels3(price, **manifest["regime_policy"])
    scenarios = {}
    for size in manifest["scenarios"]:
        result = regime_combo3(
            test, regime=regime, top_k=req["top_k"], fee=req["fee"],
            slippage=req["slippage"], account_size=size, impact_k=req["impact_k"],
            index_fwd=index,
            **{f"{state}_keys": manifest[f"{state}_keys"] for state in weights},
            **{f"{state}_weights": weights[state] for state in weights},
        )
        result["metrics_monthly"] = monthly_grid_metrics(result["monthly"])
        scenarios[str(int(size))] = result
    return {"panel_rows": len(panel), "panel_stocks": int(panel["symbol"].nunique()),
            "label_timing": train.attrs["label_timing"], "ic_report": report,
            "weights": weights, "benchmark_kind": "total_return" if not total.empty else "price",
            "scenarios": scenarios}


def compute(out: Path, manifest: dict) -> dict:
    import numpy as np

    from mqt.research.panel_builder import _rows_to_frame
    from mqt.research.panel_cache import _panel_row_pack, _panel_row_unpack

    for name, expected in manifest["files"].items():
        if sha256(out / name) != expected:
            raise ValueError(f"冻结数据哈希不一致: {name}")
    rows = build_rows(out, manifest)
    keys = [f["key"] for f in manifest["factor_definitions"]]
    cached = [_panel_row_unpack(r.symbol, *_panel_row_pack(r, keys), keys) for r in rows]
    # v6 的旧精度作为独立对照，不能把它的读数混进现行结果。
    legacy = [
        _panel_row_unpack(
            r.symbol, json.dumps({"dates": r.dates, "label_ends": r.label_ends}),
            np.array([r.factor_values[key] for key in keys], dtype=np.float32).T.tobytes(),
            np.asarray(r.forward_returns, dtype=np.float32).tobytes(), keys,
        ) for r in rows
    ]
    benchmark = _read_parquet(out / "benchmark.parquet")
    first3000 = set(manifest["symbols"][:3000])
    return {"fresh64": evaluate(_rows_to_frame(rows), benchmark, manifest),
            "cached64": evaluate(_rows_to_frame(cached), benchmark, manifest),
            "legacy32": evaluate(_rows_to_frame(legacy), benchmark, manifest),
            "legacy3000": evaluate(_rows_to_frame([r for r in legacy if r.symbol in first3000]),
                                   benchmark, manifest)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=ROOT / "mqt.db")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stocks", type=int, default=5000)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    manifest = (json.loads((args.out / "manifest.json").read_text()) if args.verify
                else freeze(args.database, args.out, args.stocks))
    if manifest["source_sha256"] != code_hash():
        raise ValueError("源代码与冻结版本不一致，请恢复对应版本或新建快照")
    baseline = args.out / "verification.json"
    if args.verify and not baseline.exists():
        raise ValueError("缺少首次复现结果，不能进行独立验证")
    warnings_count: Counter[str] = Counter()
    results, elapsed = [], []
    for _ in range(1 if args.verify else 2):
        start = time.perf_counter()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            results.append(compute(args.out, manifest))
        warnings_count.update(f"{w.category.__name__}: {w.message}" for w in caught)
        elapsed.append(time.perf_counter() - start)
    canonical = [json.dumps(r, sort_keys=True, allow_nan=False) for r in results]
    if len(canonical) == 2 and canonical[0] != canonical[1]:
        raise ValueError("两次从原始数据构建／计算的结果不一致")
    if results[0].get("fresh64") != results[0].get("cached64"):
        raise ValueError("首次计算与现行缓存的结果不一致")
    result_hash = hashlib.sha256(canonical[0].encode()).hexdigest()
    if args.verify:
        if json.loads(baseline.read_text())["result_sha256"] != result_hash:
            raise ValueError("与已存复现证据的结果不一致")
    evidence = {"reproducible": True, "elapsed_seconds": elapsed, "result_sha256": result_hash,
                "manifest": manifest, "warnings": dict(warnings_count), "result": results[0]}
    path = args.out / ("verification-latest.json" if args.verify else "verification.json")
    path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: evidence[k] for k in ("reproducible", "elapsed_seconds", "result_sha256")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
