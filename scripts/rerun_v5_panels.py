"""重跑简报头面数字：冲击成本 on/off + 中性化归因消融。

面板仍是 _PANEL_VERSION v5（涨停护栏真正生效）；冲击模型不改面板列，
所以同一份缓存直接复用。只读行情表，不写任务表——旧代码（HTTP 8001
上跑着的进程）不再使用，直接调 compute 函数。
"""
from __future__ import annotations

import contextlib
import json
import pathlib
import time

from mqt.api.routes.mining_signals import (
    RegimeComboRequest,
    TimingComboRequest,
    _compute_regime_combo,
    _compute_timing_combo,
)
from mqt.db.session import SessionLocal

OUT = pathlib.Path("/tmp/mqt_rerun_v6_impact")
OUT.mkdir(exist_ok=True)

# (label, req)：先跑头面数字，长尾的跨频率对比放后面，中途被打断也有结论
JOBS: list[tuple[str, object]] = [
    # 冲击成本 on/off 成对跑：Δ 只归因冲击，其余口径逐位一致
    ("v6_M_hold1_on", TimingComboRequest(freq="M", hold_months=1, max_stocks=5000)),
    ("v6_M_hold1_off", TimingComboRequest(freq="M", hold_months=1, max_stocks=5000, account_size=0.0)),
    ("v6_M_hold3_on", TimingComboRequest(freq="M", hold_months=3, max_stocks=5000)),
    ("v6_M_hold3_off", TimingComboRequest(freq="M", hold_months=3, max_stocks=5000, account_size=0.0)),
    # v7 三臂：#36 修复后权重只用切分点之前那段 IC 定标 → 真样本外。
    # train_frac=0.6 对齐全仓默认与 11.4 的 v6 口径（None 才是全样本内）。
    # 修复前的样本内读数（27.52/25.38/7.33%）不可复现：那时后 50% 段既定标又回测。
    ("v7_regime3_on", RegimeComboRequest(freq="M", three_state=True, max_stocks=5000, train_frac=0.6)),
    ("v7_regime3_off", RegimeComboRequest(freq="M", three_state=True, max_stocks=5000, train_frac=0.6, account_size=0.0)),
    # 归因消融：关掉市值中性化 + 流动性分位剔除（两者由 6554fb0 2026-09-12 引入）
    ("v6_M_no_neutralize", TimingComboRequest(freq="M", hold_months=1, max_stocks=5000, account_size=0.0)),
    # √V 规模曲线：100 万 → 1000 万 → 1 亿，看冲击在什么规模吃掉超额
    ("v6_M_hold1_V1e7", TimingComboRequest(freq="M", hold_months=1, max_stocks=5000, account_size=1e7)),
    ("v6_M_hold1_V1e8", TimingComboRequest(freq="M", hold_months=1, max_stocks=5000, account_size=1e8)),
    ("v7_regime3_V1e8", RegimeComboRequest(freq="M", three_state=True, max_stocks=5000, train_frac=0.6, account_size=1e8)),
    # v7 周频单臂（100 万，含印花税）：horizon 自动对齐到 5 交易日，
    # 复算按 metrics_monthly 的月度网格口径读，才能与 11.4 / 11.6 并排。
    ("v7_W_on", RegimeComboRequest(freq="W", three_state=True, max_stocks=5000, train_frac=0.6)),
]
# 这些 label 需要把 factor_timing 的中性化/流动性门槛关掉
_NO_NEUTRALIZE = {"v6_M_no_neutralize"}


@contextlib.contextmanager
def _neutralize_off():
    """把 _compute_timing_combo 里的 neutralize=True / liquidity_floor=0.2 翻掉。

    factor_timing 是在函数体内 `from ... import` 的，所以补丁打在模块属性上生效。
    """
    import mqt.research.factor_timing as ft

    original = ft.factor_timing

    def patched(*args, **kwargs):
        kwargs["neutralize"] = False
        kwargs["liquidity_floor"] = 0.0
        return original(*args, **kwargs)

    ft.factor_timing = patched
    try:
        yield
    finally:
        ft.factor_timing = original



def _pick(res: dict) -> dict:
    """抽出简报口径需要的字段（顶层摘要 + 月度网格）。"""
    keys = (
        "periods", "oos_periods", "in_sample", "out_of_sample", "excess",
        "annual", "sharpe", "max_drawdown", "turnover", "benchmark_symbol",
        "benchmark_kind", "horizon", "horizon_aligned", "freq", "hold_periods",
        "metrics_monthly", "oos", "metrics", "n_symbols", "rows", "cost_model",
    )
    return {k: res[k] for k in keys if k in res}


def main() -> None:
    import sys

    only = sys.argv[1:]
    jobs = [(lab, r) for lab, r in JOBS if not only or any(o in lab for o in only)]
    summary: dict[str, object] = {}
    for label, req in jobs:
        t0 = time.time()
        print(f"[{time.strftime('%H:%M:%S')}] START {label}", flush=True)
        db = SessionLocal()
        try:
            compute = _compute_timing_combo if isinstance(req, TimingComboRequest) else _compute_regime_combo
            ablate = _neutralize_off() if label in _NO_NEUTRALIZE else contextlib.nullcontext()
            with ablate:
                res = compute(db, req)
            (OUT / f"{label}.json").write_text(json.dumps(res, ensure_ascii=False, default=str))
            summary[label] = _pick(res)
            print(f"[{time.strftime('%H:%M:%S')}] DONE  {label}  {time.time() - t0:.0f}s",
                  flush=True)
            print("   " + json.dumps(summary[label], ensure_ascii=False, default=str)[:1200],
                  flush=True)
        except Exception as exc:  # noqa: BLE001
            summary[label] = {"error": f"{type(exc).__name__}: {exc}"}
            print(f"[{time.strftime('%H:%M:%S')}] FAIL  {label}: {type(exc).__name__}: {exc}",
                  flush=True)
        finally:
            db.close()
    path = OUT / "summary.json"
    if path.exists():  # 增量跑时不覆盖已产出的 label
        summary = {**json.loads(path.read_text()), **summary}
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    print("ALL DONE", flush=True)


if __name__ == "__main__":
    main()
