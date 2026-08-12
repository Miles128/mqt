"""因子定义与注册表：FactorDef/FactorParam + 内置因子模板与构建。

与求值解耦：本模块只描述"有哪些因子、参数如何声明、表达式模板长什么样"，
不执行任何表达式（见 evaluator.py 与 operators.py）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

FACTOR_NAME_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
PARAM_DECL_RE = re.compile(r"^([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*(.+)$")

@dataclass(frozen=True)
class FactorParam:
    """因子参数化模板参数：表达式内用 {key} 占位，实例化时替换。"""

    key: str
    label: str = ""
    default: int | float = 20
    min: int | float | None = None
    max: int | float | None = None
    step: int | float = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label or self.key,
            "default": self.default,
            "min": self.min,
            "max": self.max,
            "step": self.step,
        }


@dataclass(frozen=True)
class FactorDef:
    key: str  # 因子名（合法标识符）
    name: str
    expression: str
    description: str = ""
    builtin: bool = False
    group: str = ""  # 子类：动量/反转/波动/量价/形态/分布/估值/成长/质量/行业动量…
    category: str = "技术面"  # 大类别：技术面/基本面/行业板块/资金筹码
    params: tuple[FactorParam, ...] = ()
    example: str = ""  # 表达式示例（参数化模板展示用）

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "name": self.name,
            "expression": self.expression,
            "description": self.description,
            "builtin": self.builtin,
            "group": self.group,
            "category": self.category,
            "params": [p.to_dict() for p in self.params],
            "example": self.example,
        }

    def render(self, instance: dict[str, int | float] | None = None) -> str:
        """渲染参数化模板：{N} 等占位符 → 具体值。无占位则原样返回。"""
        if not self.params:
            return self.expression
        values = {p.key: p.default for p in self.params}
        if instance:
            values.update(instance)
        return self.expression.format(**{k: str(v) for k, v in values.items()})


def parse_param_decl(text: str) -> list[FactorParam]:
    """解析参数声明文本（如 "N=20, M=5, S=2.0"）→ FactorParam 列表。"""
    params: list[FactorParam] = []
    for part in (text or "").split(","):
        part = part.strip()
        if not part:
            continue
        match = PARAM_DECL_RE.match(part)
        if not match:
            raise ValueError(f"参数声明格式错误: {part!r}（应为 key=默认值）")
        key, raw = match.group(1), match.group(2)
        try:
            value = float(raw) if "." in raw else int(raw)
        except ValueError as exc:
            raise ValueError(f"参数默认值无效: {raw!r}") from exc
        params.append(FactorParam(key=key, default=value))
    return params


# ── pandas-ta 指标包装（供表达式调用） ──

_FACTOR_TEMPLATES: list[tuple[str, str, list[FactorParam], str, str, str, str]] = [
    # ── 动量 ──
    (
        "mom",
        "动量",
        [FactorParam("N", "回看期", 20, 2, 250)],
        "close / close.shift({N}) - 1",
        "N 日涨幅动量",
        "动量",
        "技术面",
    ),
    (
        "mom_12_1",
        "12-1 动量",
        [FactorParam("M", "持有起点", 12, 3, 36), FactorParam("K", "跳过近期", 1, 0, 6)],
        "close.shift({K} * 21) / close.shift({M} * 21) - 1",
        "经典 12-1 动量：跳过最近一月，捕捉中期趋势（Jegadeesh-Titman）",
        "动量",
        "技术面",
    ),
    (
        "mom_ewm",
        "指数加权动量",
        [FactorParam("span", "衰减跨度", 20, 5, 120)],
        "ewma(close.pct_change(), {span})",
        "指数加权收益动量，对近期更敏感",
        "动量",
        "技术面",
    ),
    (
        "mom_vol_adj",
        "波动调整动量",
        [FactorParam("N", "回看期", 20, 5, 120)],
        "(close / close.shift({N}) - 1) / (close.pct_change().rolling({N}).std() * sqrt({N}))",
        "动量/波动：风险调整后的动量强度",
        "动量",
        "技术面",
    ),
    (
        "high_pos",
        "52周高位接近度",
        [FactorParam("N", "回看期", 252, 60, 500)],
        "close / rolling_max(close, {N})",
        "当前价距 N 日高点距离，接近 1 表示创阶段新高（George-Hwang）",
        "动量",
        "技术面",
    ),
    # ── 反转 ──
    (
        "reversal",
        "反转",
        [FactorParam("N", "回看期", 20, 2, 120)],
        "close.shift({N}) / close - 1",
        "N 日逆向因子（短期反转）",
        "反转",
        "技术面",
    ),
    (
        "reversal_intraday",
        "日内反转",
        [FactorParam("N", "回看期", 5, 2, 60)],
        "(open - close).rolling({N}).mean() / close",
        "日内收益的反向：开盘弱势收盘走强更受青睐",
        "反转",
        "技术面",
    ),
    (
        "reversal_gap",
        "缺口反转",
        [FactorParam("N", "回看期", 5, 2, 60)],
        "-((open - close.shift(1)) / close.shift(1)).rolling({N}).mean()",
        "连续跳空后的均值回归预期（负缺口动量）",
        "反转",
        "技术面",
    ),
    # ── 波动 ──
    (
        "vol",
        "年化波动",
        [FactorParam("N", "回看期", 20, 5, 120)],
        "close.pct_change().rolling({N}).std() * sqrt(252)",
        "N 日收益年化波动率",
        "波动",
        "技术面",
    ),
    (
        "parkinson_vol",
        "Parkinson 波动",
        [FactorParam("N", "回看期", 20, 5, 120)],
        "parkinson_vol(high, low, {N}) * sqrt(252)",
        "高低价估计波动率，信息效率高于收盘波动",
        "波动",
        "技术面",
    ),
    (
        "gk_vol",
        "Garman-Klass 波动",
        [FactorParam("N", "回看期", 20, 5, 120)],
        "garman_klass_vol(open, high, low, close, {N}) * sqrt(252)",
        "OHLC 四价格波动率估计",
        "波动",
        "技术面",
    ),
    (
        "downside_vol",
        "下行波动",
        [FactorParam("N", "回看期", 20, 5, 120)],
        "downside_vol(close, {N}) * sqrt(252)",
        "仅负收益的波动率，衡量下行风险",
        "波动",
        "技术面",
    ),
    (
        "vol_zscore",
        "波动率异动",
        [FactorParam("N", "回看期", 20, 5, 120), FactorParam("M", "对比期", 60, 20, 250)],
        "zscore(close.pct_change().rolling({N}).std() * sqrt(252), {M})",
        "当前波动相对长期水平的偏离",
        "波动",
        "技术面",
    ),
    (
        "max_dd",
        "滚动最大回撤",
        [FactorParam("N", "回看期", 60, 20, 250)],
        "max_dd(close, {N})",
        "近 N 日最大回撤（负值），衡量近期受伤程度",
        "波动",
        "技术面",
    ),
    # ── 量价 ──
    (
        "amihud",
        "Amihud 非流动性",
        [FactorParam("N", "回看期", 20, 5, 120)],
        "amihud(close, amount, {N})",
        "|收益|/成交额 滚动均值，越大越不流动（Amihud 2002）",
        "量价",
        "技术面",
    ),
    (
        "vol_ratio",
        "量比",
        [FactorParam("N", "回看期", 20, 5, 120)],
        "vol_ratio(volume, {N})",
        "当日成交量相对 N 日均量的倍数",
        "量价",
        "技术面",
    ),
    (
        "amount_zscore",
        "成交额异动",
        [FactorParam("N", "回看期", 20, 5, 120)],
        "amount_zscore(amount, {N})",
        "成交额相对自身均值的标准化偏离",
        "量价",
        "技术面",
    ),
    (
        "price_volume_corr",
        "量价相关性",
        [FactorParam("N", "回看期", 20, 10, 120)],
        "price_volume_corr(close, volume, {N})",
        "收益与量变化的滚动相关，衡量量价配合度",
        "量价",
        "技术面",
    ),
    (
        "obv_slope",
        "OBV 斜率",
        [FactorParam("N", "回看期", 20, 10, 120)],
        "obv_slope(close, volume, {N})",
        "能量潮累积量的回归斜率，量能趋势方向",
        "量价",
        "技术面",
    ),
    (
        "vwap_dev",
        "VWAP 偏离",
        [FactorParam("N", "回看期", 20, 5, 120)],
        "vwap_dev(close, amount, volume, {N})",
        "收盘相对滚动 VWAP 的偏离度",
        "量价",
        "技术面",
    ),
    (
        "intraday_range",
        "隔夜跳空占比",
        [FactorParam("N", "回看期", 20, 5, 120)],
        "intraday_range(high, low, close, {N})",
        "跳空缺口占当日振幅比例，衡量信息冲击结构",
        "量价",
        "技术面",
    ),
    # ── 形态/技术 ──
    (
        "rsi",
        "RSI",
        [FactorParam("N", "周期", 14, 2, 60)],
        "rsi(close, {N})",
        "相对强弱指标",
        "形态",
        "技术面",
    ),
    (
        "macd_hist",
        "MACD 柱",
        [
            FactorParam("fast", "快线", 12, 3, 60),
            FactorParam("slow", "慢线", 26, 5, 120),
            FactorParam("signal", "信号", 9, 2, 60),
        ],
        "macd_line(close, {fast}, {slow}) - macd_signal(close, {fast}, {slow}, {signal})",
        "MACD 动能柱（DIF-DEA）",
        "形态",
        "技术面",
    ),
    (
        "boll_pos",
        "布林位置",
        [FactorParam("N", "周期", 20, 5, 120), FactorParam("S", "标准差", 2.0, 1.0, 4.0, 0.1)],
        "boll_pos(close, {N}, {S})",
        "收盘在布林带中的位置",
        "形态",
        "技术面",
    ),
    (
        "cci",
        "CCI",
        [FactorParam("N", "周期", 20, 5, 120)],
        "cci(high, low, close, {N})",
        "顺势指标，衡量价格偏离统计均值",
        "形态",
        "技术面",
    ),
    (
        "adx",
        "ADX",
        [FactorParam("N", "周期", 14, 5, 60)],
        "adx(high, low, close, {N})",
        "趋势强度（不区分方向）",
        "形态",
        "技术面",
    ),
    (
        "stoch_k",
        "随机指标 %K",
        [FactorParam("N", "周期", 14, 5, 60)],
        "stoch_k(high, low, close, {N})",
        "随机指标 %K 值",
        "形态",
        "技术面",
    ),
    (
        "mfi",
        "MFI",
        [FactorParam("N", "周期", 14, 5, 60)],
        "mfi(high, low, close, volume, {N})",
        "量能强弱指标（成交量加权 RSI）",
        "形态",
        "技术面",
    ),
    # ── 分布/微观结构 ──
    (
        "ts_skew",
        "收益偏度",
        [FactorParam("N", "回看期", 20, 10, 120)],
        "ts_skew(close.pct_change(), {N})",
        "滚动收益偏度：彩票偏好/崩盘风险代理",
        "分布",
        "技术面",
    ),
    (
        "ts_kurt",
        "收益峰度",
        [FactorParam("N", "回看期", 20, 10, 120)],
        "ts_kurt(close.pct_change(), {N})",
        "滚动收益峰度：尾部风险代理",
        "分布",
        "技术面",
    ),
    (
        "autocorr",
        "收益自相关",
        [FactorParam("N", "回看期", 20, 10, 120)],
        "autocorr(close.pct_change(), {N})",
        "收益一阶自相关：动量/反转微观证据",
        "分布",
        "技术面",
    ),
    (
        "rank_mom",
        "动量时序分位",
        [FactorParam("N", "回看期", 60, 20, 250)],
        "rank_ts(close / close.shift(20) - 1, {N})",
        "动量在自身历史中的分位排名（0~1）",
        "分布",
        "技术面",
    ),
    (
        "liquidity",
        "成交额均值",
        [FactorParam("N", "回看期", 20, 5, 120)],
        "amount.rolling({N}).mean() / 1e8",
        "流动性代理（亿元）",
        "量价",
        "技术面",
    ),
    (
        "amplitude",
        "振幅",
        [FactorParam("N", "回看期", 5, 2, 60)],
        "(high.rolling({N}).max() - low.rolling({N}).min()) / close",
        "近 N 日振幅",
        "形态",
        "技术面",
    ),
    # ── 基本面：估值（列来自估值管道，需先刷新估值数据） ──
    (
        "ep",
        "盈利收益率 E/P",
        [],
        "1 / pe_ttm",
        "盈利收益率（Fama-French 价值因子标准形式，PE 倒数）",
        "估值",
        "基本面",
    ),
    ("pe_ttm", "市盈率 TTM", [], "pe_ttm", "滚动市盈率", "估值", "基本面"),
    ("pb", "市净率", [], "pb", "市净率", "估值", "基本面"),
    (
        "valuation_percentile",
        "估值分位",
        [FactorParam("N", "回看期", 250, 60, 1000)],
        "rank_ts(pe_ttm, {N})",
        "当前 PE 在自身历史的时序分位（0~1），估值高低判断",
        "估值",
        "基本面",
    ),
    (
        "pb_percentile",
        "PB 分位",
        [FactorParam("N", "回看期", 250, 60, 1000)],
        "rank_ts(pb, {N})",
        "当前 PB 的时序分位",
        "估值",
        "基本面",
    ),
    (
        "market_cap",
        "总市值",
        [],
        "log(total_mv)",
        "总市值对数（规模因子）",
        "估值",
        "基本面",
    ),
    (
        "ep_spread",
        "E/P 相对债券吸引力",
        [],
        "1 / pe_ttm",
        "E/P（债券收益率对比需宏观数据，先以 E/P 本身为值）",
        "估值",
        "基本面",
    ),
    # ── 基本面：质量/成长（季频，公告日对齐后 forward-fill；需刷新财务数据） ──
    ("roe", "净资产收益率", [], "roe", "ROE（季报，公告后生效）", "质量", "基本面"),
    ("gross_margin", "毛利率", [], "gross_margin", "销售毛利率", "质量", "基本面"),
    ("net_margin", "净利率", [], "net_margin", "销售净利率", "质量", "基本面"),
    ("debt_ratio", "资产负债率", [], "debt_ratio", "资产负债率（低杠杆质量）", "质量", "基本面"),
    ("revenue_yoy", "营收增速", [], "revenue_yoy", "主营业务收入同比增速", "成长", "基本面"),
    ("profit_yoy", "净利增速", [], "profit_yoy", "净利润同比增速", "成长", "基本面"),
    (
        "roe_trend",
        "ROE 改善",
        [],
        "roe - roe.shift(1)",
        "ROE 环比变化（质量改善）",
        "质量",
        "基本面",
    ),
    (
        "profit_accel",
        "净利增速加速度",
        [],
        "profit_yoy - profit_yoy.shift(1)",
        "净利增速的变化（加速成长）",
        "成长",
        "基本面",
    ),
    # ── 基本面：Barra 价值/质量/成长补齐 ──
    (
        "bp",
        "账面市值比 BP",
        [],
        "1 / pb",
        "账面市值比（Barra Book-to-Price，PB 倒数）",
        "估值",
        "基本面",
    ),
    (
        "cf_to_price",
        "现金流价格比 CF/P",
        [],
        "ocf_per_share / close",
        "每股经营现金流 / 股价（现金流价值视角，需财务数据）",
        "估值",
        "基本面",
    ),
    (
        "roa",
        "总资产收益率 ROA",
        [],
        "roa",
        "净利润/总资产（资产效率，需财务数据）",
        "质量",
        "基本面",
    ),
    (
        "roe_stability",
        "盈利稳定性",
        [FactorParam("N", "回看期", 120, 60, 500)],
        "-rolling_std(roe, {N})",
        "ROE 波动率取负（越稳定越好，需财务数据）",
        "质量",
        "基本面",
    ),
    (
        "accrual",
        "应计利润",
        [],
        "eps - ocf_per_share",
        "每股应计（净利-经营现金流，越低财务质量越好，需财务数据）",
        "质量",
        "基本面",
    ),
    (
        "eps_yoy",
        "EPS 同比增速",
        [],
        "eps_yoy",
        "每股收益同比（预计算，需财务数据）",
        "成长",
        "基本面",
    ),
    (
        "assets_yoy",
        "总资产增速",
        [],
        "assets_yoy",
        "总资产同比增速（银行/地产扩张，需财务数据）",
        "成长",
        "基本面",
    ),
    (
        "non_linear_size",
        "非线性市值",
        [FactorParam("N", "回看期", 120, 60, 500)],
        "zscore(log(total_mv), {N}) ** 2",
        "市值相对自身均值的平方偏离（Barra Non-linear Size，中市值效应）",
        "估值",
        "基本面",
    ),
    # ── 技术面：Barra 动量/波动补齐 ──
    (
        "mom_accel",
        "动量加速度",
        [FactorParam("N", "近期", 20, 5, 60), FactorParam("M", "远期", 60, 20, 250)],
        "(close / close.shift({N}) - 1) - (close / close.shift({M}) - 1)",
        "近期动量 - 远期动量（动量增强/衰竭信号）",
        "动量",
        "技术面",
    ),
    (
        "beta",
        "Beta 系数",
        [FactorParam("N", "回看期", 60, 30, 250)],
        "rolling_cov(pct_change(close), hs300_ret, {N}) / rolling_std(hs300_ret, {N}).pow(2)",
        "个股对沪深300 的滚动 Beta（需基准数据）",
        "波动",
        "技术面",
    ),
    (
        "idio_vol",
        "特质波动率",
        [FactorParam("N", "回看期", 60, 30, 250)],
        "rolling_std(pct_change(close), {N}) * sqrt(1 - rolling_corr(pct_change(close), hs300_ret, {N}).pow(2))",
        "剔除市场后的残差波动（低异象：特质波动与收益负相关）",
        "波动",
        "技术面",
    ),
    (
        "boll_width",
        "布林带宽度",
        [FactorParam("N", "周期", 20, 5, 120), FactorParam("S", "标准差", 2.0, 1.0, 4.0, 0.1)],
        "(bb_upper(close, {N}, {S}) - bb_lower(close, {N}, {S})) / bb_mid(close, {N}, {S})",
        "布林带宽相对中轨比例（波动压缩/扩张）",
        "波动",
        "技术面",
    ),
    (
        "ma_dev",
        "均线偏离度",
        [FactorParam("N", "周期", 20, 5, 250)],
        "close / sma(close, {N}) - 1",
        "收盘价相对均线偏离（均值回归信号）",
        "形态",
        "技术面",
    ),
    # ── 行业板块（作用于板块指数标的，需刷新行业板块数据） ──
    (
        "board_mom",
        "行业动量",
        [FactorParam("N", "回看期", 20, 5, 120)],
        "close / close.shift({N}) - 1",
        "行业指数 N 日动量（板块轮动核心）",
        "行业动量",
        "行业板块",
    ),
    (
        "board_reversal",
        "行业反转",
        [FactorParam("N", "回看期", 20, 5, 120)],
        "close.shift({N}) / close - 1",
        "行业指数 N 日反转（月度行业轮动）",
        "行业动量",
        "行业板块",
    ),
    (
        "board_high_pos",
        "行业相对高位",
        [FactorParam("N", "回看期", 120, 60, 500)],
        "close / rolling_max(close, {N})",
        "行业指数距 N 日高点距离（趋势确认）",
        "行业动量",
        "行业板块",
    ),
]


def _instance_key(tkey: str, defaults: dict[str, int | float]) -> str:
    if not defaults:
        return tkey
    parts = [str(defaults[k]).replace(".", "p") for k in defaults]
    return f"{tkey}_{'_'.join(parts)}"


_BUILTIN_FACTOR_CACHE: list[FactorDef] | None = None

# 旧版固定参数名的兼容别名（mom20/vol20/… 继续可用）→ (模板名, 参数)
_LEGACY_ALIASES: dict[str, tuple[str, dict[str, int | float]]] = {
    "mom20": ("mom", {"N": 20}),
    "mom60": ("mom", {"N": 60}),
    "reversal20": ("reversal", {"N": 20}),
    "vol20": ("vol", {"N": 20}),
    "rsi14": ("rsi", {"N": 14}),
    "liquidity20": ("liquidity", {"N": 20}),
    "amplitude5": ("amplitude", {"N": 5}),
}


def _build_builtin_factors() -> list[FactorDef]:
    """模板 → 模板名别名（默认参数，如 mom）+ 旧名兼容别名（mom20）。

    不生成参数实例（mom_20）：与模板别名表达式完全相同，避免因子库重复显示。
    """
    by_key: dict[str, FactorDef] = {}
    for tkey, name, params, template, description, group, category in _FACTOR_TEMPLATES:
        defaults = {p.key: p.default for p in params}
        expr = template.format(**{k: str(v) for k, v in defaults.items()})
        by_key[tkey] = FactorDef(
            key=tkey,
            name=name,
            expression=expr,
            description=description,
            builtin=True,
            group=group,
            category=category,
            params=tuple(params),
            example=template,
        )
    for legacy, (tkey, instance_params) in _LEGACY_ALIASES.items():
        template = next((t for t in _FACTOR_TEMPLATES if t[0] == tkey), None)
        if template is None:
            continue
        _, name, params, template_expr, description, group, category = template
        merged = {p.key: p.default for p in params}
        merged.update(instance_params)
        expr = template_expr.format(**{k: str(v) for k, v in merged.items()})
        by_key[legacy] = FactorDef(
            key=legacy,
            name=f"{name}({','.join(str(v) for v in merged.values())})（兼容别名）",
            expression=expr,
            description=description,
            builtin=True,
            group=group,
            category=category,
            params=tuple(params),
            example=template_expr,
        )
    from mqt.expressions.alpha158 import ALPHA158_FACTORS

    for factor in ALPHA158_FACTORS:
        by_key[factor.key] = factor
    return list(by_key.values())


def builtin_factors() -> list[FactorDef]:
    global _BUILTIN_FACTOR_CACHE
    if _BUILTIN_FACTOR_CACHE is None:
        _BUILTIN_FACTOR_CACHE = _build_builtin_factors()
    return _BUILTIN_FACTOR_CACHE


BUILTIN_FACTORS: list[FactorDef] = builtin_factors()
