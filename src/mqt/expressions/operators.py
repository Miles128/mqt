"""因子表达式可用的向量化算子（INDICATOR_FUNCS 命名空间）。

全部以 pandas Series 为输入输出（numpy 标量辅助），
供 asteval 求值（evaluator.py）注入命名空间。
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd
import pandas_ta as ta


def _sma(s: pd.Series, length: int = 20) -> pd.Series:
    return ta.sma(s, length=length)


def _ema(s: pd.Series, length: int = 20) -> pd.Series:
    return ta.ema(s, length=length)


def _rsi(s: pd.Series, length: int = 14) -> pd.Series:
    return ta.rsi(s, length=length)


def _macd_line(s: pd.Series, fast: int = 12, slow: int = 26) -> pd.Series:
    return s.ewm(span=fast, adjust=False).mean() - s.ewm(span=slow, adjust=False).mean()


def _macd_signal(s: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.Series:
    macd = s.ewm(span=fast, adjust=False).mean() - s.ewm(span=slow, adjust=False).mean()
    return macd.ewm(span=signal, adjust=False).mean()


def _bb_upper(s: pd.Series, length: int = 20, std: float = 2.0) -> pd.Series:
    return _bb_mid(s, length, std) + std * s.rolling(length).std()


def _bb_mid(s: pd.Series, length: int = 20, std: float = 2.0) -> pd.Series:
    return s.rolling(length).mean()


def _bb_lower(s: pd.Series, length: int = 20, std: float = 2.0) -> pd.Series:
    return _bb_mid(s, length, std) - std * s.rolling(length).std()


def _boll_pos(s: pd.Series, length: int = 20, std: float = 2.0) -> pd.Series:
    """布林位置：(close−mid)/(upper−lower)，一次 rolling 完成（原式 3 次）。"""
    mid = s.rolling(length).mean()
    span = 2 * std * s.rolling(length).std()
    return (s - mid) / span.replace(0, np.nan)


def _atr(h: pd.Series, l: pd.Series, c: pd.Series, length: int = 14) -> pd.Series:  # noqa: E741
    return ta.atr(h, l, c, length=length)


def _cross_up(a: pd.Series, b: pd.Series) -> pd.Series:
    return (a > b) & (a.shift(1) <= b.shift(1))


def _cross_down(a: pd.Series, b: pd.Series) -> pd.Series:
    return (a < b) & (a.shift(1) >= b.shift(1))


def _shift(s: pd.Series, n: int = 1) -> pd.Series:
    return s.shift(n)


def _rolling_max(s: pd.Series, n: int = 20) -> pd.Series:
    return s.rolling(n).max()


def _rolling_min(s: pd.Series, n: int = 20) -> pd.Series:
    return s.rolling(n).min()


def _rolling_mean(s: pd.Series, n: int = 20) -> pd.Series:
    return s.rolling(n).mean()


def _rolling_std(s: pd.Series, n: int = 20) -> pd.Series:
    return s.rolling(n).std()


def _pct_change(s: pd.Series, n: int = 1) -> pd.Series:
    return s.pct_change(n)


def _log(s: pd.Series) -> pd.Series:
    return np.log(s.replace(0, np.nan))


def _abs(s: pd.Series) -> pd.Series:
    return s.abs()


def _clip(s: pd.Series, lo: float, hi: float) -> pd.Series:
    return s.clip(lo, hi)


# ── 进阶向量化函数（15+）：学术因子所需的统计/结构算子 ──


def _ewma(s: pd.Series, span: int = 20) -> pd.Series:
    return s.ewm(span=span, adjust=False).mean()


def _zscore(s: pd.Series, n: int = 20) -> pd.Series:
    mean = s.rolling(n).mean()
    std = s.rolling(n).std()
    return (s - mean) / std


def _winsorize(s: pd.Series, lo: float = 0.01, hi: float = 0.99) -> pd.Series:
    return s.clip(s.quantile(lo), s.quantile(hi))


def _rank_ts(s: pd.Series, n: int = 20) -> pd.Series:
    """时序分位排名（0~1）：当前值在过去 n 日的百分位。

    向量化：sliding_window_view 一次比较计数（原 rolling.apply 3.9ms → <1ms）。
    """
    from numpy.lib.stride_tricks import sliding_window_view

    x = s.to_numpy(dtype=float)
    if len(x) < n:
        return pd.Series(np.full(len(x), np.nan), index=s.index)
    windowed = sliding_window_view(x, n)
    last = windowed[:, -1:]
    count = (windowed <= last).sum(axis=1)
    out = np.full(len(x), np.nan)
    out[n - 1 :] = count / n
    return pd.Series(out, index=s.index)


def _rolling_corr(a: pd.Series, b: pd.Series, n: int = 20) -> pd.Series:
    return a.rolling(n).corr(b)


def _rolling_cov(a: pd.Series, b: pd.Series, n: int = 20) -> pd.Series:
    return a.rolling(n).cov(b)


def _ts_skew(s: pd.Series, n: int = 20) -> pd.Series:
    return s.rolling(n).skew()


def _ts_kurt(s: pd.Series, n: int = 20) -> pd.Series:
    return s.rolling(n).kurt()


def _autocorr(s: pd.Series, n: int = 20) -> pd.Series:
    """一阶自相关近似：s 与 s.shift(1) 的滚动相关。"""
    return s.rolling(n).corr(s.shift(1))


def _max_dd_n(s: pd.Series, n: int = 60) -> pd.Series:
    """滚动最大回撤（负值）。"""
    return (s / s.rolling(n).max() - 1).rolling(n).min()


def _high_pos(s: pd.Series, n: int = 252) -> pd.Series:
    """52 周高位接近度：close / 滚动 N 日最高。"""
    return s / s.rolling(n).max()


def _parkinson_vol(h: pd.Series, low: pd.Series, n: int = 20) -> pd.Series:
    """Parkinson 波动率：用最高最低价估计，比收盘收益波动更高效。"""
    log_hl = np.log(h / low)
    return np.sqrt(log_hl.pow(2).rolling(n).mean() / (4 * np.log(2)))


def _garman_klass_vol(
    o: pd.Series, h: pd.Series, low: pd.Series, c: pd.Series, n: int = 20
) -> pd.Series:
    """Garman-Klass 波动率：OHLC 四价格估计，精度高于 Parkinson。"""
    log_hl = np.log(h / low)
    log_co = np.log(c / o)
    var = 0.5 * log_hl.pow(2) - (2 * np.log(2) - 1) * log_co.pow(2)
    return np.sqrt(var.rolling(n).mean())


def _downside_vol(s: pd.Series, n: int = 20) -> pd.Series:
    """下行波动率：仅负收益的标准差。"""
    ret = s.pct_change()
    neg = ret.where(ret < 0, 0.0)
    return neg.rolling(n).std()


def _amihud(c: pd.Series, amount: pd.Series, n: int = 20) -> pd.Series:
    """Amihud 非流动性：|收益| / 成交额 的滚动均值（×1e8 量纲）。"""
    ret = c.pct_change().abs()
    return (ret / amount).rolling(n).mean() * 1e8


def _vol_ratio(volume: pd.Series, n: int = 20) -> pd.Series:
    """量比：当日量 / 滚动均值。"""
    return volume / volume.rolling(n).mean()


def _amount_zscore(amount: pd.Series, n: int = 20) -> pd.Series:
    mean = amount.rolling(n).mean()
    std = amount.rolling(n).std()
    return (amount - mean) / std


def _price_volume_corr(c: pd.Series, volume: pd.Series, n: int = 20) -> pd.Series:
    return c.pct_change().rolling(n).corr(volume.pct_change())


def _intraday_range(h: pd.Series, low: pd.Series, c: pd.Series, n: int = 20) -> pd.Series:
    """隔夜跳空占比：开盘相对前收波动在当日区间的占比。"""
    prev_close = c.shift(1)
    gap = (c - prev_close).abs()
    rng = (h - low).replace(0, np.nan)
    return (gap / rng).rolling(n).mean()


def _cci(h: pd.Series, l: pd.Series, c: pd.Series, n: int = 20) -> pd.Series:  # noqa: E741
    """CCI：(TP−SMA)/(0.015×MAD)，窗口 MAD 向量化（与 pandas_ta 口径一致）。"""
    from numpy.lib.stride_tricks import sliding_window_view

    tp = (h + l + c) / 3
    x = tp.to_numpy(dtype=float)
    if len(x) < n:
        return pd.Series(np.full(len(x), np.nan), index=tp.index)
    windowed = sliding_window_view(x, n)
    m = windowed.mean(axis=1, keepdims=True)
    mad = np.abs(windowed - m).mean(axis=1)
    out = np.full(len(x), np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        out[n - 1 :] = (x[n - 1 :] - m[:, 0]) / (0.015 * mad)
    return pd.Series(out, index=tp.index)


def _adx(h: pd.Series, l: pd.Series, c: pd.Series, n: int = 14) -> pd.Series:  # noqa: E741
    """ADX：Wilder 方向指标，全向量化（原 pandas_ta 1.9ms → ~0.3ms）。"""
    pc = c.shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    up = h.diff()
    dn = -l.diff()
    plus_dm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=h.index)
    minus_dm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=h.index)
    alpha = 1.0 / n
    atr = tr.ewm(alpha=alpha, adjust=False).mean()
    plus_di = 100 * plus_dm.ewm(alpha=alpha, adjust=False).mean() / atr.replace(0, np.nan)
    minus_di = 100 * minus_dm.ewm(alpha=alpha, adjust=False).mean() / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(alpha=alpha, adjust=False).mean()


def _stoch_k(h: pd.Series, l: pd.Series, c: pd.Series, n: int = 14) -> pd.Series:  # noqa: E741
    """随机指标 %K：100×(C−LL)/(HH−LL)，全向量化。"""
    ll = l.rolling(n).min()
    hh = h.rolling(n).max()
    return 100 * (c - ll) / (hh - ll).replace(0, np.nan)


def _mfi(h: pd.Series, l: pd.Series, c: pd.Series, volume: pd.Series, n: int = 14) -> pd.Series:  # noqa: E741
    return ta.mfi(h, l, c, volume, length=n)


def _obv_slope(c: pd.Series, volume: pd.Series, n: int = 20) -> pd.Series:
    """OBV 斜率：能量潮回归斜率（近 n 日）。

    向量化：sliding_window_view 滑动窗口一次矩阵乘（t 固定），
    无 Python 回调（原 rolling.apply 单只 80ms → <1ms）。
    """
    from numpy.lib.stride_tricks import sliding_window_view

    obv = (np.sign(c.diff()).fillna(0) * volume).cumsum().astype(float)
    x = obv.to_numpy()
    t = np.arange(n, dtype=float)
    t_centered = t - t.mean()
    denom = float((t_centered**2).sum())
    if denom == 0 or len(x) < n:
        return pd.Series(np.full(len(x), np.nan), index=obv.index)
    windowed = sliding_window_view(x, n)
    num = windowed @ t_centered
    slope = num / denom
    out = np.full(len(x), np.nan)
    out[n - 1 :] = slope
    return pd.Series(out, index=obv.index)


def _vwap_dev(c: pd.Series, amount: pd.Series, volume: pd.Series, n: int = 20) -> pd.Series:
    """VWAP 偏离：收盘价相对滚动 VWAP 的偏离度。"""
    vwap = (c * volume).rolling(n).sum() / volume.rolling(n).sum()
    return (c - vwap) / vwap


# ── Qlib Alpha158 算子（向量化实现，全市场 5539 只可跑） ──


def _greater(a: pd.Series, b: pd.Series) -> pd.Series:
    return pd.Series(np.maximum(a, b), index=a.index)


def _less(a: pd.Series, b: pd.Series) -> pd.Series:
    return pd.Series(np.minimum(a, b), index=a.index)


def _ts_slope(x: pd.Series, n: int = 20) -> pd.Series:
    """时间回归斜率（BETA）：x 对时间 t 的 OLS 斜率，窗口内全向量化。"""
    t = np.arange(len(x), dtype=float)
    ts = pd.Series(t, index=x.index)
    slope = x.rolling(n).cov(ts) / ts.rolling(n).var()
    return slope


def _ts_rsqr(x: pd.Series, n: int = 20) -> pd.Series:
    """时间回归 R²（RSQR）：x 对时间 t 回归的拟合优度。"""
    t = np.arange(len(x), dtype=float)
    ts = pd.Series(t, index=x.index)
    corr = x.rolling(n).corr(ts)
    return corr.pow(2)


def _ts_resi(x: pd.Series, n: int = 20) -> pd.Series:
    """时间回归残差（RESI）：x 剔除线性趋势后的残差。"""
    t = np.arange(len(x), dtype=float)
    ts = pd.Series(t, index=x.index)
    slope = x.rolling(n).cov(ts) / ts.rolling(n).var()
    intercept = x.rolling(n).mean() - slope * ts.rolling(n).mean()
    return x - (slope * ts + intercept)


def _ts_rank(x: pd.Series, n: int = 20) -> pd.Series:
    """时序分位（RANK）：当前值在窗口内的百分位（pandas C 实现，快）。"""
    return x.rolling(n).rank(pct=True)


def _ts_quantile(x: pd.Series, n: int = 20, q: float = 0.8) -> pd.Series:
    return x.rolling(n).quantile(q)


def _ts_idx_max(x: pd.Series, n: int = 20) -> pd.Series:
    """距窗口内最高值的天数（IMAX），0=当天创新高。sliding_window_view 向量化。"""
    arr = x.to_numpy(dtype=float)
    if len(arr) < n:
        return pd.Series(np.nan, index=x.index)
    from numpy.lib.stride_tricks import sliding_window_view

    windows = sliding_window_view(arr, n)  # (len-n+1, n)
    argmax = np.argmax(windows, axis=1)  # 窗口内高点位置（左→右）
    dist = (n - 1) - argmax  # 距高点天数
    out = np.full(len(arr), np.nan)
    out[n - 1 :] = dist
    return pd.Series(out, index=x.index)


def _ts_idx_min(x: pd.Series, n: int = 20) -> pd.Series:
    arr = x.to_numpy(dtype=float)
    if len(arr) < n:
        return pd.Series(np.nan, index=x.index)
    from numpy.lib.stride_tricks import sliding_window_view

    windows = sliding_window_view(arr, n)
    argmin = np.argmin(windows, axis=1)
    dist = (n - 1) - argmin
    out = np.full(len(arr), np.nan)
    out[n - 1 :] = dist
    return pd.Series(out, index=x.index)


def _cnt_pos(x: pd.Series, n: int = 20) -> pd.Series:
    """窗口内上涨天数占比（CNTP）。"""
    return (x > 0).rolling(n).sum() / n


def _cnt_neg(x: pd.Series, n: int = 20) -> pd.Series:
    return (x < 0).rolling(n).sum() / n


def _cnt_diff(x: pd.Series, n: int = 20) -> pd.Series:
    return (x != 0).rolling(n).sum() / n


def _sum_pos(x: pd.Series, n: int = 20) -> pd.Series:
    """窗口内正变动之和（SUMP）。"""
    return x.where(x > 0, 0.0).rolling(n).sum()


def _sum_neg(x: pd.Series, n: int = 20) -> pd.Series:
    return x.where(x < 0, 0.0).rolling(n).sum()


def _sum_diff(x: pd.Series, n: int = 20) -> pd.Series:
    return x.abs().rolling(n).sum()


def _corr_ret(a: pd.Series, b: pd.Series, n: int = 20) -> pd.Series:
    """对数收益相关（CORD）。"""
    la = np.log(a / a.shift(1))
    lb = np.log(b / b.shift(1))
    return la.rolling(n).corr(lb)


def _vma(v: pd.Series, n: int = 20) -> pd.Series:
    return v.rolling(n).mean()


def _vstd(v: pd.Series, n: int = 20) -> pd.Series:
    return v.rolling(n).std()


def _wvma(c: pd.Series, v: pd.Series, n: int = 20) -> pd.Series:
    """量加权均价（WVMA）。"""
    return (c * v).rolling(n).sum() / v.rolling(n).sum()


def _vsum_p(c: pd.Series, v: pd.Series, n: int = 20) -> pd.Series:
    """上涨日量占比（VSUMP）。"""
    return v.where(c > c.shift(1), 0.0).rolling(n).sum() / v.rolling(n).sum()


def _vsum_n(c: pd.Series, v: pd.Series, n: int = 20) -> pd.Series:
    return v.where(c < c.shift(1), 0.0).rolling(n).sum() / v.rolling(n).sum()


def _vsum_d(c: pd.Series, v: pd.Series, n: int = 20) -> pd.Series:
    return v.where(c != c.shift(1), 0.0).rolling(n).sum() / v.rolling(n).sum()


INDICATOR_FUNCS: dict[str, Any] = {
    "sma": _sma,
    "ema": _ema,
    "rsi": _rsi,
    "macd_line": _macd_line,
    "macd_signal": _macd_signal,
    "bb_upper": _bb_upper,
    "bb_mid": _bb_mid,
    "bb_lower": _bb_lower,
    "boll_pos": _boll_pos,
    "atr": _atr,
    "cross_up": _cross_up,
    "cross_down": _cross_down,
    "shift": _shift,
    "rolling_max": _rolling_max,
    "rolling_min": _rolling_min,
    "rolling_mean": _rolling_mean,
    "rolling_std": _rolling_std,
    "pct_change": _pct_change,
    "log": _log,
    "abs": _abs,
    "clip": _clip,
    "sqrt": np.sqrt,
    "sign": np.sign,
    "max": max,
    "min": min,
    "pow": math.pow,
    # 进阶
    "ewma": _ewma,
    "zscore": _zscore,
    "winsorize": _winsorize,
    "rank_ts": _rank_ts,
    "rolling_corr": _rolling_corr,
    "rolling_cov": _rolling_cov,
    "ts_skew": _ts_skew,
    "ts_kurt": _ts_kurt,
    "autocorr": _autocorr,
    "max_dd": _max_dd_n,
    "high_pos": _high_pos,
    "parkinson_vol": _parkinson_vol,
    "garman_klass_vol": _garman_klass_vol,
    "downside_vol": _downside_vol,
    "amihud": _amihud,
    "vol_ratio": _vol_ratio,
    "amount_zscore": _amount_zscore,
    "price_volume_corr": _price_volume_corr,
    "intraday_range": _intraday_range,
    "cci": _cci,
    "adx": _adx,
    "stoch_k": _stoch_k,
    "mfi": _mfi,
    "obv_slope": _obv_slope,
    "vwap_dev": _vwap_dev,
    # Qlib Alpha158 算子
    "greater": _greater,
    "less": _less,
    "ts_slope": _ts_slope,
    "ts_rsqr": _ts_rsqr,
    "ts_resi": _ts_resi,
    "ts_rank": _ts_rank,
    "ts_quantile": _ts_quantile,
    "ts_idx_max": _ts_idx_max,
    "ts_idx_min": _ts_idx_min,
    "cnt_pos": _cnt_pos,
    "cnt_neg": _cnt_neg,
    "cnt_diff": _cnt_diff,
    "sum_pos": _sum_pos,
    "sum_neg": _sum_neg,
    "sum_diff": _sum_diff,
    "corr_ret": _corr_ret,
    "vma": _vma,
    "vstd": _vstd,
    "wvma": _wvma,
    "vsum_p": _vsum_p,
    "vsum_n": _vsum_n,
    "vsum_d": _vsum_d,
}

# ── 内置因子库（6 类 30 个，全部参数化模板；因子名可直接用于策略/扫描器） ──
# (key, name, params, template, description, group)

