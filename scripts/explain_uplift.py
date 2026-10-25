"""2024-2026 超额抬升归因 + 换手缓冲实验（面板 v8）。

背景（简报 14.7）：v8 面板下三条策略线在 2024-2026 全部转正，而 2021-2023 多为负。
本轮回答两件事：

1. **抬升来自哪里**：市场 beta（池内等权）／风格 beta（流动性/波动/反转/价值/动量）／
   选股 alpha（同风格对照组之后仍有的残差）。
   做法：复现三态 k30（tf=0.6）逐月持仓，计算
   - 组合毛收益 vs 池内等权（现有报告口径）、沪深 300；
   - 截面风格收益（Fama-MacBeth：fwd_ret ~ 五个风格分位）；
   - 组合风格暴露 × 风格收益 = 风格贡献；
   - 风格匹配基准：每只持仓在风格分位空间取 5 只近邻的平均 fwd_ret。
2. **换手缓冲值不值**：同样选股分数，持仓跌出前 2K/3K 名才卖，比较换手、成本、
   毛/净超额（官方同款成本模型）。

用法：`uv run python scripts/explain_uplift.py`
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd

from mqt.api.routes.mining_common import _split_fundamental_factors
from mqt.api.routes.mining_signals import (
    _DEFAULT_BEAR_KEYS,
    _DEFAULT_BULL_KEYS,
    _DEFAULT_CHOP_KEYS,
    _index_section_returns,
    _merge_lhb_to_panel,
)
from mqt.config import DATA_START
from mqt.data.warehouse import get_bars
from mqt.db.session import SessionLocal
from mqt.research.costs import IMPACT_K, STAMP_DUTY_A, section_impact, turnover_cost
from mqt.research.cross_section import cross_sectional_ic_report
from mqt.research.factor_combo import _monthly_score, combo_weights
from mqt.research.factor_refine import split_panel
from mqt.research.factor_service import get_cross_panel, resolve_factors, universe_symbols
from mqt.research.regime_combo import regime_combo3, regime_labels3

STYLE_KEYS = ("liquidity", "a158_vstd10", "reversal20", "pb", "a158_qtld60")
TOP_K = 30
TRAIN_FRAC = 0.6
ACCOUNT = 1_000_000


def _ann(vals: pd.Series) -> float:
    """几何年化：与官方 metrics 口径一致（月度复利）。"""
    vals = vals.dropna()
    if len(vals) == 0:
        return float("nan")
    return float(np.prod(1.0 + vals) ** (12 / len(vals)) - 1.0)


def _stats(frame: pd.DataFrame) -> dict[str, object]:
    if frame.empty:
        return {}
    excess = frame["combo_gross"] - frame["pool"]
    months = len(frame)
    return {
        "months": months,
        "gross": _ann(frame["combo_gross"]),
        "net": _ann(frame["combo_net"]),
        "pool": _ann(frame["pool"]),
        "index": _ann(frame["index"]),
        "excess_gross": _ann(frame["combo_gross"]) - _ann(frame["pool"]),
        "excess_net": _ann(frame["combo_net"]) - _ann(frame["pool"]),
        "t": float(excess.mean() / (excess.std(ddof=1) / np.sqrt(months))) if months > 2 else float("nan"),
        "pos": float((excess > 0).mean()),
        "ex_top": float(excess.sort_values().iloc[:-1].mean() * 12) if months > 2 else float("nan"),
        "style": float(frame["style"].mean() * 12) if "style" in frame else float("nan"),
        "matched": _ann(frame["matched"]) if "matched" in frame else float("nan"),
        "turnover": float(frame["turnover"].mean()),
        "cost": float(frame["cost"].mean() * 12),
    }


def _run(test, regime, key_sets, weights, buffer_mult: int, style_keys: list[str]) -> pd.DataFrame:
    """buffer_mult=0 时等价 Top K；>0 时持仓跌出 buffer_mult×K 名才卖。"""
    prev_held: set[str] = set()
    rows: list[dict[str, object]] = []
    for day in sorted(test["date"].unique()):
        state = regime.get(pd.Timestamp(str(day)[:10]))
        if state not in key_sets:
            continue
        keys = [k for k in key_sets[state] if k in test.columns]
        if len(keys) < 2:
            continue
        group = test[test["date"] == day]
        score = _monthly_score(group, keys, weights[state])
        group = group.assign(score=score).dropna(subset=["score", "fwd_ret"])
        if len(group) < TOP_K:
            continue
        ranked = group.sort_values("score", ascending=False)
        cutoff = TOP_K if buffer_mult == 0 else TOP_K * buffer_mult
        keep = [s for s in ranked["symbol"].head(cutoff) if s in prev_held][:TOP_K]
        fresh = [s for s in ranked["symbol"].head(cutoff) if s not in keep]
        held = (keep + fresh)[:TOP_K]
        picked = ranked[ranked["symbol"].isin(held)]
        pool = test[(test["date"] == day) & test["fwd_ret"].notna()]
        gross = float(picked["fwd_ret"].mean())
        pool_ew = float(pool["fwd_ret"].mean())

        overlap = len(prev_held & set(held))
        turnover = 1.0 - overlap / max(len(prev_held), 1)
        prev_held = set(held)
        impact = section_impact(picked, account_size=ACCOUNT, top_k=TOP_K, k=IMPACT_K)
        cost = turnover_cost(turnover, 0.0003, 0.0, STAMP_DUTY_A, impact)

        day_ts = pd.Timestamp(str(day)[:10])
        idx = index_fwd.get(day_ts, index_fwd.get(day))

        work = pool.dropna(subset=style_keys).copy()
        work["fwd_ret"] = work["fwd_ret"].clip(
            work["fwd_ret"].quantile(0.01), work["fwd_ret"].quantile(0.99)
        )
        ranks = work[style_keys].rank(pct=True)
        design = np.column_stack([np.ones(len(work)), ranks.to_numpy() - 0.5])
        coef, *_ = np.linalg.lstsq(design, work["fwd_ret"].to_numpy(), rcond=None)
        pool_ranks = pool[style_keys].rank(pct=True)
        tilt = {key: float(pool_ranks.loc[picked.index, key].mean() - 0.5) for key in style_keys}
        style_contrib = float(sum(tilt[k] * coef[i + 1] for i, k in enumerate(style_keys)))

        pool_matrix = pool_ranks.dropna().to_numpy()
        pool_ret = pool.loc[pool_ranks.dropna().index, "fwd_ret"].to_numpy()
        pick_idx = pool_ranks.loc[picked.index].dropna().index
        pick_matrix = pool_ranks.loc[pick_idx].to_numpy()
        if len(pick_matrix) and len(pool_matrix):
            dist = ((pick_matrix[:, None, :] - pool_matrix[None, :, :]) ** 2).sum(axis=2)
            nearest = np.argsort(dist, axis=1)[:, :5]
            matched = float(pool_ret[nearest].mean())
        else:
            matched = float("nan")

        rows.append(
            {
                "date": str(day)[:10],
                "regime": state,
                "combo_gross": gross,
                "combo_net": gross - cost,
                "pool": pool_ew,
                "index": float(idx) if idx is not None else np.nan,
                "style": style_contrib,
                "matched": matched,
                "turnover": turnover,
                "cost": cost,
                "bse": sum(1 for s in held if str(s).startswith(("4", "8", "920"))),
            }
        )
    frame = pd.DataFrame(rows)
    frame["date"] = pd.to_datetime(frame["date"])
    return frame


def _print_segments(label: str, frame: pd.DataFrame) -> None:
    segments = {
        "全窗口": frame,
        "2021-2023": frame[frame["date"] < "2024-01-01"],
        "2024-2026": frame[frame["date"] >= "2024-01-01"],
    }
    print(f"\n### {label}")
    print("段 | 月 | 毛年化 | 净年化 | 池等权 | 指数 | 毛超额 | 净超额 | t | 正占比 | 剔最好月 | 风格 | 匹配 | 换手 | 成本")
    for name, seg in segments.items():
        s = _stats(seg)
        if not s:
            continue
        print(
            f"{name} | {s['months']} | {s['gross']:+.2%} | {s['net']:+.2%} | {s['pool']:+.2%} | {s['index']:+.2%} | "
            f"{s['excess_gross']:+.2%} | {s['excess_net']:+.2%} | {s['t']:.2f} | {s['pos']:.0%} | "
            f"{s['ex_top']:+.2%} | {s['style']:+.2%} | {s['matched']:+.2%} | {s['turnover']:.0%} | {s['cost']:.2%}"
        )


if __name__ == "__main__":
    warnings.filterwarnings("ignore", category=RuntimeWarning)

    with SessionLocal() as db:
        symbols = universe_symbols(db, 5000, None)
        factors, _ = resolve_factors(db)
        factors, _excluded = _split_fundamental_factors(factors, ("pb",))
        panel = get_cross_panel(
            db, symbols, factors, start=DATA_START, horizon=20, freq="M", fundamental_cols=("pb",)
        )
        if panel is None or panel.empty:
            raise SystemExit("面板为空")
        panel = _merge_lhb_to_panel(db, panel, DATA_START, freq="M")
        index_fwd = _index_section_returns(db, panel, 20) or {}
        bench = pd.DataFrame(get_bars(db, "000300", limit=5000))
        regime = regime_labels3(bench, band_pct=0.02, confirm_days=3)
        regime.index = pd.to_datetime(regime.index)

    train, test = split_panel(panel, TRAIN_FRAC)
    report = cross_sectional_ic_report(train, factors, min_abs_ic=0.0)
    weights = {
        "bull": combo_weights([r for r in report if r["factor"] in _DEFAULT_BULL_KEYS]),
        "chop": combo_weights([r for r in report if r["factor"] in _DEFAULT_CHOP_KEYS]),
        "bear": combo_weights([r for r in report if r["factor"] in _DEFAULT_BEAR_KEYS]),
    }
    key_sets = {"bull": _DEFAULT_BULL_KEYS, "chop": _DEFAULT_CHOP_KEYS, "bear": _DEFAULT_BEAR_KEYS}
    style_keys = [k for k in STYLE_KEYS if k in test.columns]
    print(f"风格列：{style_keys} · 样本外月份：{test['date'].nunique()}")

    base = _run(test, regime, key_sets, weights, 0, style_keys)
    _print_segments("基线 Top30（官方同款成本）", base)
    print(f"  北交所(4/8/920 开头) 持仓占比：{base['bse'].sum() / (len(base) * TOP_K):.1%}")
    print("  注：风格回归的因子列与策略选股因子高度重叠，风格贡献只作描述、不作「隐藏 beta」证据。")

    for mult, name in ((2, "缓冲：跌出前 60 名才卖"), (3, "缓冲：跌出前 90 名才卖")):
        buf = _run(test, regime, key_sets, weights, mult, style_keys)
        _print_segments(name, buf)
        for key, mask in (
            ("2021-2023", base["date"] < "2024-01-01"),
            ("2024-2026", base["date"] >= "2024-01-01"),
        ):
            a = _stats(base[mask])
            b = _stats(buf[mask])
            print(
                f"  [{key}] 换手 {a['turnover']:.0%} → {b['turnover']:.0%} · "
                f"成本 {a['cost']:.2%} → {b['cost']:.2%} · 净超额 {a['excess_net']:+.2%} → {b['excess_net']:+.2%}"
            )

    official = regime_combo3(
        test,
        bull_keys=[k for k in _DEFAULT_BULL_KEYS if k in test.columns],
        chop_keys=[k for k in _DEFAULT_CHOP_KEYS if k in test.columns],
        bear_keys=[k for k in _DEFAULT_BEAR_KEYS if k in test.columns],
        bull_weights=weights["bull"],
        chop_weights=weights["chop"],
        bear_weights=weights["bear"],
        regime=regime,
        top_k=TOP_K,
        fee=0.0003,
        account_size=ACCOUNT,
        index_fwd=index_fwd,
    )
    m = official["metrics"]
    print(
        f"\n官方函数复核：{official['months']} 期 · 年化 {m['annual_return']:.2%} · 基准 {m['benchmark_annual']:.2%} · "
        f"超额 {m['excess_annual']:.2%} · 回撤 {m['max_drawdown']:.2%} · 换手 {m['avg_turnover']:.0%}"
    )
    base.to_csv("/tmp/mqt_uplift_attrib.csv", index=False)
    print("逐月明细：/tmp/mqt_uplift_attrib.csv")
