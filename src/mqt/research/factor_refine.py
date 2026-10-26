"""因子精炼：相关性聚类去重 + 假因子噪声校准。

对抗过拟合的三道防线：
1. 相关性去重：因子间截面 IC 序列相关 > 0.7 聚为一簇，每簇只保留 |ICIR|
   最高的代表，控制独立信息源数量（10-20 个）；
2. 假因子校准：生成与真因子同数量的随机因子跑同一 IC 流程，用噪声 IC
   分布的 95 分位作动态筛选阈值，替代拍脑袋的 |IC|≥0.02；
3. 近期窗口门禁：全样本 |IC| 过线不够，近端（默认 12 期）仍须高于同一噪声
   阈值，拒绝「风格切换后已失效、全样本均值还好看」的陈旧因子。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from mqt.expressions.engine import FactorDef
from mqt.research.cross_section import cross_sectional_ic_report
from mqt.research.kernels import MIN_STOCKS_PER_CROSS as _MIN_STOCKS_PER_CROSS  # noqa: E402


def factor_ic_series(
    panel: pd.DataFrame, factor_keys: list[str]
) -> dict[str, np.ndarray]:
    """每因子的截面 IC 序列（口径由 kernels 统一）。"""
    from mqt.research.kernels import cross_sectional_ic

    keys = [k for k in factor_keys if k in panel.columns]
    if not keys:
        return {}
    ic = cross_sectional_ic(panel, keys)
    out: dict[str, np.ndarray] = {}
    for key in ic.columns:
        arr = ic[key].dropna().to_numpy(dtype=float)
        if len(arr) >= 2:
            out[str(key)] = arr
    return out


def cluster_factors(
    panel: pd.DataFrame,
    factor_keys: list[str],
    *,
    corr_threshold: float = 0.7,
) -> list[dict[str, object]]:
    """IC 序列相关性聚类去重：每簇保留 |ICIR| 最高代表。

    贪心：按 |ICIR| 降序，与已选代表相关 > corr_threshold 的因子并入该簇；
    否则开新簇。返回代表因子列表（附带簇成员与簇内相关均值）。
    """
    series = factor_ic_series(panel, factor_keys)
    keys = [k for k in factor_keys if k in series]
    if not keys:
        return []

    icir = {k: float(series[k].mean() / series[k].std(ddof=1)) if series[k].std(ddof=1) > 0 else 0.0 for k in keys}
    order = sorted(keys, key=lambda k: abs(icir[k]), reverse=True)

    clusters: list[dict[str, object]] = []
    rep_series: dict[str, np.ndarray] = {}
    for key in order:
        corr_max = 0.0
        rep = None
        for rkey, rseries in rep_series.items():
            if len(series[key]) == len(rseries):
                c = float(np.corrcoef(series[key], rseries)[0, 1])
                if c == c and abs(c) > corr_max:
                    corr_max, rep = abs(c), rkey
        if rep is not None and corr_max > corr_threshold:
            cluster = next(c for c in clusters if c["factor"] == rep)
            members = list(cluster["members"])
            members.append(key)
            cluster["members"] = members
        else:
            clusters.append({"factor": key, "members": [key], "icir": round(icir[key], 4)})
            rep_series[key] = series[key]

    clusters.sort(key=lambda c: abs(c["icir"]), reverse=True)
    return clusters


def noise_ic_distribution(
    panel: pd.DataFrame,
    *,
    n_factors: int = 60,
    seed: int = 42,
) -> np.ndarray:
    """假因子校准：n 个随机因子（均匀分布，与真因子同口径）的**全样本平均 IC**。

    返回长度 = 假因子数（每个因子一个时间均值），不是逐期 IC 拼接。

    口径说明（2026-10-26 修正）：原实现返回「每期 × 每因子」的单期 IC，
    其 95 分位衡量的是**单期噪声**（周频 ≈0.057、日频 ≈0.082）；而筛选比较的
    是**平均 IC**。单期噪声会随期数增加而平均掉，用 0.057/0.082 去卡平均值，
    等于把阈值放大 √T 倍——日频 600 只 × 两年直接筛出 0 个因子。
    现在把同一假因子的逐期 IC 先取时间均值再求分位（周频 95 分位 ≈0.0028），
    与 `ic_mean` 同一尺度。
    """
    rng = np.random.default_rng(seed)
    wide = panel.copy()
    if "fwd_ret" not in wide.columns:
        raise ValueError("面板缺少 fwd_ret 列")
    per_factor: list[list[float]] = [[] for _ in range(n_factors)]
    for day, group in wide.groupby("date", sort=True):
        if len(group) < _MIN_STOCKS_PER_CROSS:
            continue
        fwd_rank = group["fwd_ret"].rank()
        n = len(group)
        for idx in range(n_factors):
            noise = pd.Series(rng.random(n), index=group.index)
            x = noise.rank()
            mask = fwd_rank.notna()
            xv = x[mask].to_numpy(dtype=float)
            yv = fwd_rank[mask].to_numpy(dtype=float)
            value = _spearman_from_arrays(xv, yv)
            if value == value:  # 非 NaN（方差为 0 的退化期剔除）
                per_factor[idx].append(value)
    means = np.array([np.mean(v) if v else np.nan for v in per_factor])
    return means[~np.isnan(means)]


def calibrated_threshold(noise_ics: np.ndarray, quantile: float = 0.95) -> float:
    """噪声 IC 分布的 quantile 分位 → 动态筛选阈值（|IC| 需超过该值才有效）。"""
    if len(noise_ics) == 0:
        return 0.02
    return float(np.quantile(np.abs(noise_ics), quantile))


def split_panel(panel: pd.DataFrame, train_frac: float = 0.6) -> tuple[pd.DataFrame, pd.DataFrame]:
    """按时间分割面板：前 train_frac 期候选训练，剔除测试首日前未到期标签，其余验证。"""
    from mqt.research.label_timing import mature_labels

    if not 0 < train_frac < 1:
        raise ValueError("train_frac 必须在 (0, 1) 内")
    dates = sorted(panel["date"].unique())
    split_idx = int(len(dates) * train_frac)
    if split_idx < 3 or split_idx >= len(dates):
        raise ValueError(f"面板期数不足以分割（共 {len(dates)} 期）")
    split_date = dates[split_idx]
    candidate = panel[panel["date"] < split_date]
    train = mature_labels(candidate, split_date)
    test = panel[panel["date"] >= split_date].copy()
    if train["date"].nunique() < 3:
        raise ValueError("标签到期隔离后训练期不足 3 期")
    train.attrs["label_timing"] = {
        "policy": "label_end < decision_date",
        "train_rows": len(train),
        "purged_rows": len(candidate) - len(train),
        "train_last_label_end": pd.to_datetime(train["label_end"]).max().strftime("%Y-%m-%d"),
        "test_start": pd.Timestamp(split_date).strftime("%Y-%m-%d"),
    }
    return train, test


def orthogonalize_ic_report(
    panel: pd.DataFrame,
    factor_keys: list[str],
    risk_keys: list[str],
    *,
    min_abs_ic: float = 0.0,
) -> list[dict[str, object]]:
    """因子对风险因子（市值/波动等）截面回归取残差 → 正交前后 IC 对照。

    每期截面：因子 ~ 风险因子 OLS（rank 标准化），残差为正交后因子；
    比较正交前后该因子的截面 IC/ICIR，看扣除风险暴露后 alpha 是否留存。
    """
    wide = panel.copy()
    missing_risks = [k for k in risk_keys if k not in wide.columns]
    risk_keys = [k for k in risk_keys if k in wide.columns]

    raw_ics: dict[str, list[float]] = {k: [] for k in factor_keys if k in wide.columns}
    ortho_ics: dict[str, list[float]] = {k: [] for k in factor_keys if k in wide.columns}
    dates: list[object] = []
    for day, group in wide.groupby("date", sort=True):
        if len(group) < _MIN_STOCKS_PER_CROSS:
            continue
        dates.append(day)
        fwd_rank = group["fwd_ret"].rank()
        risk_matrix = None
        if risk_keys:
            risk_df = group[risk_keys].rank(pct=True).fillna(0.5)
            risk_matrix = risk_df.to_numpy(dtype=float)
        for key in raw_ics:
            x = group[key].rank()
            mask = x.notna() & fwd_rank.notna()
            if mask.sum() < _MIN_STOCKS_PER_CROSS:
                continue
            xv = x[mask].to_numpy(dtype=float)
            yv = fwd_rank[mask].to_numpy(dtype=float)
            raw_ics[key].append(_spearman_from_arrays(xv, yv))
            if risk_matrix is not None:
                rv = risk_matrix[mask.to_numpy()]
                resid = _orthogonalize_residual(xv, rv)
                if resid is not None:
                    ortho_ics[key].append(_spearman_from_arrays(resid, yv))

    report: list[dict[str, object]] = []
    for key in raw_ics:
        raw = np.array(raw_ics[key])
        ortho = np.array(ortho_ics.get(key, []))
        if len(raw) < 4:
            continue
        raw_mean = float(raw.mean())
        raw_ir = float(raw_mean / raw.std(ddof=1)) if raw.std(ddof=1) > 0 else 0.0
        entry: dict[str, object] = {
            "factor": key,
            "ic_mean": round(raw_mean, 4),
            "ic_ir": round(raw_ir, 4),
        }
        if len(ortho) >= 4:
            ortho_mean = float(ortho.mean())
            ortho_ir = (
                float(ortho_mean / ortho.std(ddof=1)) if ortho.std(ddof=1) > 0 else 0.0
            )
            entry["ortho_ic_mean"] = round(ortho_mean, 4)
            entry["ortho_ic_ir"] = round(ortho_ir, 4)
            entry["ic_delta"] = round(ortho_mean - raw_mean, 4)
        report.append(entry)
    report.sort(key=lambda r: abs(r["ic_mean"]), reverse=True)
    if min_abs_ic > 0:
        report = [r for r in report if abs(r["ic_mean"]) >= min_abs_ic]
    return {
        "risk_keys": risk_keys,
        "missing_risk_keys": missing_risks,
        "report": report,
    }


def _spearman_from_arrays(xv: np.ndarray, yv: np.ndarray) -> float:
    """（薄封装）已 rank 数组的 Spearman——唯一实现见 kernels。"""
    from mqt.research.kernels import spearman_from_arrays

    return spearman_from_arrays(xv, yv)


DEFAULT_RISK_KEYS = ("market_cap", "vol20", "vol")


def neutralize_cross_section(
    panel: pd.DataFrame,
    factor_keys: list[str],
    risk_keys: list[str] | None = None,
) -> pd.DataFrame:
    """每期截面：因子对风险列（默认市值/波动）OLS 残差，写回因子列。"""
    risks = [k for k in (risk_keys or list(DEFAULT_RISK_KEYS)) if k in panel.columns]
    keys = [k for k in factor_keys if k in panel.columns]
    if not keys or not risks:
        return panel
    out = panel.copy()
    for _day, idx in panel.groupby("date", sort=False).groups.items():
        loc = list(idx)
        group = out.loc[loc]
        risk_df = group[risks].rank(pct=True)
        if risk_df.isna().all().all():
            continue
        risk_df = risk_df.fillna(0.5)
        risk_matrix = risk_df.to_numpy(dtype=float)
        for key in keys:
            xv = group[key].to_numpy(dtype=float)
            mask = np.isfinite(xv)
            if mask.sum() < 8:
                continue
            resid = _orthogonalize_residual(xv[mask], risk_matrix[mask])
            if resid is None:
                continue
            values = np.full(len(xv), np.nan)
            values[mask] = resid
            out.loc[loc, key] = values
    return out


def _orthogonalize_residual(xv: np.ndarray, risk_matrix: np.ndarray) -> np.ndarray | None:
    """xv 对风险矩阵 OLS 回归取残差（常数项 + 全风险列）。"""
    design = np.column_stack([np.ones(len(xv)), risk_matrix])
    try:
        beta, *_ = np.linalg.lstsq(design, xv, rcond=None)
    except np.linalg.LinAlgError:
        return None
    fitted = design @ beta
    resid = xv - fitted
    if resid.std() < 1e-12:
        return None
    return resid


def recency_gate(
    panel: pd.DataFrame,
    factor_keys: list[str],
    *,
    threshold: float,
    recent_periods: int = 12,
) -> dict[str, dict[str, object]]:
    """对照全样本 IC 与近端窗口 IC，标出「过去有效、近期回到噪声」的陈旧因子。

    不能保证未来继续有效，只拒绝把已失效的全样本均值当成现货信号。
    截面期数不足 recent_periods 时无法判定：recent_pass=True，不误杀。
    """
    from mqt.research.factor_timing import ic_matrix

    present = [k for k in factor_keys if k in panel.columns]
    if not present:
        return {}
    ic = ic_matrix(panel, present)
    out: dict[str, dict[str, object]] = {}
    for key in present:
        series = ic[key].dropna() if key in ic.columns else pd.Series(dtype=float)
        if len(series) < 4:
            continue
        full_mean = float(series.mean())
        full_std = float(series.std(ddof=1))
        insufficient = len(series) < recent_periods
        recent = series if insufficient else series.iloc[-recent_periods:]
        recent_mean = float(recent.mean())
        recent_std = float(recent.std(ddof=1)) if len(recent) > 1 else 0.0
        recent_ir = recent_mean / recent_std if recent_std > 0 else 0.0
        full_pass = abs(full_mean) >= threshold
        recent_pass = True if insufficient else abs(recent_mean) >= threshold
        sign_flip = (
            not insufficient
            and full_mean * recent_mean < 0
            and abs(full_mean) >= threshold
            and abs(recent_mean) >= threshold
        )
        out[key] = {
            "ic_mean": round(full_mean, 4),
            "ic_ir": round(full_mean / full_std, 4) if full_std > 0 else 0.0,
            "recent_ic": round(recent_mean, 4),
            "recent_icir": round(recent_ir, 4),
            "recent_n": int(len(recent)),
            "insufficient": insufficient,
            "full_pass": full_pass,
            "recent_pass": recent_pass,
            "stale": bool(full_pass and not recent_pass),
            "sign_flip": bool(sign_flip),
        }
    return out


def annotate_recency(
    report: list[dict[str, object]],
    gate: dict[str, dict[str, object]],
) -> list[dict[str, object]]:
    """把 recency_gate 字段写回 IC 报告行（就地修改并返回同一列表）。"""
    for row in report:
        info = gate.get(str(row["factor"]))
        if not info:
            continue
        row["recent_ic"] = info["recent_ic"]
        row["recent_icir"] = info["recent_icir"]
        row["recent_n"] = info["recent_n"]
        row["stale"] = info["stale"]
        row["sign_flip"] = info["sign_flip"]
        row["recent_pass"] = info["recent_pass"]
    return report


def refine_factors(
    panel: pd.DataFrame,
    factors: list[FactorDef],
    *,
    min_abs_ic: float = 0.02,
    corr_threshold: float = 0.7,
    noise_n: int = 60,
    noise_seed: int = 42,
    recent_periods: int = 12,
    require_recent: bool = True,
) -> dict[str, object]:
    """完整精炼流程：IC 报告 → 噪声校准 → 近期窗口门禁 → 相关性去重。

    返回：
    - calibrated_threshold：假因子校准后的动态阈值
    - passed：通过噪声阈值的因子（report 行，含近期 IC）
    - stale：全样本过线但近端回到噪声的因子
    - clusters：去重后的代表因子（默认不含陈旧因子）
    - noise_ic_quantiles：噪声 IC 分布分位数（参考）
    """
    report = cross_sectional_ic_report(panel, factors, min_abs_ic=0.0)
    noise = noise_ic_distribution(panel, n_factors=noise_n, seed=noise_seed)
    threshold = calibrated_threshold(noise)
    effective = max(threshold, min_abs_ic)

    passed = [r for r in report if abs(r["ic_mean"]) >= effective]
    gate = recency_gate(
        panel,
        [str(r["factor"]) for r in passed],
        threshold=effective,
        recent_periods=recent_periods,
    )
    annotate_recency(passed, gate)
    stale = [r for r in passed if r.get("stale")]
    live = [r for r in passed if not r.get("stale")] if require_recent else passed
    clusters = cluster_factors(panel, [str(r["factor"]) for r in live], corr_threshold=corr_threshold)

    return {
        "calibrated_threshold": round(effective, 4),
        "raw_noise_threshold": round(threshold, 4),
        "noise_ic_quantiles": {
            "50%": round(float(np.quantile(np.abs(noise), 0.5)), 4),
            "90%": round(float(np.quantile(np.abs(noise), 0.9)), 4),
            "95%": round(float(np.quantile(np.abs(noise), 0.95)), 4),
            "99%": round(float(np.quantile(np.abs(noise), 0.99)), 4),
        },
        "passed_count": len(passed),
        "live_count": len(live),
        "stale_count": len(stale),
        "independent_count": len(clusters),
        "recent_periods": recent_periods,
        "require_recent": require_recent,
        "passed": passed,
        "stale": stale,
        "clusters": clusters,
    }
