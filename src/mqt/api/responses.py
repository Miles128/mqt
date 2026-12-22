"""API 业务响应契约；前端类型由 OpenAPI 生成。

显式声明稳定字段；保留研究诊断扩展字段，以兼容已保存的历史结果。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator


class ResponseModel(BaseModel):
    model_config = ConfigDict(extra="allow")
    __pydantic_extra__: dict[str, JsonValue] = Field(init=False)


class StrategyParam(ResponseModel):
    key: str
    label: str
    type: Literal["number", "bool", "choice", "text"]
    default: float | bool | str
    min: float | None
    max: float | None
    step: float
    choices: list[str]
    hint: str


class StrategyInfo(ResponseModel):
    kind: str
    name: str
    description: str
    params: list[StrategyParam]


class Trade(ResponseModel):
    entry_date: str | None
    exit_date: str | None
    direction: str
    entry_price: float
    exit_price: float
    size: float
    pnl: float
    return_: float = Field(alias="return")
    duration: int


class MonthlyRow(ResponseModel):
    year: int
    months: list[float | None]


class TimePoint(ResponseModel):
    time: str
    value: float


class BacktestResult(ResponseModel):
    symbol: str
    kind: str
    strategy_name: str
    params: dict[str, float | bool | str]
    start: str | None
    end: str | None
    fee: float
    slippage: float
    init_cash: float
    benchmark: str | None
    execution_constraints: bool = True
    metrics: dict[str, float | None]
    equity: list[TimePoint]
    benchmark_equity: list[TimePoint]
    drawdown: list[TimePoint]
    monthly: list[MonthlyRow]
    trades: list[Trade]
    run_id: int | None


class RunInfo(ResponseModel):
    id: int
    symbol: str
    kind: str
    strategy_name: str
    params: dict[str, float | bool | str]
    start: str | None
    end: str | None
    fee: float
    slippage: float
    metrics: dict[str, float | None]
    created_at: str | None


class ParamScanResult(ResponseModel):
    kind: str
    x_key: str
    y_key: str
    x: list[float]
    y: list[float]
    grid: list[list[float | None]]
    n: int


class FactorParamInfo(ResponseModel):
    key: str
    label: str
    default: float
    min: float | None
    max: float | None
    step: float


class FactorInfo(ResponseModel):
    id: int | None = None
    key: str
    name: str
    expression: str
    description: str
    builtin: bool | None = None
    group: str | None = None
    category: str | None = None
    params: list[FactorParamInfo] | None = None
    example: str | None = None


class BoardInfo(ResponseModel):
    board: str
    first_date: str
    last_date: str
    bars: int


class RotationRow(ResponseModel):
    board: str
    momentum: float
    reversal: float
    rel_strength: float
    close: float
    last_date: str


class FactorPreviewResult(ResponseModel):
    valid: bool
    current: float | None
    series: list[TimePoint]


class SavedStrategyInfo(ResponseModel):
    id: int
    name: str
    entry_expr: str
    exit_expr: str
    description: str
    created_at: str | None


class StrategiesResponse(ResponseModel):
    builtin_count: int
    user_count: int
    builtin: list[StrategyInfo]
    user: list[SavedStrategyInfo]


class IcReportQuantileReturns(ResponseModel):
    quantile: int
    return_: float | None = Field(alias="return")
    count: int


class IcReport(ResponseModel):
    factor_name: str
    horizon: int
    ic_mean: float
    ic_ir: float
    ic_positive_ratio: float
    ic_series: list[TimePoint]
    quantile_returns: list[IcReportQuantileReturns]
    spread_return: float
    monotonic: bool
    expression: str
    symbol: str


class DiscoveryCandidate(ResponseModel):
    template: str
    label: str
    expression: str
    ic_mean: float
    ic_ir: float
    ic_positive_ratio: float
    spread_return: float
    monotonic: bool


class MlModelInfo(ResponseModel):
    id: int
    name: str
    symbol: str
    horizon: int
    features: list[str]
    metrics: dict[str, float | bool | None]
    created_at: str | None


class MlReportImportance(ResponseModel):
    feature: str
    importance: float


class MlReport(ResponseModel):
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
    importance: list[MlReportImportance]
    predictions: list[TimePoint]
    actuals: list[TimePoint]
    dates: list[str]
    model_id: int | None = None


class MarketStatusTask(ResponseModel):
    id: int
    kind: str | None = None
    status: str
    done: int
    total: int
    message: str


class MarketStatusAutoSync(ResponseModel):
    enabled: bool
    last_success: str | None
    last_error: str | None


class MarketStatus(ResponseModel):
    total: int
    with_bars: int
    hk_total: int | None = None
    hk_with_bars: int | None = None
    task: MarketStatusTask | None
    auto_sync: MarketStatusAutoSync | None = None


class CrossIcRow(ResponseModel):
    factor: str
    name: str
    group: str
    category: str
    ic_mean: float
    ic_ir: float
    ic_positive_ratio: float
    samples: int
    recent_ic: float | None = None
    recent_icir: float | None = None
    recent_n: int | None = None
    stale: bool | None = None
    sign_flip: bool | None = None
    recent_pass: bool | None = None


class CrossCacheInfo(ResponseModel):
    hit: int
    computed: int
    params_fp: str
    cached_at: str | None


class CrossIcResult(ResponseModel):
    symbols: int
    horizon: int
    start: str
    freq: Literal["D", "W", "M"] | None = None
    rows: int
    screened: int
    ranking: list[CrossIcRow]
    cache: CrossCacheInfo
    excluded_factors: list[str] | None = None
    calibrated_threshold: float | None = None
    min_abs_ic: float | None = None
    recent_periods: int | None = None
    stale_count: int | None = None


class SavedLearnedInfo(ResponseModel):
    key: str
    id: int
    n_values: int


class CrossMlResultImportance(ResponseModel):
    feature: str
    importance: float


class CrossMlResult(ResponseModel):
    label_timing: LabelTiming | None = None
    features: list[str]
    test_ic: float
    rmse: float
    top_k: int
    top_avg_forward: float
    bottom_avg_forward: float
    spread: float
    samples: int
    importance: list[CrossMlResultImportance]
    symbols: int
    horizon: int
    cache: CrossCacheInfo
    saved: SavedLearnedInfo | None = None


class MiningTaskInfo(ResponseModel):
    id: int
    kind: str
    status: Literal["pending"] | Literal["running"] | Literal["done"] | Literal["failed"] | Literal["cancelled"]
    result: (
        CrossIcResult
        | CrossMlResult
        | ComboResult
        | RefineResult
        | OrthoResult
        | DeepFactorResult
        | None
    )
    message: str
    started_at: str | None
    finished_at: str | None

    @field_validator("result", mode="before")
    @classmethod
    def validate_task_result(cls, value, info):
        if value is None:
            return value
        kind = info.data.get("kind")
        if kind not in TASK_RESULTS:
            raise ValueError(f"未知研究任务类型: {kind}")
        return TASK_RESULTS[kind].model_validate(value)


class LabelTiming(ResponseModel):
    policy: str
    train_rows: int | None = None
    purged_rows: int | None = None
    train_last_label_end: str | None = None
    test_start: str | None = None
    window: int | None = None
    first_decision: str | None = None
    last_decision: str | None = None


class ComboResultMetrics(ResponseModel):
    annual_return: float | None = None
    benchmark_annual: float | None = None
    excess_annual: float | None = None
    cum_return: float | None = None
    max_drawdown: float | None = None
    volatility: float | None = None
    sharpe: float | None = None
    win_rate: float | None = None
    beat_ratio: float | None = None
    avg_turnover: float | None = None
    index_coverage: float | None = None
    index_annual: float | None = None
    excess_vs_index: float | None = None


class ComboResultEquity(ResponseModel):
    time: str
    value: float


class ComboResultBenchmarkEquity(ResponseModel):
    time: str
    value: float


class ComboResultMonthly(ResponseModel):
    date: str
    combo: float
    benchmark: float
    turnover: float
    cost: float | None = None
    top: list[str]
    regime: str | None = None
    active_factors: list[str] | None = None


class ComboResult(ResponseModel):
    label_timing: LabelTiming | None = None
    freq: Literal["D", "W", "M"] | None = None
    benchmark_symbol: str | None = None
    benchmark_kind: Literal["total_return", "price", "unavailable"] | None = None
    months: int
    factor_keys: list[str] | None = None
    top_k: int | None = None
    weights: dict[str, float] | None = None
    cost_model: dict[str, float] | None = None
    metrics: ComboResultMetrics
    equity: list[ComboResultEquity]
    benchmark_equity: list[ComboResultBenchmarkEquity]
    monthly: list[ComboResultMonthly]
    skipped_months: int | None = None
    inactive_months: int | None = None
    regime_counts: dict[str, float] | None = None
    factor_usage: dict[str, float] | None = None
    last_window_ic: dict[str, float] | None = None
    hold_months: int | None = None
    three_state: bool | None = None
    rebalance_mode: Literal["periodic", "event"] | None = None
    confirm_periods: int | None = None
    rebalance_count: int | None = None
    out_of_sample: ComboResult | None = None
    train_months: int | None = None
    stale_dropped: list[str] | None = None
    learned_keys: list[str] | None = None

    @model_validator(mode="before")
    @classmethod
    def expose_out_of_sample_summary(cls, value):
        # 历史样本外结果仅带嵌套报告；新增顶层摘要保持同一个响应契约。
        if isinstance(value, dict) and isinstance(value.get("out_of_sample"), dict):
            report = value["out_of_sample"]
            value = {
                **{
                    k: report[k]
                    for k in (
                        "months",
                        "metrics",
                        "equity",
                        "benchmark_equity",
                        "monthly",
                        "cost_model",
                    )
                    if k in report
                },
                **value,
            }
        return value


class RefineCluster(ResponseModel):
    factor: str
    members: list[str]
    icir: float


class RefineResult(ResponseModel):
    calibrated_threshold: float
    raw_noise_threshold: float
    noise_ic_quantiles: dict[str, float]
    passed_count: int
    live_count: int | None = None
    stale_count: int | None = None
    independent_count: int
    passed: list[CrossIcRow]
    stale: list[CrossIcRow] | None = None
    clusters: list[RefineCluster]
    cache: CrossCacheInfo | None = None
    start: str | None = None
    horizon: int | None = None
    recent_periods: int | None = None
    require_recent: bool | None = None


class OrthoRow(ResponseModel):
    factor: str
    ic_mean: float
    ic_ir: float
    ortho_ic_mean: float | None = None
    ortho_ic_ir: float | None = None
    ic_delta: float | None = None


class OrthoResult(ResponseModel):
    risk_keys: list[str]
    missing_risk_keys: list[str]
    report: list[OrthoRow]
    start: str | None = None
    horizon: int | None = None
    lhb_rows: int | None = None


class DeepFactorResult(ResponseModel):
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
    start: str | None = None
    month_end: bool | None = None
    cap_weight: bool | None = None
    test_ic_vw: float | None = None
    saved: SavedLearnedInfo | None = None


class LearnedFactorInfo(ResponseModel):
    id: int
    key: str
    name: str
    kind: str
    n_values: int
    metrics: dict[str, float | bool | None]


class ScreenRow(ResponseModel):
    symbol: str
    date: str
    __pydantic_extra__: dict[str, str | float | None] = Field(init=False)


class ScreenResult(ResponseModel):
    as_of: str | None
    count: int
    rows: list[ScreenRow]


class PortfolioResultFrontier(ResponseModel):
    target: float
    annual_return: float
    volatility: float
    sharpe: float


class PortfolioResult(ResponseModel):
    method: str
    weights: dict[str, float]
    frontier: list[PortfolioResultFrontier]


class PaperStateAccount(ResponseModel):
    id: int
    cash: float
    init_cash: float
    max_weight: float
    stop_loss: float


class PaperStatePositions(ResponseModel):
    symbol: str
    shares: float
    cost: float
    close: float | None
    value: float
    pnl: float | None


class PaperStateEquityCurve(ResponseModel):
    time: str
    value: float


class PaperStateFills(ResponseModel):
    symbol: str
    side: str
    shares: float
    price: float
    date: str
    note: str


class PaperState(ResponseModel):
    account: PaperStateAccount
    equity: float
    market_value: float
    as_of: str | None
    positions: list[PaperStatePositions]
    equity_curve: list[PaperStateEquityCurve] | None = None
    fills: list[PaperStateFills] | None = None


class Page(ResponseModel):
    count: int
    total: int
    limit: int
    offset: int


class FactorsResponse(Page):
    factors: list[FactorInfo]


class BacktestsResponse(Page):
    runs: list[RunInfo]


class MlModelsResponse(Page):
    models: list[MlModelInfo]


class LearnedFactorsResponse(Page):
    factors: list[LearnedFactorInfo]


class DiscoveryResponse(ResponseModel):
    symbol: str
    horizon: int
    candidates: list[DiscoveryCandidate]


class BoardsResponse(ResponseModel):
    count: int
    boards: list[BoardInfo]


class RotationResponse(ResponseModel):
    horizon: int
    count: int
    as_of: str | None
    ranking: list[RotationRow]


class DownloadSummary(ResponseModel):
    downloaded: int
    inserted: int


class FundamentalsRefresh(ResponseModel):
    symbol: str
    valuation: DownloadSummary
    financial: DownloadSummary | None


class BoardRefresh(DownloadSummary):
    board: str


class BoardsRefresh(ResponseModel):
    source: str
    boards: int
    refreshed: int
    failed: int
    errors: list[str]
    results: list[BoardRefresh]


class BoardBar(ResponseModel):
    symbol: str
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    amount: float | None
    source: str


class BoardBars(ResponseModel):
    board: str
    count: int
    bars: list[BoardBar]


class UniverseRefresh(ResponseModel):
    total: int
    added: int
    renamed: int
    delisted: list[str]
    market: str


class MarketTaskResponse(ResponseModel):
    task: MarketStatusTask | None


class TaskStarted(ResponseModel):
    task_id: int


class TaskCancelResponse(ResponseModel):
    task_id: int
    status: Literal["pending", "running", "done", "failed", "cancelled"]
    message: str = ""


class OverviewData(ResponseModel):
    symbols: int
    bars: int
    first_date: str | None = None
    last_date: str | None = None
    benchmark_symbol: str | None = None
    benchmark_last_date: str | None = None


class OverviewRegime(ResponseModel):
    label: Literal["bull", "chop", "bear", "unknown"]
    label_cn: str
    close: float | None = None
    ma200: float | None = None
    distance: float | None = None
    as_of: str | None = None
    spark: list[TimePoint]


class OverviewFactor(ResponseModel):
    factor: str
    name: str
    category: str
    group: str
    ic_mean: float
    ic_ir: float
    ic_positive_ratio: float
    recent_ic: float | None = None
    stale: bool = False
    sign_flip: bool = False
    recent_pass: bool | None = None
    direction: Literal["正向", "反向"]
    strength: float


class OverviewStrategy(ResponseModel):
    key: str
    title: str
    kind: str
    status: Literal["validated", "watch", "research", "insufficient"]
    status_label: str
    run_at: str | None = None
    task_id: int | None = None
    months: int | None = None
    out_of_sample: bool = False
    metrics: ComboResultMetrics | None = None
    equity: list[TimePoint]
    benchmark_equity: list[TimePoint]
    note: str


class OverviewModel(ResponseModel):
    key: str
    name: str
    kind: str
    test_ic: float | None = None
    baseline_ic: float | None = None
    icir: float | None = None
    beats_baseline: bool | None = None
    n_stocks: int | None = None
    train_months: int | None = None
    test_months: int | None = None
    note: str
    run_at: str | None = None


class OverviewCapacity(ResponseModel):
    key: str
    label: str
    account_size: float | None = None
    annual_return: float | None = None
    excess_annual: float | None = None
    excess_vs_index: float | None = None
    max_drawdown: float | None = None
    sharpe: float | None = None


class OverviewInsight(ResponseModel):
    key: str
    title: str
    body: str
    tone: Literal["good", "warn", "bad", "neutral"]


class OverviewPipelineStep(ResponseModel):
    key: str
    label: str
    detail: str
    status: Literal["done", "warn", "pending"]


class OverviewLog(ResponseModel):
    id: int
    kind: str
    kind_label: str
    status: str
    started_at: str | None = None
    summary: str


class OverviewRisk(ResponseModel):
    key: str
    title: str
    detail: str
    level: Literal["high", "medium", "low"]


class OverviewVerdict(ResponseModel):
    label: str
    tone: Literal["good", "warn", "bad", "neutral"]
    headline: str
    subline: str
    score: int


class OverviewSector(ResponseModel):
    board: str
    momentum_20d: float
    rel_strength_20d: float


class OverviewActiveFactor(ResponseModel):
    """当前状态启用的因子：权重带符号（负=反向使用）。"""

    factor: str
    name: str
    weight: float
    direction: str
    recent_ic: float | None = None
    stale: bool = False


class OverviewAlgorithmState(ResponseModel):
    key: str
    label: str
    rule: str
    factors: list[OverviewActiveFactor] = Field(default_factory=list)
    months: int | None = None
    excess_annual: float | None = None
    win_rate: float | None = None


class OverviewAlgorithm(ResponseModel):
    name: str
    version: str
    universe: str
    frequency: str
    horizon: int
    top_k: int
    cost: str
    train_note: str
    states: list[OverviewAlgorithmState] = Field(default_factory=list)
    oos_months: int | None = None
    oos_annual: float | None = None
    oos_benchmark: float | None = None
    oos_excess: float | None = None
    oos_drawdown: float | None = None
    oos_sharpe: float | None = None
    avg_turnover: float | None = None
    caveats: list[str] = Field(default_factory=list)


class OverviewMarketJudgment(ResponseModel):
    stance: Literal["attack", "balance", "defend", "unknown"]
    stance_label: str
    position_range: str
    target_position: float
    headline: str
    summary: str
    state_key: str | None = None
    state_rule: str | None = None
    state_months: int | None = None
    state_excess: float | None = None
    state_win_rate: float | None = None
    active_factors: list[OverviewActiveFactor] = Field(default_factory=list)
    flip_up: float | None = None
    flip_down: float | None = None
    position_note: str | None = None
    ret_20d: float | None = None
    ret_60d: float | None = None
    sectors_as_of: str | None = None
    top_sectors: list[OverviewSector] = Field(default_factory=list)
    weak_sectors: list[OverviewSector] = Field(default_factory=list)


class OverviewPrinciple(ResponseModel):
    title: str
    detail: str
    factor_name: str
    direction: str


class OverviewScoreFactor(ResponseModel):
    """算法分明细行：因子截面百分位 × ICIR 归一化权重 = 贡献（百分制）。"""

    factor: str
    name: str
    weight: float
    rank: float
    contribution: float


class OverviewStockPick(ResponseModel):
    rank: int
    symbol: str
    name: str
    score: float | None = None
    weight: float
    close: float | None = None
    ret_20d: float | None = None
    tags: list[str] = Field(default_factory=list)
    reason: str = ""
    breakdown: list[OverviewScoreFactor] = Field(default_factory=list)


class OverviewAdvice(ResponseModel):
    as_of: str | None = None
    source_label: str = ""
    state_key: str | None = None
    state_label: str | None = None
    score_method: str = ""
    style_headline: str
    style_summary: str
    principles: list[OverviewPrinciple] = Field(default_factory=list)
    picks: list[OverviewStockPick] = Field(default_factory=list)


class ResearchOverview(ResponseModel):
    generated_at: str
    snapshot_label: str | None = None
    latest_factor_task_at: str | None = None
    data: OverviewData
    regime: OverviewRegime
    verdict: OverviewVerdict
    headline_metrics: dict[str, float | None]
    factors: list[OverviewFactor]
    strategies: list[OverviewStrategy]
    models: list[OverviewModel]
    capacity: list[OverviewCapacity]
    insights: list[OverviewInsight]
    pipeline: list[OverviewPipelineStep]
    logs: list[OverviewLog]
    risks: list[OverviewRisk]
    market_judgment: OverviewMarketJudgment | None = None
    advice: OverviewAdvice | None = None
    algorithm: OverviewAlgorithm | None = None



class MetronResult(ResponseModel):
    """Metron 模型选择 / 闭环验证结果。"""

    name: str
    status: str = ""
    family: str = ""
    params: dict[str, object] = Field(default_factory=dict)
    rmse: float | None = None
    baseline_rmse: float | None = None
    beats_baseline: bool | None = None
    guard: dict[str, object] = Field(default_factory=dict)
    summary: dict[str, object] = Field(default_factory=dict)
    report_md: str = ""
    closed_loop: bool = False
    loop_status: str | None = None
    loop_reason: str = ""
    gate_reasons: list[object] = Field(default_factory=list)
    feedback: dict[str, object] | None = None
    symbols: int | None = None
    start: str | None = None
    horizon: int | None = None


TASK_RESULTS = {
    "cross_ic": CrossIcResult,
    "cross_ml": CrossMlResult,
    "combo": ComboResult,
    "refine": RefineResult,
    "ortho": OrthoResult,
    "regime": ComboResult,
    "timing": ComboResult,
    "deep_factor": DeepFactorResult,
    "lhb_ic": OrthoResult,
    "metron": MetronResult,
}

# Resolve the recursive combo report and task result forward references.
MiningTaskInfo.model_rebuild()
