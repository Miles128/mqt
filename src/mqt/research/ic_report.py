"""截面统计：IC 报告 + 截面 ML（基于宽表面板）。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.expressions.engine import FactorDef


def _as_wide(panel: pd.DataFrame, features: list[str] | None = None) -> pd.DataFrame:
    """长表 → 宽表（宽表直接返回）。

    长表：每行一个 (date, symbol, factor, value, fwd_ret)；
    宽表：每行一个 (date, symbol, fwd_ret, <因子列...>)。
    """
    if "factor" not in panel.columns:
        return panel
    metadata = ["label_end"] if "label_end" in panel.columns else []
    cols = ["date", "symbol", "fwd_ret", "factor", "value", *metadata]
    sub = panel[cols]
    fwd = sub.drop_duplicates(["date", "symbol"])[["date", "symbol", "fwd_ret", *metadata]]
    wide = sub.pivot_table(index=["date", "symbol"], columns="factor", values="value").reset_index()
    wide.columns.name = None
    return wide.merge(fwd, on=["date", "symbol"], how="left")


def cross_sectional_ic_report(
    panel: pd.DataFrame,
    factors: list[FactorDef],
    *,
    min_abs_ic: float = 0.02,
) -> list[dict[str, object]]:
    """面板 → 每因子截面 IC 统计报告（按 |平均 IC| 排序）。

    IC 计算委托唯一内核 kernels.cross_sectional_ic；本函数只做
    "因子元信息拼装 + 筛选 + 排序"。
    """
    from mqt.research.kernels import cross_sectional_ic, ic_stats

    wide = _as_wide(panel)
    factor_keys = [f.key for f in factors if f.key in wide.columns]
    if "fwd_ret" not in wide.columns:
        raise ValueError("面板缺少 fwd_ret 列")
    if not factor_keys:
        return []
    stats = ic_stats(cross_sectional_ic(wide, factor_keys))
    by_key = {f.key: f for f in factors}
    report: list[dict[str, object]] = []
    for key, st in stats.items():
        factor = by_key[key]
        report.append(
            {
                "factor": factor.key,
                "name": factor.name,
                "group": factor.group,
                "category": factor.category,
                "ic_mean": round(st["ic_mean"], 4),
                "ic_ir": round(st["ic_ir"], 4),
                "ic_positive_ratio": round(st["ic_positive_ratio"], 4),
                "samples": int(st["samples"]),
            }
        )
    report.sort(key=lambda r: abs(r["ic_mean"]), reverse=True)
    return [r for r in report if abs(r["ic_mean"]) >= min_abs_ic]


def _score_date(value: object) -> str:
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")  # type: ignore[union-attr]
    return str(value)[:10]


def cross_sectional_ml(
    panel: pd.DataFrame,
    features: list[str],
    *,
    horizon_label: str = "20d",
    train_frac: float = 0.6,
    top_k: int = 20,
    workers: int = 2,
    return_fit: bool = False,
) -> dict[str, object] | tuple[dict[str, object], object, list[dict[str, object]]]:
    """截面 ML：跨股票 GBM（按日期前 60% 训练、后 40% 留出测试，单次拟合）。

    输出：测试段预测 IC、Top-K/Bottom-K 组合未来收益、特征重要性。
    """
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.metrics import mean_squared_error

    wide = _as_wide(panel, features)
    if not set(features).issubset(wide.columns):
        missing = set(features) - set(wide.columns)
        raise ValueError(f"面板缺少特征列: {sorted(missing)}")
    from mqt.research.factor_refine import split_panel
    from mqt.research.label_timing import label_end_dates

    label_end_dates(wide)
    sub = wide[["date", "symbol", *features, "fwd_ret", "label_end"]].copy()
    sub = sub.dropna(subset=["fwd_ret"]).sort_values("date")
    sub["fwd"] = sub["fwd_ret"]
    # 保留 fwd_ret 供统一切分器检查标签到期日。
    if len(sub) < 500:
        raise ValueError(f"面板样本不足：{len(sub)} 行（需 ≥500）")

    train, test = split_panel(sub, train_frac)
    if len(train) < 50 or test.empty:
        raise ValueError("到期隔离后训练或测试样本不足")
    x_train = train[features].fillna(0)
    y_train = train["fwd"]
    model = HistGradientBoostingRegressor(max_iter=200, learning_rate=0.08, random_state=42)
    model.fit(x_train, y_train)

    x_test = test[features].fillna(0)
    pred = model.predict(x_test)
    actual = test["fwd"].values

    ic = float(pd.Series(pred).corr(pd.Series(actual), method="spearman"))
    rmse = float(np.sqrt(mean_squared_error(actual, pred)))

    test_df = test.copy()
    test_df["pred"] = pred
    monthly = test_df.groupby("date")
    top_rets: list[float] = []
    bottom_rets: list[float] = []
    for _date, group in monthly:
        if len(group) < 50:
            continue
        ranked = group.sort_values("pred", ascending=False)
        top = ranked.head(top_k)["fwd"].mean()
        bottom = ranked.tail(top_k)["fwd"].mean()
        if top == top:
            top_rets.append(float(top))
        if bottom == bottom:
            bottom_rets.append(float(bottom))
    top_avg = float(np.mean(top_rets)) if top_rets else 0.0
    bottom_avg = float(np.mean(bottom_rets)) if bottom_rets else 0.0
    from sklearn.ensemble import RandomForestRegressor

    rf = RandomForestRegressor(n_estimators=100, random_state=42, n_jobs=-1)
    rf.fit(x_train, y_train)
    importances = rf.feature_importances_
    importance = [
        {"feature": k, "importance": round(float(v), 4)}
        for k, v in sorted(zip(features, importances), key=lambda t: t[1], reverse=True)
    ]
    payload: dict[str, object] = {
        "label_timing": train.attrs["label_timing"],
        "features": features,
        "test_ic": round(ic, 4),
        "rmse": round(rmse, 6),
        "top_k": top_k,
        "top_avg_forward": round(top_avg, 4),
        "bottom_avg_forward": round(bottom_avg, 4),
        "spread": round(top_avg - bottom_avg, 4),
        "samples": int(len(test)),
        "importance": importance,
    }
    if not return_fit:
        return payload
    scores = [
        {
            "symbol": str(sym),
            "date": _score_date(day),
            "value": float(pred_i),
        }
        for day, sym, pred_i in zip(test["date"].tolist(), test["symbol"].tolist(), pred, strict=False)
    ]
    return payload, model, scores
