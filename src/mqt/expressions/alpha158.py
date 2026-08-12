"""Qlib Alpha158 因子集迁移：158 个公式化量价因子。

表达式定义移植自微软 Qlib（qlib/contrib/data/loader.py::Alpha158DL），
仅移植表达式字符串，不引入 Qlib 框架。算子均为 engine.py 中已实现的
向量化函数（ts_slope/ts_rsqr/ts_resi/ts_rank/…），全市场 5539 只可跑。

结构：
- kbar 9 个：K 线形态（KMID/KLEN/KMID2/KUP/KUP2/KLOW/KLOW2/KSFT/KSFT2）
- price 25 个：5 字段（open/high/low/close/vwap）× 窗口 [0,1,2,3,4] 相对收盘
- volume 5 个：VOLUME0-4
- rolling 119 个：28 个算子 × 窗口 [5,10,20,30,60]
合计 158 个。
"""

from __future__ import annotations

from mqt.expressions.factors_registry import FactorDef

_WINDOWS = (5, 10, 20, 30, 60)


def _kbar_factors() -> list[FactorDef]:
    return [
        FactorDef(
            "kmid", "K线形态-中心", "(close-open)/open", "Alpha158 KMID", group="a158", category="技术面"
        ),
        FactorDef(
            "klen", "K线形态-长度", "(high-low)/open", "Alpha158 KLEN", group="a158", category="技术面"
        ),
        FactorDef(
            "kmid2", "K线形态-中心2", "(close-open)/(high-low+1e-12)", "Alpha158 KMID2",
            group="a158", category="技术面",
        ),
        FactorDef(
            "kup", "K线形态-上影", "(high-greater(open,close))/open", "Alpha158 KUP",
            group="a158", category="技术面",
        ),
        FactorDef(
            "kup2", "K线形态-上影2", "(high-greater(open,close))/(high-low+1e-12)", "Alpha158 KUP2",
            group="a158", category="技术面",
        ),
        FactorDef(
            "klow", "K线形态-下影", "(less(open,close)-low)/open", "Alpha158 KLOW",
            group="a158", category="技术面",
        ),
        FactorDef(
            "klow2", "K线形态-下影2", "(less(open,close)-low)/(high-low+1e-12)", "Alpha158 KLOW2",
            group="a158", category="技术面",
        ),
        FactorDef(
            "ksft", "K线形态-偏移", "(2*close-high-low)/open", "Alpha158 KSFT",
            group="a158", category="技术面",
        ),
        FactorDef(
            "ksft2", "K线形态-偏移2", "(2*close-high-low)/(high-low+1e-12)", "Alpha158 KSFT2",
            group="a158", category="技术面",
        ),
    ]


def _price_factors() -> list[FactorDef]:
    out: list[FactorDef] = []
    for field in ("open", "high", "low", "close", "vwap"):
        for d in range(5):
            if d == 0:
                expr = f"{field}/close"
            else:
                expr = f"{field}.shift({d})/close"
            out.append(
                FactorDef(
                    f"a158_{field}{d}", f"相对收盘-{field}{d}", expr,
                    f"Alpha158 {field.upper()}{d}", group="a158", category="技术面",
                )
            )
    return out


def _volume_factors() -> list[FactorDef]:
    out: list[FactorDef] = []
    for d in range(5):
        if d == 0:
            expr = "volume/(volume+1e-12)"
        else:
            expr = f"volume.shift({d})/(volume+1e-12)"
        out.append(FactorDef(f"a158_vol{d}", f"相对量-vol{d}", expr, f"Alpha158 VOLUME{d}", group="a158", category="技术面"))
    return out


