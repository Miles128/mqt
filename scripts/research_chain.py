"""数据更新后的研究链：截面 IC → IC 组合 → Regime 轮动 → 因子择时。

按 API 端点同一套计算函数顺序执行，结果写入 mining_tasks（研究简报直接读取）。
用法：

    uv run python scripts/research_chain.py                # 全链路
    uv run python scripts/research_chain.py --stages cross_ic combo

默认参数与前端「全市场月频」一致：5000 只 / M / horizon=20 / 20140101 起。
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from typing import Any

from mqt.api.routes.mining import (
    ComboRequest,
    CrossIcRequest,
    _compute_combo,
    _compute_cross_ic,
)
from mqt.api.routes.mining_signals import (
    RegimeComboRequest,
    TimingComboRequest,
    _compute_regime_combo,
    _compute_timing_combo,
)
from mqt.db.models import MiningTask
from mqt.db.session import SessionLocal
from mqt.tasks import MiningTaskStore, run_async

STAGES = ("cross_ic", "combo", "regime", "timing")


def _run_task(kind: str, body: Callable[[Any, Any], dict[str, object]]) -> dict[str, object]:
    def _body(session, report):
        report(0, "计算中")
        return body(session, report)

    task_id = run_async(
        MiningTaskStore(initial_message="排队中"),
        kind=kind,
        total=1,
        body=_body,
        db_factory=SessionLocal,
    )
    print(f"[{kind}] task #{task_id} 已提交", flush=True)
    while True:
        time.sleep(5)
        with SessionLocal() as db:
            row = db.get(MiningTask, task_id)
            status = row.status if row else "missing"
            message = row.message if row else ""
            result = row.result if row else None
        print(f"[{kind}] #{task_id} {status} {message or ''}", flush=True)
        if status in ("done", "failed", "cancelled", "missing"):
            break
    if status != "done":
        raise SystemExit(f"[{kind}] 任务未成功：{status} {message}")
    return result or {}


def _print_cross_ic(result: dict[str, object]) -> None:
    ranking = result.get("ranking") or []
    print(f"  截面 {result.get('rows')} 行 / {result.get('symbols')} 只 / 有效因子 {result.get('screened')}")
    print(f"  阈值 {result.get('min_abs_ic')}（校准 {result.get('calibrated_threshold')}）")
    for row in ranking[:10]:
        print(
            f"    {row['factor']:<16} IC={row['ic_mean']:+.4f} IR={row['ic_ir']:+.2f} "
            f"近期IC={row.get('recent_ic')} 稳定={'Y' if row.get('recent_pass') else 'N'}"
        )


def _print_metrics(label: str, result: dict[str, object]) -> None:
    oos = result.get("out_of_sample") if isinstance(result.get("out_of_sample"), dict) else result
    metrics = (oos or {}).get("metrics") or {}
    if not metrics:
        print(f"  {label}: 无 metrics（keys={list(result)[:8]}）")
        return
    print(
        f"  {label}: 年化 {metrics.get('annual_return'):.2%} / 基准 {metrics.get('benchmark_annual'):.2%} "
        f"/ 超额 {metrics.get('excess_annual'):.2%} / 回撤 {metrics.get('max_drawdown'):.2%} "
        f"/ Sharpe {metrics.get('sharpe'):.2f} / 期数 {oos.get('months')}"
    )
    if result.get("factor_keys"):
        print(f"    因子: {', '.join(map(str, result['factor_keys']))}")


def main() -> int:
    parser = argparse.ArgumentParser(description="数据更新后的研究链")
    parser.add_argument("--stages", nargs="+", default=list(STAGES), choices=STAGES)
    parser.add_argument("--max-stocks", type=int, default=5000)
    parser.add_argument("--start", default="20140101")
    parser.add_argument("--horizon", type=int, default=20)
    parser.add_argument(
        "--combo-train-frac",
        type=float,
        default=0.6,
        help="IC 组合的定标窗口占比；0 表示全样本内（读数不可评估）",
    )
    args = parser.parse_args()
    combo_train_frac = args.combo_train_frac or None

    common = dict(max_stocks=args.max_stocks, start=args.start, horizon=args.horizon, freq="M")

    for stage in args.stages:
        if stage == "cross_ic":
            result = _run_task(
                "cross_ic",
                lambda s, r: _compute_cross_ic(
                    s,
                    CrossIcRequest(**common, recent_periods=12, workers=1),
                ),
            )
            _print_cross_ic(result)
        elif stage == "combo":
            result = _run_task(
                "combo",
                lambda s, r: _compute_combo(
                    s,
                    ComboRequest(
                        **common,
                        top_n_factors=10,
                        top_k=20,
                        account_size=1_000_000,
                        train_frac=combo_train_frac,
                    ),
                ),
            )
            _print_metrics("IC 组合", result)
        elif stage == "regime":
            result = _run_task(
                "regime",
                lambda s, r: _compute_regime_combo(
                    s, RegimeComboRequest(**common, top_k=30, train_frac=0.6, account_size=1_000_000)
                ),
            )
            _print_metrics("Regime 轮动", result)
        elif stage == "timing":
            result = _run_task(
                "timing",
                lambda s, r: _compute_timing_combo(
                    s,
                    TimingComboRequest(
                        **{k: v for k, v in common.items() if k != "horizon"},
                        horizon=args.horizon,
                        top_k=20,
                        train_frac=0.6,
                        account_size=1_000_000,
                    ),
                ),
            )
            _print_metrics("因子择时", result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
