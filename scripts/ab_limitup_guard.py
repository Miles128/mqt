"""涨停护栏 A/B：同一次进程、同一份数据、同一套策略，只切换护栏开/关。

动机：护栏修复后 v6 月频全市场样本外超额从 +3.75% 变成 −0.75%。摆动远大于
1.4% 的格子剔除比例，必须先排除「是数据漂移造成的」再改简报。

off 臂复现修复前的**真实**行为（不是"没有护栏"）：修复前读 bars.change_pct，
该列全库 NULL → 涨跌停分支永远 return True，护栏退化成"只看 volume>0"。
"""
from __future__ import annotations

import contextlib
import json
import pathlib
import sys
import time
from collections.abc import Iterator

from mqt.api.routes.mining_signals import TimingComboRequest, _compute_timing_combo
from mqt.db.session import SessionLocal
from mqt.research import factor_service, panel_builder, panel_cache

OUT = pathlib.Path("/tmp/mqt_ab_guard")
OUT.mkdir(exist_ok=True)

CONFIGS: dict[str, TimingComboRequest] = {
    "v6_M_full": TimingComboRequest(freq="M", hold_months=1, max_stocks=5000),
    "D600": TimingComboRequest(freq="D", hold_months=1, max_stocks=600),
}

# 面板列 → 机制检查用的白名单（缺列则跳过该维度）
PROBE_COLS = ("liquidity",)


def _volume_only(symbol: str, *, volume, **_ignored) -> bool:
    """修复前的等价行为：只有停牌/零成交这道护栏真正生效。"""
    try:
        vol = float(volume)
    except (TypeError, ValueError):
        return False
    return vol == vol and vol > 0


@contextlib.contextmanager
def _captured_panel() -> Iterator[dict[str, object]]:
    """截下 get_cross_panel 实际交付的面板，只做格子统计，不参与任何计算。"""
    box: dict[str, object] = {}
    original = factor_service.build_panel_cached

    def wrapper(*args, **kwargs):
        frame = original(*args, **kwargs)
        if frame is not None:
            keep = ["date", "symbol", "fwd_ret"] + [c for c in PROBE_COLS if c in frame.columns]
            box["frame"] = frame[keep].copy()
        return frame

    factor_service.build_panel_cached = wrapper
    try:
        yield box
    finally:
        factor_service.build_panel_cached = original


@contextlib.contextmanager
def _guard_disabled() -> Iterator[None]:
    original = panel_builder.is_tradable_bar
    panel_builder.is_tradable_bar = _volume_only
    try:
        yield
    finally:
        panel_builder.is_tradable_bar = original


def _cell_stats(frames: dict[str, object]) -> dict[str, object]:
    """被封板护栏剔除的格子，其后续收益与流动性位置——机制是否成立在这里。"""
    import pandas as pd

    on, off = frames["on"], frames["off"]
    merged = off.merge(on[["date", "symbol"]].assign(kept=True), on=["date", "symbol"], how="left")
    dropped = merged["kept"].isna().to_numpy()
    fwd = pd.to_numeric(merged["fwd_ret"], errors="coerce").to_numpy(dtype=float)

    def block(mask):
        vals = fwd[mask]
        vals = vals[~pd.isna(vals)]
        if vals.size == 0:
            return {"n": 0}
        return {
            "n": int(vals.size),
            "fwd_mean_pct": round(float(vals.mean()) * 100, 4),
            "hit_rate": round(float((vals > 0).mean()), 4),
        }

    out: dict[str, object] = {
        "cells_off": int(len(off)),
        "cells_on": int(len(on)),
        "dropped": int(dropped.sum()),
        "dropped_pct": round(float(dropped.mean()) * 100, 3),
        "dropped_cells": block(dropped),
        "kept_cells": block(~dropped),
    }
    if "liquidity" in off.columns:
        date = merged["date"].to_numpy()
        liq = pd.to_numeric(off["liquidity"], errors="coerce")
        liq_pct = liq.groupby(date).rank(pct=True).to_numpy(dtype=float)
        low = (liq_pct <= 0.2) & ~pd.isna(liq_pct)  # 组合构造用的流动性下限同档
        out["liq_pct_dropped_mean"] = round(float(liq_pct[dropped].mean()), 4)
        out["liq_pct_all_mean"] = round(float(liq_pct[~pd.isna(liq_pct)].mean()), 4)
        out["dropped_share_in_low_liq"] = round(
            float(dropped[low].mean()) * 100, 3
        )
        out["low_liq_dropped"] = block(low & dropped)
        out["low_liq_kept"] = block(low & ~dropped)
    return out


def run(config_label: str) -> dict[str, object]:
    req = CONFIGS[config_label]
    frames: dict[str, object] = {}
    arms: dict[str, object] = {}
    # 两臂都必须绕过面板缓存：同指纹会互相覆盖，且 v5 真缓存不能被 off 臂污染
    panel_cache._PANEL_VERSION = "v5ab"
    panel_cache._cache_store = lambda *a, **k: None

    for arm in ("on", "off"):
        t0 = time.time()
        with _captured_panel() as box:
            ctx = _guard_disabled() if arm == "off" else contextlib.nullcontext()
            with ctx:
                db = SessionLocal()
                try:
                    res = _compute_timing_combo(db, req)
                finally:
                    db.close()
        frames[arm] = box["frame"]
        (OUT / f"{config_label}_{arm}_result.json").write_text(
            json.dumps(res, ensure_ascii=False, default=str)
        )
        arms[arm] = {
            "elapsed_s": round(time.time() - t0),
            "out_of_sample": res.get("out_of_sample"),
            "metrics_monthly": res.get("metrics_monthly"),
        }
        print(f"[{config_label}] arm={arm} done in {arms[arm]['elapsed_s']}s", flush=True)

    payload = {
        "config": config_label,
        "request": req.model_dump(),
        "arms": {a: {k: v for k, v in m.items() if k != "out_of_sample"} for a, m in arms.items()},
        "oos": {a: _pick_oos(m["out_of_sample"]) for a, m in arms.items()},
        "cells": _cell_stats(frames),
    }
    (OUT / f"{config_label}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2))
    print(f"[{config_label}] {json.dumps(payload['oos'], ensure_ascii=False)}", flush=True)
    print(f"[{config_label}] cells {json.dumps(payload['cells'], ensure_ascii=False)}", flush=True)
    return payload


def _pick_oos(oos: object) -> dict[str, object]:
    if not isinstance(oos, dict):
        return {}
    m = oos.get("metrics") or {}
    keys = ("annual_return", "benchmark_annual", "excess_annual", "sharpe", "max_drawdown",
            "turnover", "index_annual", "excess_vs_index")
    return {
        "months": oos.get("months"),
        **{k: m.get(k) for k in keys if k in m},
    }


def main() -> None:
    for lab in (sys.argv[1:] or list(CONFIGS)):
        run(lab)
    print("ALL DONE", flush=True)


if __name__ == "__main__":
    main()
