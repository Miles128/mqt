"""简易 ML：因子 → 收益预测。

务实选型（个人量化不碰深度学习）：
- 主模型：sklearn HistGradientBoostingRegressor（树模型，可解释、过拟合可控）；
- 线性基准：Lasso（防过拟合头号对照——非线性模型必须显著优于线性才可信）；
- 评估：walk-forward 滚动训练（无前视），测试段月度 IC/ICIR、分层多空价差、特征重要性。
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import Lasso
from sklearn.metrics import mean_squared_error

from mqt.expressions.engine import FactorDef, eval_factor

logger = logging.getLogger(__name__)

_DEFAULT_FEATURES = (
    "mom20",
    "reversal20",
    "vol20",
    "rsi14",
    "macd_hist",
    "boll_pos",
    "liquidity20",
    "amplitude5",
)

_ModelFactory = Callable[[], Any]


@dataclass
class MlReport:
    model_name: str
    horizon: int
    features: list[str]
    test_ic: float
    lasso_test_ic: float
    test_ic_ir: float
    beats_baseline: bool
    test_rmse: float
    quantile_spread: float
    top_quantile_return: float
    bottom_quantile_return: float
    importance: list[dict[str, object]]
    predictions: list[dict[str, object]]
    actuals: list[dict[str, object]]
    dates: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_name": self.model_name,
            "horizon": self.horizon,
            "features": self.features,
            "test_ic": round(self.test_ic, 4),
            "lasso_test_ic": round(self.lasso_test_ic, 4),
            "test_ic_ir": round(self.test_ic_ir, 4),
            "beats_baseline": self.beats_baseline,
            "test_rmse": round(self.test_rmse, 6),
            "quantile_spread": round(self.quantile_spread, 4),
            "top_quantile_return": round(self.top_quantile_return, 4),
            "bottom_quantile_return": round(self.bottom_quantile_return, 4),
            "importance": self.importance,
            "predictions": self.predictions,
            "actuals": self.actuals,
            "dates": self.dates,
        }


def build_feature_matrix(
    df: pd.DataFrame,
    features: list[str],
    factors: list[FactorDef] | None = None,
) -> pd.DataFrame:
    """特征矩阵：每个因子 shift(1)（用 T 日因子预测 T+1..T+H，防前视）。"""
    df_idx = df.set_index(pd.to_datetime(df["date"]))
    cols: dict[str, pd.Series] = {}
    for key in features:
        factor = next((f for f in (factors or []) if f.key == key), None)
        if factor is None:
            raise ValueError(f"因子 {key} 不存在")
        cols[key] = eval_factor(df_idx, factor, factors).shift(1)
    return pd.DataFrame(cols)


def _walk_forward_predict(
    x: pd.DataFrame,
    y: pd.Series,
    factory: _ModelFactory,
    min_train: int,
    refit_every: int,
    label_end: pd.Series,
) -> pd.Series:
    """expanding 窗口 + 定期重训，只预测窗口之外（无前视）。"""
    preds = pd.Series(np.nan, index=y.index)
    end = min_train
    while end < len(y):
        model = factory()
        eligible = label_end.iloc[:end] < x.index[end]
        if not eligible.any():
            raise ValueError("没有已到期的训练标签")
        model.fit(x.iloc[:end].loc[eligible], y.iloc[:end].loc[eligible])
        chunk_end = min(end + refit_every, len(y))
        preds.iloc[end:chunk_end] = model.predict(x.iloc[end:chunk_end])
        end = chunk_end
    return preds


def _monthly_ic(pred: pd.Series, actual: pd.Series) -> tuple[float, float]:
    joint = pd.concat([pred.rename("pred"), actual.rename("actual")], axis=1).dropna()
    if len(joint) < 30:
        return 0.0, 0.0
    joint["month"] = joint.index.to_period("M")
    ics = joint.groupby("month").apply(
        lambda g: g["pred"].corr(g["actual"], method="spearman"), include_groups=False
    )
    ics = ics.dropna()
    if len(ics) < 2:
        return float(joint["pred"].corr(joint["actual"], method="spearman")), 0.0
    mean_ic = float(ics.mean())
    std_ic = float(ics.std(ddof=1))
    return mean_ic, (mean_ic / std_ic if std_ic > 0 else 0.0)


def _quantile_stats(pred: pd.Series, actual: pd.Series) -> dict[str, float]:
    joint = pd.concat([pred.rename("pred"), actual.rename("actual")], axis=1).dropna()
    if len(joint) < 50:
        return {"quantile_spread": 0.0, "top": 0.0, "bottom": 0.0}
    joint["q"] = pd.qcut(joint["pred"], 5, labels=False, duplicates="drop")
    top = joint[joint["q"] == 4]["actual"].mean()
    bottom = joint[joint["q"] == 0]["actual"].mean()
    return {"quantile_spread": float(top - bottom), "top": float(top), "bottom": float(bottom)}


def train_ml(
    df: pd.DataFrame,
    *,
    features: list[str] | None = None,
    horizon: int = 5,
    min_train: int = 504,
    refit_every: int = 63,
    factors: list[FactorDef] | None = None,
) -> MlReport:
    """单标的 walk-forward：GBM 主模型 + Lasso 线性基准对照。"""
    feature_keys = list(features) if features else list(_DEFAULT_FEATURES)
    matrix = build_feature_matrix(df, feature_keys, factors)
    close = df.set_index(pd.to_datetime(df["date"]))["close"]
    labels = (close.shift(-horizon) / close - 1).rename("fwd")

    label_end = pd.Series(close.index, index=close.index).shift(-horizon)
    joint = pd.concat([matrix, labels], axis=1).replace([np.inf, -np.inf], np.nan).dropna()
    label_end = label_end.reindex(joint.index)
    if len(joint) < min_train + 60:
        raise ValueError(f"样本不足：需至少 {min_train + 60} 根，当前 {len(joint)}")

    x, y = joint[feature_keys], joint["fwd"]

    def _gbm() -> HistGradientBoostingRegressor:
        return HistGradientBoostingRegressor(max_iter=200, learning_rate=0.08, random_state=42)

    def _lasso() -> Lasso:
        return Lasso(alpha=0.005, random_state=42)

    preds_gbm = _walk_forward_predict(x, y, _gbm, min_train, refit_every, label_end)
    preds_lasso = _walk_forward_predict(x, y, _lasso, min_train, refit_every, label_end)

    pred = preds_gbm.iloc[min_train:]
    actual = y.iloc[min_train:]
    valid = pred.dropna()
    eval_actual = actual.loc[valid.index]

    test_ic = float(valid.corr(eval_actual, method="spearman"))
    lasso_valid = preds_lasso.loc[valid.index]
    lasso_ic = float(lasso_valid.corr(eval_actual, method="spearman"))
    mean_ic, ic_ir = _monthly_ic(valid, eval_actual)
    rmse = float(np.sqrt(mean_squared_error(eval_actual, valid)))

    # 特征重要性：随机森林（HistGradientBoosting 不暴露 importance，RF 是标准参考）
    rf = RandomForestRegressor(n_estimators=100, random_state=42, n_jobs=-1)
    eligible = label_end.iloc[:min_train] < x.index[min_train]
    rf.fit(x.iloc[:min_train].loc[eligible], y.iloc[:min_train].loc[eligible])
    importances = rf.feature_importances_
    importance = [
        {"feature": k, "importance": round(float(v), 4)}
        for k, v in sorted(zip(feature_keys, importances), key=lambda t: t[1], reverse=True)
    ]

    quant = _quantile_stats(valid, eval_actual)
    logger.info(
        "ML 训练完成: %d 样本, GBM IC=%.4f, Lasso IC=%.4f, 多空价差=%.4f",
        len(valid),
        test_ic,
        lasso_ic,
        quant["quantile_spread"],
    )
    return MlReport(
        model_name="HistGradientBoosting + Lasso",
        horizon=horizon,
        features=feature_keys,
        test_ic=test_ic,
        lasso_test_ic=lasso_ic,
        test_ic_ir=ic_ir,
        beats_baseline=test_ic > lasso_ic,
        test_rmse=rmse,
        quantile_spread=quant["quantile_spread"],
        top_quantile_return=quant["top"],
        bottom_quantile_return=quant["bottom"],
        importance=importance,
        predictions=[
            {"time": ts.strftime("%Y-%m-%d"), "value": round(float(v), 6)}
            for ts, v in valid.items()
        ],
        actuals=[
            {"time": ts.strftime("%Y-%m-%d"), "value": round(float(v), 6)}
            for ts, v in eval_actual.items()
        ],
        dates=[ts.strftime("%Y-%m-%d") for ts in valid.index],
    )
