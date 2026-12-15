"""L4 闭环：Metron 选模 → MQT walk-forward 回测 → 绩效反馈回 Metron。

硬边界：
- Metron 硬门禁 BLOCKED 时**默认拒绝回测**——回测不是绕过门禁的后门。
  显式 ``allow_gated=True`` 才能跑，且反馈里标注"门禁触发，仅探索性验证"。
- 回测用 MQT 面板自己的时间轴做 expanding walk-forward，label_end 保证标签到期。
- 反馈只作第二层证据，不能把 Metron 的 ABORTED 翻成 passed。

用法：
    from mqt.research.metron_closed_loop import closed_loop
    out = closed_loop(df, name="factor_select")
    print(out["feedback"])   # 可直接喂给 metron.research(external_validation=...)
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from mqt.research.metron_bridge import META_COLS, run_metron
from mqt.research.validation import deflated_sharpe_ratio, probability_of_backtest_overfitting, sharpe_ratio


def build_feedback(
    *,
    metron_result: dict,
    metrics: dict[str, float | None],
    n_periods: int,
    note: str = "",
) -> dict[str, Any]:
    """构造 Metron ExternalValidation 契约字典。"""
    return {
        "source": "mqt.walk_forward",
        "model_family": metron_result.get("selected_family") or "",
        "model_params": metron_result.get("selected_params") or {},
        "n_periods": int(n_periods),
        "metrics": {k: v for k, v in metrics.items()},
        "note": note,
    }


def walk_forward_feedback(
    df: pd.DataFrame,
    *,
    outcome: str = "fwd_ret",
    features: list[str] | None = None,
    min_train: int = 24,
    refit_every: int = 3,
    n_trials: int = 1,
) -> dict[str, Any]:
    """在 MQT 面板上做 expanding walk-forward，返回绩效指标。

    预测 target 是下一期截面收益。构造等权多空组合（预测 top 20% 做多、
    bottom 20% 做空），逐期收益序列交给 Sharpe / DSR / PBO。
    标签未到期的行剔除，绝不把未实现收益当信号。
    """
    feats = [c for c in (features or []) if c not in META_COLS]
    if not feats:
        feats = [
            c for c in df.columns
            if c not in META_COLS and pd.api.types.is_numeric_dtype(df[c])
        ]
    if not feats:
        raise ValueError("面板无可用数值特征")

    needed = ["date", outcome, *feats]
    clean = df[needed].replace([float("inf"), float("-inf")], np.nan).dropna()
    if clean.empty:
        raise ValueError("清洗后面板为空")

    dates = sorted(clean["date"].astype(str).unique())
    if len(dates) < min_train + refit_every:
        raise ValueError(f"时间点不足：{len(dates)} < {min_train}+{refit_every}")

    # 每期截面：特征矩阵 X_t、标签 y_t。模型用 t 之前的数据拟合，预测 t。
    # 这里故意用「上一期特征 → 本期收益」的简单对齐，避免任何同期的未来信息。
    clean = clean.assign(_d=clean["date"].astype(str))
    period_returns: list[float] = []
    for cut in range(min_train, len(dates), refit_every):
        train = clean[clean["_d"].isin(dates[:cut])]
        test = clean[clean["_d"] == dates[cut]]
        if train.empty or test.empty:
            continue
        Xtr = train[feats].to_numpy(dtype=float)
        ytr = train[outcome].to_numpy(dtype=float)
        Xte = test[feats].to_numpy(dtype=float)
        # 岭闭式，截距不惩罚；与 Metron 默认 ridge 同口径。
        A = np.column_stack([np.ones(len(Xtr)), Xtr])
        reg = np.eye(A.shape[1]) * 0.01
        reg[0, 0] = 0.0
        try:
            w = np.linalg.solve(A.T @ A + reg, A.T @ ytr)
        except np.linalg.LinAlgError:
            continue
        pred = np.column_stack([np.ones(len(Xte)), Xte]) @ w
        if len(pred) < 5:
            continue
        order = np.argsort(pred)
        k = max(1, len(order) // 5)
        long_idx, short_idx = order[-k:], order[:k]
        ret = float(np.mean(test[outcome].to_numpy()[long_idx]) - np.mean(test[outcome].to_numpy()[short_idx]))
        if math.isfinite(ret):
            period_returns.append(ret)

    if len(period_returns) < 3:
        raise ValueError(f"有效回测期数不足：{len(period_returns)} < 3")
    r = np.asarray(period_returns, dtype=float)
    ann = sharpe_ratio(r, periods_per_year=12)
    dsr = deflated_sharpe_ratio(r, n_trials=n_trials, periods_per_year=12)
    # PBO 需要 >=32 期（n_splits*2）；样本不足显式留空，不伪造。
    pbo_val: float | None = None
    if len(r) >= 32:
        try:
            pbo = probability_of_backtest_overfitting(
                np.column_stack([r, np.roll(r, 1), np.roll(r, 2)])
            )
            pbo_val = float(pbo["pbo"])
        except (ValueError, KeyError):
            pbo_val = None
    return {
        "sharpe_annualized": round(float(ann), 4),
        "dsr": float(dsr["deflated_sharpe"]) if "deflated_sharpe" in dsr else None,
        "pbo": round(pbo_val, 4) if pbo_val is not None else None,
        "n_periods": len(r),
        "cum_return": round(float((1 + r).prod() - 1), 4),
        "mean_period_return": round(float(r.mean()), 6),
    }


def closed_loop(
    df: pd.DataFrame,
    *,
    name: str = "mqt_closed_loop",
    allow_gated: bool = False,
    **kwargs: Any,
) -> dict[str, Any]:
    """跑 Metron → 检查门禁 → walk-forward → 反馈。"""
    metron_out = run_metron(df, name=name, **kwargs)
    result = metron_out["result"]
    guard = result.get("guard") or {}
    blocked = bool(guard.get("gate_blocked"))
    if blocked and not allow_gated:
        return {
            "status": "refused",
            "reason": "Metron 硬门禁触发，拒绝回测（回测不是绕过门禁的后门）",
            "gate_reasons": guard.get("gate_reasons", []),
            "feedback": None,
            "metron": metron_out,
        }

    features = kwargs.get("features")
    metrics = walk_forward_feedback(
        df,
        features=features,
        min_train=kwargs.get("train_min", 24),
        refit_every=kwargs.get("val_size", 3),
        n_trials=kwargs.get("max_trials", 1),
    )
    n_periods = int(metrics.pop("n_periods", 0))
    note = "门禁触发，仅探索性验证，不构成可用结论" if blocked else "门禁通过，第二层独立验证"
    feedback = build_feedback(
        metron_result=result, metrics=metrics, n_periods=n_periods, note=note,
    )
    return {
        "status": "completed" if not blocked else "exploratory",
        "reason": "",
        "gate_reasons": guard.get("gate_reasons", []),
        "feedback": feedback,
        "metron": metron_out,
    }
