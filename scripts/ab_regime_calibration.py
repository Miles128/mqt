"""A/B：同一个 75 月窗口里，只换权重的定标段（issue #36 的残留对照）。

简报 11.6 换成真样本外读数后，新表与旧样本内表的**窗口也不一样**
（旧 87 月 2019-04 起 / 新 75 月 2020-05 起），所以两表之差混着"换了段
数据"和"权重不再自证"两块。本脚本只动后者：截面、top_k、成本、回测窗口
逐位相同，唯一差别是 IC 报告吃 `train` 还是吃被回测那段自身
（后者 = #36 修复前的行为）。

做法：`cross_sectional_ic_report` 是 mining_signals 的模块级符号，直接打在
它上面；`split_panel` 只用来偷看切出来的 test 段，不改它的返回，
所以"训练段必须早于回测段"那条断言照旧成立。
"""
from __future__ import annotations

import contextlib
import json
import pathlib
import time

from mqt.api.routes import mining_signals
from mqt.api.routes.mining_signals import RegimeComboRequest, _compute_regime_combo
from mqt.db.session import SessionLocal
from mqt.research import factor_refine

OUT = pathlib.Path("/tmp/mqt_rerun_v6_impact")
OUT.mkdir(exist_ok=True)

# 与 11.6 新表两臂逐字段对齐，只切定标段
JOBS: list[tuple[str, RegimeComboRequest]] = [
    ("v7_insample_on", RegimeComboRequest(freq="M", three_state=True, max_stocks=5000, train_frac=0.6)),
    ("v7_insample_off", RegimeComboRequest(
        freq="M", three_state=True, max_stocks=5000, train_frac=0.6, account_size=0.0
    )),
]


@contextlib.contextmanager
def _calibrate_on_backtest_segment(seen: dict):
    """把 IC 报告的输入换成被回测那段 → 复现 #36 修复前的样本内定标。"""
    original_report = mining_signals.cross_sectional_ic_report
    original_split = factor_refine.split_panel

    def spy_split(panel, train_frac=0.6):
        train, test = original_split(panel, train_frac)
        seen["test"] = test
        seen["train_dates"] = int(train["date"].nunique())
        seen["test_dates"] = int(test["date"].nunique())
        return train, test

    def patched_report(panel, factors, **kwargs):
        # panel 此处是 train 段；换成 test 段即"用被回测那段自己定标"
        return original_report(seen["test"], factors, **kwargs)

    mining_signals.cross_sectional_ic_report = patched_report  # type: ignore[method-assign]
    factor_refine.split_panel = spy_split  # type: ignore[method-assign]
    try:
        yield
    finally:
        mining_signals.cross_sectional_ic_report = original_report  # type: ignore[method-assign]
        factor_refine.split_panel = original_split  # type: ignore[method-assign]


def _pick(res: dict) -> dict:
    keys = ("train_frac", "months", "skipped_months", "metrics_monthly", "avg_turnover",
            "metrics", "cost_model", "bull_weights", "bear_weights", "chop_weights", "regime_counts")
    out = {k: res[k] for k in keys if k in res}
    rows = res.get("monthly") or []
    if rows:
        out["window"] = f"{rows[0]['date']} → {rows[-1]['date']}"
        out["mean_cost_bp"] = round(sum(r["cost"] for r in rows) / len(rows) * 1e4, 1)
    return out


def main() -> None:
    summary: dict[str, object] = {}
    for label, req in JOBS:
        seen: dict = {}
        t0 = time.time()
        print(f"[{time.strftime('%H:%M:%S')}] START {label}", flush=True)
        db = SessionLocal()
        try:
            with _calibrate_on_backtest_segment(seen):
                res = _compute_regime_combo(db, req)
            (OUT / f"{label}.json").write_text(json.dumps(res, ensure_ascii=False, default=str))
            summary[label] = {**_pick(res), **{k: seen[k] for k in seen if k != "test"}}
            print(f"[{time.strftime('%H:%M:%S')}] DONE  {label}  {time.time() - t0:.0f}s", flush=True)
            print("   " + json.dumps(summary[label], ensure_ascii=False, default=str)[:1500], flush=True)
        except Exception as exc:  # noqa: BLE001
            summary[label] = {"error": f"{type(exc).__name__}: {exc}"}
            print(f"[{time.strftime('%H:%M:%S')}] FAIL  {label}: {type(exc).__name__}: {exc}", flush=True)
        finally:
            db.close()
    path = OUT / "summary_ab_regime_calibration.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    print("ALL DONE", flush=True)


if __name__ == "__main__":
    main()
