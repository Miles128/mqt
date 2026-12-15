"""从 MQT 真实因子面板跑一次 Metron 模型选择，报告归档到 research-evidence。

用法：
    uv run python scripts/metron_select.py \
        --symbols 000001 600519 --factors mom reversal \
        --start 2022-01-01 --name mom_reversal_check

不传 --symbols 时取全市场前 --max-stocks 只（默认 300）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from mqt.db.models import UniverseStock  # noqa: E402
from mqt.db.session import SessionLocal  # noqa: E402
from mqt.expressions.factors_registry import builtin_factors  # noqa: E402
from mqt.research.metron_bridge import run_metron  # noqa: E402
from mqt.research.panel_cache import build_panel_cached  # noqa: E402
from sqlalchemy import select  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="*", help="股票代码；不传则取全市场前 N 只")
    ap.add_argument("--max-stocks", type=int, default=300)
    ap.add_argument("--factors", nargs="+", default=["mom", "reversal"])
    ap.add_argument("--start", default="2022-01-01")
    ap.add_argument("--name", default="mqt_factor_select")
    ap.add_argument("--max-trials", type=int, default=20)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()

    available = {f.key: f for f in builtin_factors()}
    missing = [k for k in args.factors if k not in available]
    if missing:
        print(f"未知因子 {missing}；可用因子示例: {sorted(available)[:12]}")
        return 2
    factors = [available[k] for k in args.factors]

    with SessionLocal() as session:
        if args.symbols:
            symbols = args.symbols
        else:
            symbols = session.execute(
                select(UniverseStock.symbol).limit(args.max_stocks)
            ).scalars().all()
    print(f"面板: {len(symbols)} 只 × {len(factors)} 因子, 起点 {args.start}")

    df = build_panel_cached(
        symbols, factors, start=args.start, max_stocks=args.max_stocks, workers=args.workers
    )
    if df is None or df.empty:
        print("面板为空，退出")
        return 1

    out_dir = ROOT / "data" / "research-evidence" / f"metron-{args.name}"
    result = run_metron(
        df,
        name=args.name,
        out_dir=out_dir,
        max_trials=args.max_trials,
        train_min=18,
        val_size=6,
        test_size=6,
    )
    s = result["summary"]
    print(f"\n完成: status={s['status']} family={s['family']} {s['params']}")
    print(f"  test RMSE={s['rmse']:.6f} vs baseline={s['baseline_rmse']:.6f} "
          f"beats={s['beats_baseline']} guard={s['guard']}")
    print(f"  报告: {out_dir / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
