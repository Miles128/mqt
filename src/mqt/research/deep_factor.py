"""深度因子挖掘：时序 LSTM → 截面收益预测因子。

背景：线性因子（低波动/流动性/价值/龙虎榜）在完整周期下 alpha 有限
（v6 因子级择时 2008 起样本外 +6%），且 2026 近段逆风——尝试用深度
学习从原始量价时序挖取线性因子捕捉不到的非线性模式。

设计：
- 输入：截面日 T 前 N 天（默认 60）的时序特征张量 [n_stocks, N, F]，
  特征为原始量价 + 技术衍生（全市场统一归一化）；
- 模型：2 层 LSTM → 全连接头 → 预测 fwd_ret（20 日）；
- 训练：跨股票 pooled，walk-forward（训练段拟合、测试段预测，无前视），
  MPS/CPU 均可；
- 输出：deep_factor 得分列（可进 timing-combo）+ IC/ICIR 报告 + 与
  sklearn HistGB 同特征对比（验证深度学习是否真超越树模型）。

诚实对照原则（沿用 simple_ml）：非线性模型必须显著优于线性基准才可信。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd
import torch
import torch.nn as nn

logger = logging.getLogger(__name__)

_FEATURE_NAMES = (
    "ret_1d",
    "ret_5d",
    "ret_20d",
    "vol_1d",
    "vol_20d",
    "turnover",
    "amount_log",
    "hl_range",
    "close_pos",
    "rsi_14",
    "ma20_dist",
    "ma60_dist",
)


def _compute_features(df: pd.DataFrame) -> pd.DataFrame:
    """日线 OHLCV → 时序特征矩阵（与 df 同 index，列=_FEATURE_NAMES）。"""
    close = df["close"].astype(float)
    out = pd.DataFrame(index=df.index)
    out["ret_1d"] = close.pct_change()
    out["ret_5d"] = close.pct_change(5)
    out["ret_20d"] = close.pct_change(20)
    out["vol_1d"] = df["volume"].astype(float).pct_change()
    out["vol_20d"] = df["volume"].astype(float).pct_change(20)
    out["turnover"] = df["volume"].astype(float) / df["volume"].astype(float).rolling(20).mean()
    out["amount_log"] = np.log1p(df.get("amount", df["volume"] * df["close"]).astype(float))
    hl = df["high"].astype(float) - df["low"].astype(float)
    out["hl_range"] = hl / close
    out["close_pos"] = (close - df["low"].astype(float)) / (df["high"].astype(float) - df["low"].astype(float) + 1e-9)
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / (loss + 1e-9)
    out["rsi_14"] = 100 - 100 / (1 + rs)
    out["ma20_dist"] = close / close.rolling(20).mean() - 1
    out["ma60_dist"] = close / close.rolling(60).mean() - 1
    return out


def build_tensor_data(
    bars_df: pd.DataFrame,
    *,
    seq_len: int = 60,
    horizon: int = 20,
    month_end: bool = False,
) -> tuple[np.ndarray, np.ndarray, pd.DatetimeIndex, pd.Index]:
    """单股票日线 → (X, y, 日期索引, 截面对齐)。返回特征矩阵（长表后拼）。

    每只股票产出 seq_len 天窗口 → 窗口末日的 fwd_ret 标签。返回：
    X: [n_windows, seq_len, F]，y: [n_windows]，dates: 窗口末日 DatetimeIndex。
    month_end：只保留每月最后一个窗口（全市场训练时把日频窗口压到月频，
    内存可承受，且得分日期能对上月末截面面板）。
    """
    feats = _compute_features(bars_df)
    close = bars_df["close"].astype(float)
    fwd = (close.shift(-horizon) / close - 1).rename("fwd")
    joint = feats.join(fwd)
    # 清洗：丢弃任何 inf/NaN（脏数据：close=0 → pct_change=inf，退市股等）
    joint = joint.replace([np.inf, -np.inf], np.nan).dropna()
    if len(joint) < seq_len + 2:
        raise ValueError(f"样本不足：需 {seq_len + 2} 根，当前 {len(joint)}")

    arr = joint[list(_FEATURE_NAMES)].to_numpy(dtype=np.float32)
    y_arr = joint["fwd"].to_numpy(dtype=np.float32)
    if isinstance(joint.index, pd.DatetimeIndex):
        dates = joint.index
    else:
        dates = pd.DatetimeIndex(pd.to_datetime(bars_df.loc[joint.index, "date"]).values)
    n = len(joint) - seq_len + 1
    starts = list(range(n))
    if month_end:
        end_dates = dates[seq_len - 1 : seq_len - 1 + n]
        last_of_month: dict[tuple[int, int], int] = {}
        for i, day in enumerate(end_dates):
            last_of_month[(int(day.year), int(day.month))] = i
        starts = sorted(last_of_month.values())
    x_windows = np.stack([arr[i : i + seq_len] for i in starts])
    y_labels = y_arr[seq_len - 1 :][starts]
    dates_out = dates[seq_len - 1 :][starts]
    # 每窗口独立标准化（均值 0 方差 1），防未来信息泄漏；clamp 防极端值
    mu = x_windows.mean(axis=1, keepdims=True)
    sd = x_windows.std(axis=1, keepdims=True) + 1e-6
    x_norm = np.clip((x_windows - mu) / sd, -5.0, 5.0)
    return x_norm, y_labels, dates_out, pd.Index(range(len(x_norm)))


class _DeepFactorNet(nn.Module):
    """2 层 LSTM + 全连接头。"""

    def __init__(self, n_features: int, hidden: int = 64) -> None:
        super().__init__()
        self.lstm = nn.LSTM(
            input_size=n_features, hidden_size=hidden, num_layers=2,
            batch_first=True, dropout=0.2,
        )
        self.head = nn.Sequential(
            nn.Linear(hidden, 32),
            nn.ReLU(),
            nn.Dropout(0.2),
            nn.Linear(32, 1),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:  # noqa: D102
        out, _ = self.lstm(x)
        return self.head(out[:, -1, :]).squeeze(-1)


def _train_epoch(
    model: nn.Module,
    x: np.ndarray,
    y: np.ndarray,
    opt: torch.optim.Optimizer,
    device: torch.device,
    batch: int = 512,
    weights: np.ndarray | None = None,
) -> float:
    model.train()
    perm = np.random.permutation(len(x))
    loss_total = 0.0
    n_batches = 0
    for i in range(0, len(perm), batch):
        idx = perm[i : i + batch]
        xb = torch.tensor(x[idx], dtype=torch.float32, device=device)
        yb = torch.tensor(y[idx], dtype=torch.float32, device=device)
        opt.zero_grad()
        pred = model(xb)
        sq = (pred - yb) ** 2
        if weights is not None:
            wb = torch.tensor(weights[idx], dtype=torch.float32, device=device)
            loss = (sq * wb).mean()
        else:
            loss = sq.mean()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
        opt.step()
        loss_total += float(loss.detach())
        n_batches += 1
    return loss_total / max(n_batches, 1)


def _predict(model: nn.Module, x: np.ndarray, device: torch.device, batch: int = 4096) -> np.ndarray:
    model.eval()
    preds: list[np.ndarray] = []
    with torch.no_grad():
        for i in range(0, len(x), batch):
            xb = torch.tensor(x[i : i + batch], dtype=torch.float32, device=device)
            preds.append(model(xb).cpu().numpy())
    return np.concatenate(preds)


def _device() -> str:
    if torch.backends.mps.is_available():
        return "mps"
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


def _lookup_caps(df: pd.DataFrame, dates: pd.DatetimeIndex) -> np.ndarray:
    """窗口末日对齐总市值；缺列或全空则返回 NaN。"""
    if "total_mv" not in df.columns or len(dates) == 0:
        return np.full(len(dates), np.nan)
    frame = df.copy()
    frame["date"] = pd.to_datetime(frame["date"])
    cap = frame.sort_values("date").drop_duplicates("date").set_index("date")["total_mv"]
    cap = pd.to_numeric(cap, errors="coerce").replace(0, np.nan).ffill()
    idx = pd.DatetimeIndex(dates).astype("datetime64[ns]")
    cap.index = pd.DatetimeIndex(cap.index).astype("datetime64[ns]")
    aligned = cap.reindex(idx, method="ffill")
    return aligned.to_numpy(dtype=np.float64)


def _sqrt_cap_weights(caps: np.ndarray) -> np.ndarray:
    """sqrt(市值) 权重，缩尾后均值归一到 1。缺市值用中位数。"""
    raw = np.asarray(caps, dtype=np.float64)
    finite = raw[np.isfinite(raw) & (raw > 0)]
    fill = float(np.median(finite)) if len(finite) else 1.0
    mv = np.where(np.isfinite(raw) & (raw > 0), raw, fill)
    lo, hi = np.percentile(mv, [5.0, 95.0])
    mv = np.clip(mv, max(lo, 1.0), max(hi, 1.0))
    w = np.sqrt(mv)
    mean = float(w.mean())
    return w / mean if mean > 0 else np.ones_like(w)


def _weighted_pearson(x: np.ndarray, y: np.ndarray, w: np.ndarray) -> float:
    mask = np.isfinite(x) & np.isfinite(y) & np.isfinite(w) & (w > 0)
    if mask.sum() < 4:
        return float("nan")
    xx, yy, ww = x[mask], y[mask], w[mask]
    ww = ww / ww.sum()
    mx = float((ww * xx).sum())
    my = float((ww * yy).sum())
    cov = float((ww * (xx - mx) * (yy - my)).sum())
    vx = float((ww * (xx - mx) ** 2).sum())
    vy = float((ww * (yy - my) ** 2).sum())
    denom = float(np.sqrt(vx * vy))
    return cov / denom if denom > 0 else float("nan")


def _monthly_ic_report(
    pred: np.ndarray,
    actual: np.ndarray,
    dates: pd.DatetimeIndex,
    weights: np.ndarray | None = None,
) -> dict[str, float]:
    df = pd.DataFrame({"pred": pred, "actual": actual}, index=dates)
    if weights is not None:
        df["w"] = weights
    df = df.dropna(subset=["pred", "actual"])
    if len(df) < 30:
        return {"ic": 0.0, "icir": 0.0, "ic_vw": 0.0, "months": 0}
    df["month"] = df.index.to_period("M")
    ics = df.groupby("month").apply(
        lambda g: g["pred"].corr(g["actual"], method="spearman"), include_groups=False
    ).dropna()
    mean_ic = float(ics.mean()) if len(ics) else 0.0
    ic_vw = 0.0
    if weights is not None and "w" in df.columns:
        vw = df.groupby("month").apply(
            lambda g: _weighted_pearson(
                g["pred"].to_numpy(), g["actual"].to_numpy(), g["w"].to_numpy()
            ),
            include_groups=False,
        ).dropna()
        ic_vw = float(vw.mean()) if len(vw) else 0.0
    return {
        "ic": mean_ic,
        "icir": mean_ic / float(ics.std(ddof=1)) if len(ics) > 1 and ics.std() > 0 else 0.0,
        "ic_vw": ic_vw,
        "months": int(len(ics)),
    }


def _gbm_baseline(
    x: np.ndarray,
    y: np.ndarray,
    train_mask: np.ndarray,
    test_mask: np.ndarray,
    *,
    max_train: int = 80_000,
    sample_weight: np.ndarray | None = None,
) -> float:
    """同特征 GBM 基准（展平时序），返回测试段 Spearman IC。"""
    from sklearn.ensemble import HistGradientBoostingRegressor

    train_idx = np.flatnonzero(train_mask)
    if len(train_idx) > max_train:
        rng = np.random.default_rng(42)
        train_idx = rng.choice(train_idx, size=max_train, replace=False)
    test_idx = np.flatnonzero(test_mask)
    if len(test_idx) > max_train:
        rng = np.random.default_rng(43)
        test_idx = rng.choice(test_idx, size=max_train, replace=False)
    x_train = x[train_idx].reshape(len(train_idx), -1)
    y_train = y[train_idx]
    model = HistGradientBoostingRegressor(max_iter=150, learning_rate=0.08, random_state=42)
    if sample_weight is not None:
        model.fit(x_train, y_train, sample_weight=sample_weight[train_idx])
    else:
        model.fit(x_train, y_train)
    x_test = x[test_idx].reshape(len(test_idx), -1)
    pred = model.predict(x_test)
    actual = y[test_idx]
    valid = ~(np.isnan(pred) | np.isnan(actual))
    if valid.sum() < 30:
        return 0.0
    from scipy.stats import spearmanr

    return float(spearmanr(pred[valid], actual[valid]).statistic)


@dataclass
class DeepFactorReport:
    seq_len: int
    horizon: int
    n_stocks: int
    n_windows: int
    test_ic: float
    test_icir: float
    gbm_ic: float
    beats_gbm: bool
    train_months: int
    test_months: int
    device: str
    test_ic_vw: float | None = None
    cap_weight: bool = False
    predictions: list[dict[str, object]] | None = None
    model: object | None = None
    scores: list[dict[str, object]] | None = None


def train_deep_factor(
    per_stock_dfs: dict[str, pd.DataFrame],
    *,
    seq_len: int = 60,
    horizon: int = 20,
    train_frac: float = 0.6,
    epochs: int = 12,
    hidden: int = 64,
    batch: int = 512,
    sample_stocks: int | None = None,
    month_end: bool = False,
    cap_weight: bool = False,
) -> DeepFactorReport:
    """跨股票 pooled 训练 LSTM 深度因子。

    per_stock_dfs：{symbol: 日线 DataFrame(date/close/volume/...)}。
    返回报告：测试段 IC/ICIR、GBM 基准对照、按时间分段的预测。
    month_end：每月只取一个窗口，全市场训练时使用。
    cap_weight：sqrt(总市值) 加权 MSE，让大盘股主导梯度；同时报告市值加权 IC。
    """
    device_name = _device()
    device = torch.device(device_name)
    symbols = sorted(per_stock_dfs.keys())
    if sample_stocks is not None:
        symbols = symbols[:sample_stocks]
    logger.info(
        "深度因子：%d 只股票, device=%s, month_end=%s, cap_weight=%s",
        len(symbols), device_name, month_end, cap_weight,
    )

    x_all: list[np.ndarray] = []
    y_all: list[np.ndarray] = []
    date_all: list[pd.Timestamp] = []
    sym_all: list[str] = []
    cap_all: list[np.ndarray] = []
    for i, sym in enumerate(symbols):
        df = per_stock_dfs[sym].reset_index(drop=True)
        try:
            x, y, dates, _ = build_tensor_data(
                df, seq_len=seq_len, horizon=horizon, month_end=month_end
            )
        except ValueError:
            continue
        x_all.append(x)
        y_all.append(y)
        date_all.extend(dates)
        sym_all.extend([sym] * len(y))
        cap_all.append(_lookup_caps(df, dates))
        if (i + 1) % 500 == 0:
            logger.info("窗口构建 %d/%d", i + 1, len(symbols))
    if not x_all:
        raise ValueError("无可用股票样本")
    x = np.concatenate(x_all)
    y = np.concatenate(y_all)
    caps = np.concatenate(cap_all)
    # 缩尾防 NaN：fwd_ret 极端值（涨跌停/异常 bar）会让 MSE 爆炸 → 梯度 NaN。
    # 1%/99% 分位缩尾，保留截面排序信息但去掉尾部异常。
    lo, hi = np.percentile(y, [1.0, 99.0])
    y = np.clip(y, lo, hi)
    dates = pd.DatetimeIndex(date_all)
    weights = _sqrt_cap_weights(caps) if cap_weight else None

    # walk-forward 划分：按日期全局排序取前 train_frac 期为训练段
    all_dates = np.sort(dates.unique())
    n_train = int(len(all_dates) * train_frac)
    train_dates = set(all_dates[:n_train])
    train_mask = np.array([d in train_dates for d in dates])
    test_mask = ~train_mask
    if train_mask.sum() < 1000 or test_mask.sum() < 500:
        raise ValueError("训练/测试样本不足")

    x_train, y_train = x[train_mask], y[train_mask]
    w_train = weights[train_mask] if weights is not None else None
    x_test = x[test_mask]
    model = _DeepFactorNet(x.shape[-1], hidden=hidden).to(device)
    opt = torch.optim.Adam(model.parameters(), lr=1e-3, weight_decay=1e-5)
    for ep in range(epochs):
        loss = _train_epoch(
            model, x_train, y_train, opt, device, batch=batch, weights=w_train
        )
        if (ep + 1) % 4 == 0 or ep == 0:
            logger.info("epoch %d/%d loss=%.4f", ep + 1, epochs, loss)

    pred = _predict(model, x_test, device)
    actual = y[test_mask]
    test_dates = dates[test_mask]
    w_test = weights[test_mask] if weights is not None else None
    report = _monthly_ic_report(pred, actual, test_dates, weights=w_test)

    gbm_ic = _gbm_baseline(x, y, train_mask, test_mask, sample_weight=weights)
    train_months = len(np.unique(dates[train_mask].to_period("M")))
    n_test_months = len(np.unique(test_dates.to_period("M")))

    predictions = [
        {"time": ts.strftime("%Y-%m-%d"), "symbol": s, "pred": round(float(p), 5), "actual": round(float(a), 5)}
        for ts, s, p, a in zip(test_dates, np.array(sym_all)[test_mask], pred, actual, strict=False)
    ]
    scores = [
        {"symbol": str(s), "date": ts.strftime("%Y-%m-%d"), "value": float(p)}
        for ts, s, p in zip(test_dates, np.array(sym_all)[test_mask], pred, strict=False)
    ]

    return DeepFactorReport(
        seq_len=seq_len,
        horizon=horizon,
        n_stocks=len(symbols),
        n_windows=int(len(x)),
        test_ic=report["ic"],
        test_icir=report["icir"],
        gbm_ic=gbm_ic,
        beats_gbm=report["ic"] > gbm_ic,
        train_months=train_months,
        test_months=n_test_months,
        device=device_name,
        test_ic_vw=round(float(report.get("ic_vw") or 0.0), 4) if cap_weight else None,
        cap_weight=cap_weight,
        predictions=predictions[:: max(1, len(pred) // 500)],
        model=model.cpu(),
        scores=scores,
    )