def _rolling_factors() -> list[FactorDef]:
    out: list[FactorDef] = []
    for d in _WINDOWS:
        out.append(FactorDef(f"a158_roc{d}", f"ROC{d}", f"close.shift({d})/close", f"Alpha158 ROC{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_ma{d}", f"MA{d}", f"close.rolling({d}).mean()/close", f"Alpha158 MA{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_std{d}", f"STD{d}", f"close.rolling({d}).std()/close", f"Alpha158 STD{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_beta{d}", f"BETA{d}", f"ts_slope(close,{d})/close", f"Alpha158 BETA{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_rsqr{d}", f"RSQR{d}", f"ts_rsqr(close,{d})", f"Alpha158 RSQR{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_resi{d}", f"RESI{d}", f"ts_resi(close,{d})/close", f"Alpha158 RESI{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_max{d}", f"MAX{d}", f"high.rolling({d}).max()/close", f"Alpha158 MAX{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_min{d}", f"MIN{d}", f"low.rolling({d}).min()/close", f"Alpha158 MIN{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_qtlu{d}", f"QTLU{d}", f"ts_quantile(close,{d},0.8)/close", f"Alpha158 QTLU{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_qtld{d}", f"QTLD{d}", f"ts_quantile(close,{d},0.2)/close", f"Alpha158 QTLD{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_rank{d}", f"RANK{d}", f"ts_rank(close,{d})", f"Alpha158 RANK{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_rsv{d}", f"RSV{d}", f"(close-low.rolling({d}).min())/(high.rolling({d}).max()-low.rolling({d}).min()+1e-12)", f"Alpha158 RSV{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_imax{d}", f"IMAX{d}", f"ts_idx_max(high,{d})/{d}", f"Alpha158 IMAX{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_imin{d}", f"IMIN{d}", f"ts_idx_min(low,{d})/{d}", f"Alpha158 IMIN{d}", group="a158", category="技术面"))
        ret = "close-close.shift(1)"
        out.append(FactorDef(f"a158_cntp{d}", f"CNTP{d}", f"cnt_pos({ret},{d})", f"Alpha158 CNTP{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_cntn{d}", f"CNTN{d}", f"cnt_neg({ret},{d})", f"Alpha158 CNTN{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_cntd{d}", f"CNTD{d}", f"cnt_diff({ret},{d})", f"Alpha158 CNTD{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_sump{d}", f"SUMP{d}", f"sum_pos({ret},{d})/close", f"Alpha158 SUMP{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_sumn{d}", f"SUMN{d}", f"sum_neg({ret},{d})/close", f"Alpha158 SUMN{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_sumd{d}", f"SUMD{d}", f"sum_diff({ret},{d})/close", f"Alpha158 SUMD{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_vma{d}", f"VMA{d}", f"vma(volume,{d})", f"Alpha158 VMA{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_vstd{d}", f"VSTD{d}", f"vstd(volume,{d})", f"Alpha158 VSTD{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_wvma{d}", f"WVMA{d}", f"wvma(close,volume,{d})/close", f"Alpha158 WVMA{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_vsump{d}", f"VSUMP{d}", f"vsum_p(close,volume,{d})", f"Alpha158 VSUMP{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_vsumn{d}", f"VSUMN{d}", f"vsum_n(close,volume,{d})", f"Alpha158 VSUMN{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_vsumd{d}", f"VSUMD{d}", f"vsum_d(close,volume,{d})", f"Alpha158 VSUMD{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_corr{d}", f"CORR{d}", f"close.rolling({d}).corr(volume)", f"Alpha158 CORR{d}", group="a158", category="技术面"))
        out.append(FactorDef(f"a158_cord{d}", f"CORD{d}", f"corr_ret(close,volume,{d})", f"Alpha158 CORD{d}", group="a158", category="技术面"))
    return out


def alpha158_factors() -> list[FactorDef]:
    """158 个 Alpha158 因子（kbar 9 + price 25 + volume 5 + rolling 119）。"""
    return [*_kbar_factors(), *_price_factors(), *_volume_factors(), *_rolling_factors()]


ALPHA158_FACTORS: list[FactorDef] = alpha158_factors()
