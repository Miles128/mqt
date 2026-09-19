import type { components } from "./api-types";

// 契约类型直接取自后端 OpenAPI（npm run gen:api），避免前后端字段漂移。
// 注：Bar 是行情接口返回的元素（含 symbol/adjust/source），保留历史命名。
export type Bar = components["schemas"]["BarOut"];
export type SymbolStatus = components["schemas"]["SymbolStatusOut"];

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, init);
  if (!resp.ok) {
    const detail = await resp.json().catch(() => ({}));
    throw new Error((detail as { detail?: string }).detail ?? `HTTP ${resp.status}`);
  }
  return resp.json() as Promise<T>;
}

export function getWarehouseStatus(): Promise<{ symbols: number; warehouse: SymbolStatus[] }> {
  return request("/api/v1/bars/status");
}

export function getBars(symbol: string, limit = 2000): Promise<{ symbol: string; count: number; bars: Bar[] }> {
  return request(`/api/v1/bars?symbol=${encodeURIComponent(symbol)}&limit=${limit}`);
}

export function refreshSymbol(
  symbol: string,
): Promise<{ symbol: string; downloaded: number; inserted: number; status: SymbolStatus | null }> {
  return request("/api/v1/bars/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol }),
  });
}

/* ── 策略与回测 ── */

export interface StrategyParam {
  key: string;
  label: string;
  type: "number" | "bool" | "choice";
  default: number | boolean | string;
  min: number | null;
  max: number | null;
  step: number;
  choices: string[];
  hint: string;
}

export interface StrategyInfo {
  kind: string;
  name: string;
  description: string;
  params: StrategyParam[];
}

export interface Trade {
  entry_date: string | null;
  exit_date: string | null;
  direction: string;
  entry_price: number;
  exit_price: number;
  size: number;
  pnl: number;
  return: number;
  duration: number;
}

export interface MonthlyRow {
  year: number;
  months: (number | null)[];
}

export interface TimePoint {
  time: string;
  value: number;
}

export interface BacktestResult {
  symbol: string;
  kind: string;
  strategy_name: string;
  params: Record<string, number | boolean | string>;
  start: string | null;
  end: string | null;
  fee: number;
  slippage: number;
  init_cash: number;
  benchmark: string | null;
  metrics: Record<string, number | null>;
  equity: TimePoint[];
  benchmark_equity: TimePoint[];
  drawdown: TimePoint[];
  monthly: MonthlyRow[];
  trades: Trade[];
  run_id: number | null;
}

export interface RunInfo {
  id: number;
  symbol: string;
  kind: string;
  strategy_name: string;
  params: Record<string, number | boolean | string>;
  start: string | null;
  end: string | null;
  fee: number;
  slippage: number;
  metrics: Record<string, number | null>;
  created_at: string | null;
}

export function runBacktest(req: {
  symbol: string;
  kind: string;
  params: Record<string, number | boolean | string>;
  fee: number;
  slippage: number;
  benchmark: string | null;
}): Promise<BacktestResult> {
  return request("/api/v1/backtests/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

export function getBacktestHistory(limit = 20): Promise<{ count: number; runs: RunInfo[] }> {
  return request(`/api/v1/backtests?limit=${limit}`);
}

export interface ParamScanResult {
  kind: string;
  x_key: string;
  y_key: string;
  x: number[];
  y: number[];
  grid: (number | null)[][];
  n: number;
}

export function scanBacktest(req: {
  symbol: string;
  kind: string;
  n?: number;
  fee?: number;
}): Promise<ParamScanResult> {
  return request("/api/v1/backtests/scan", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

/* ── 因子库与自定义策略 ── */

export interface FactorParamInfo {
  key: string;
  label: string;
  default: number;
  min: number | null;
  max: number | null;
  step: number;
}

export interface FactorInfo {
  id?: number;
  key: string;
  name: string;
  expression: string;
  description: string;
  builtin?: boolean;
  group?: string;
  category?: string;
  params?: FactorParamInfo[];
  example?: string;
}

export interface BoardInfo {
  board: string;
  first_date: string;
  last_date: string;
  bars: number;
}

export interface RotationRow {
  board: string;
  momentum: number;
  reversal: number;
  rel_strength: number;
  close: number;
  last_date: string;
}

export interface FactorPreview {
  valid: boolean;
  current: number | null;
  series: TimePoint[];
}

export interface SavedStrategyInfo {
  id: number;
  name: string;
  entry_expr: string;
  exit_expr: string;
  description: string;
  created_at: string | null;
}

export interface StrategiesResponse {
  builtin_count: number;
  user_count: number;
  builtin: StrategyInfo[];
  user: SavedStrategyInfo[];
}

export function getStrategies(): Promise<StrategiesResponse> {
  return request("/api/v1/strategies");
}

export async function getFactors(): Promise<{ count: number; factors: FactorInfo[] }> {
  const factors: FactorInfo[] = [];
  let total = Infinity;
  while (factors.length < total) {
    const page = await request<{ total: number; factors: FactorInfo[] }>(
      `/api/v1/factors?limit=100&offset=${factors.length}`,
    );
    total = page.total;
    if (page.factors.length === 0 && factors.length < total) {
      throw new Error("因子列表分页返回空页，请刷新重试");
    }
    factors.push(...page.factors);
  }
  return { count: factors.length, factors };
}

export function createFactor(body: {
  key: string;
  name: string;
  expression: string;
  description: string;
  params_decl?: string;
}): Promise<FactorInfo> {
  return request("/api/v1/factors", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function deleteFactor(id: number): Promise<void> {
  return request(`/api/v1/factors/${id}`, { method: "DELETE" });
}

export function previewFactor(symbol: string, expression: string): Promise<FactorPreview> {
  return request("/api/v1/factors/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol, expression }),
  });
}

export function createStrategy(body: {
  name: string;
  entry_expr: string;
  exit_expr: string;
  description: string;
}): Promise<SavedStrategyInfo> {
  return request("/api/v1/strategies", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function deleteStrategy(id: number): Promise<void> {
  return request(`/api/v1/strategies/${id}`, { method: "DELETE" });
}

/* ── 研究：因子 IC / 发现 / ML ── */

export interface IcReport {
  factor_name: string;
  horizon: number;
  ic_mean: number;
  ic_ir: number;
  ic_positive_ratio: number;
  ic_series: TimePoint[];
  quantile_returns: { quantile: number; return: number | null; count: number }[];
  spread_return: number;
  monotonic: boolean;
  expression: string;
  symbol: string;
}

export interface DiscoveryCandidate {
  template: string;
  label: string;
  expression: string;
  ic_mean: number;
  ic_ir: number;
  ic_positive_ratio: number;
  spread_return: number;
  monotonic: boolean;
}

export interface MlModelInfo {
  id: number;
  name: string;
  symbol: string;
  horizon: number;
  features: string[];
  metrics: Record<string, number | boolean>;
  created_at: string | null;
}

export interface MlReport {
  model_name: string;
  horizon: number;
  features: string[];
  test_ic: number;
  lasso_test_ic: number;
  test_ic_ir: number;
  beats_baseline: boolean;
  test_rmse: number;
  quantile_spread: number;
  top_quantile_return: number;
  bottom_quantile_return: number;
  importance: { feature: string; importance: number }[];
  predictions: TimePoint[];
  actuals: TimePoint[];
  dates: string[];
  model_id?: number;
}

export function runFactorIc(symbol: string, expression: string, horizon: number): Promise<IcReport> {
  return request("/api/v1/research/factor-ic", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol, expression, horizon }),
  });
}

export function discoverFactors(symbol: string, horizon: number, topN = 20): Promise<{ candidates: DiscoveryCandidate[] }> {
  return request("/api/v1/research/discover", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol, horizon, top_n: topN }),
  });
}

export function trainMl(symbol: string, name: string, horizon: number): Promise<MlReport> {
  return request("/api/v1/research/ml-train", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol, name, horizon }),
  });
}

export function getMlModels(): Promise<{ count: number; models: MlModelInfo[] }> {
  return request("/api/v1/research/ml-models");
}

export function deleteMlModel(id: number): Promise<void> {
  return request(`/api/v1/research/ml-models/${id}`, { method: "DELETE" });
}

/* ── 基本面 / 行业板块 ── */

export function refreshFundamentals(symbol: string): Promise<{
  symbol: string;
  valuation: { downloaded: number; inserted: number };
  financial: { downloaded: number; inserted: number } | null;
}> {
  return request("/api/v1/fundamentals/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol }),
  });
}

export function getBoards(): Promise<{ count: number; boards: BoardInfo[] }> {
  return request("/api/v1/boards");
}

export function refreshAllBoards(): Promise<{ boards: number; refreshed: number }> {
  return request("/api/v1/boards/refresh", { method: "POST" });
}

export function sectorRotation(horizon = 20): Promise<{
  horizon: number;
  count: number;
  as_of: string | null;
  ranking: RotationRow[];
}> {
  return request("/api/v1/research/sector-rotation", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ horizon }),
  });
}

/* ── 全市场挖掘 ── */

export interface MarketStatus {
  total: number;
  with_bars: number;
  hk_total?: number;
  hk_with_bars?: number;
  task: {
    id: number;
    kind?: string;
    status: string;
    done: number;
    total: number;
    message: string;
  } | null;
  auto_sync?: {
    enabled: boolean;
    last_success: string | null;
    last_error: string | null;
  };
}

export interface CrossIcRow {
  factor: string;
  name: string;
  group: string;
  category: string;
  ic_mean: number;
  ic_ir: number;
  ic_positive_ratio: number;
  samples: number;
  recent_ic?: number;
  recent_icir?: number;
  recent_n?: number;
  stale?: boolean;
  sign_flip?: boolean;
  recent_pass?: boolean;
}

export interface CrossCacheInfo {
  hit: number;
  computed: number;
  params_fp: string;
  cached_at: string | null;
}

export interface CrossIcResult {
  symbols: number;
  horizon: number;
  start: string;
  rows: number;
  screened: number;
  ranking: CrossIcRow[];
  cache: CrossCacheInfo;
  excluded_factors?: string[];
  calibrated_threshold?: number;
  min_abs_ic?: number;
  recent_periods?: number;
  stale_count?: number;
}

export interface SavedLearnedInfo {
  key: string;
  id: number;
  n_values: number;
}

export interface CrossMlResult {
  features: string[];
  test_ic: number;
  rmse: number;
  top_k: number;
  top_avg_forward: number;
  bottom_avg_forward: number;
  spread: number;
  samples: number;
  importance: { feature: string; importance: number }[];
  symbols: number;
  horizon: number;
  cache: CrossCacheInfo;
  saved?: SavedLearnedInfo;
}

export interface MiningTaskInfo {
  id: number;
  kind: string;
  status: "pending" | "running" | "done" | "failed";
  result: CrossIcResult | CrossMlResult | ComboResult | RefineResult | OrthoResult | DeepFactorResult | null;
  message: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface ComboResult {
  months: number;
  factor_keys?: string[];
  top_k?: number;
  weights?: Record<string, number>;
  metrics: {
    annual_return: number;
    benchmark_annual: number;
    excess_annual: number;
    cum_return: number;
    max_drawdown: number;
    volatility: number;
    sharpe: number;
    win_rate: number;
    beat_ratio: number;
    avg_turnover: number;
    index_annual?: number;
    excess_vs_index?: number;
  };
  equity: { time: string; value: number }[];
  benchmark_equity: { time: string; value: number }[];
  monthly: {
    date: string;
    combo: number;
    benchmark: number;
    turnover: number;
    top: string[];
    regime?: string;
    active_factors?: string[];
  }[];
  skipped_months?: number;
  inactive_months?: number;
  regime_counts?: Record<string, number>;
  factor_usage?: Record<string, number>;
  last_window_ic?: Record<string, number>;
  hold_months?: number;
  three_state?: boolean;
  out_of_sample?: ComboResult;
  train_months?: number;
  stale_dropped?: string[];
  learned_keys?: string[];
}

export interface RefineCluster {
  factor: string;
  members: string[];
  icir: number;
}

export interface RefineResult {
  calibrated_threshold: number;
  raw_noise_threshold: number;
  noise_ic_quantiles: Record<string, number>;
  passed_count: number;
  live_count?: number;
  stale_count?: number;
  independent_count: number;
  passed: CrossIcRow[];
  stale?: CrossIcRow[];
  clusters: RefineCluster[];
  cache?: CrossCacheInfo;
  start?: string;
  horizon?: number;
  recent_periods?: number;
  require_recent?: boolean;
}

export interface OrthoRow {
  factor: string;
  ic_mean: number;
  ic_ir: number;
  ortho_ic_mean?: number;
  ortho_ic_ir?: number;
  ic_delta?: number;
}

export interface OrthoResult {
  risk_keys: string[];
  missing_risk_keys: string[];
  report: OrthoRow[];
  start?: string;
  horizon?: number;
  lhb_rows?: number;
}

export interface DeepFactorResult {
  seq_len: number;
  horizon: number;
  n_stocks: number;
  n_windows: number;
  test_ic: number;
  test_icir: number;
  gbm_ic: number;
  beats_gbm: boolean;
  train_months: number;
  test_months: number;
  device: string;
  start?: string;
  month_end?: boolean;
  cap_weight?: boolean;
  test_ic_vw?: number | null;
  saved?: SavedLearnedInfo;
}

export function comboBacktest(req: {
  factor_keys?: string[];
  top_n_factors?: number;
  max_stocks?: number;
  horizon?: number;
  start?: string;
  top_k?: number;
  fee?: number;
  slippage?: number;
  refresh?: boolean;
  async_run?: boolean;
}): Promise<{ task_id: number }> {
  return request("/api/v1/research/combo-backtest", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...req, async_run: req.async_run ?? true }),
  });
}

export function getMiningTask(taskId: number): Promise<MiningTaskInfo> {
  return request(`/api/v1/research/task/${taskId}`);
}

export function crossIc(req: {
  max_stocks?: number;
  horizon?: number;
  min_abs_ic?: number;
  start?: string;
  refresh?: boolean;
  fundamental_cols?: string[];
  async_run?: boolean;
  recent_periods?: number;
  market?: "A" | "HK";
}): Promise<{ task_id: number }> {
  return request("/api/v1/research/cross-ic", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...req, async_run: req.async_run ?? true }),
  });
}

export function crossMl(req: {
  features: string[];
  max_stocks?: number;
  horizon?: number;
  top_k?: number;
  start?: string;
  refresh?: boolean;
  fundamental_cols?: string[];
  async_run?: boolean;
  market?: "A" | "HK";
}): Promise<{ task_id: number }> {
  return request("/api/v1/research/cross-ml", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...req, async_run: req.async_run ?? true }),
  });
}

export function getMarketStatus(): Promise<MarketStatus> {
  return request("/api/v1/market/status");
}

export function refreshUniverse(
  market: "A" | "HK" = "A",
): Promise<{ added: number; total: number; renamed: number; delisted: string[]; market?: string }> {
  return request("/api/v1/market/universe/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ market }),
  });
}

export function startMarketDownload(
  workers = 6,
  mode: "missing" | "update" = "missing",
  market: "A" | "HK" = "A",
): Promise<{ task: MarketStatus["task"] }> {
  return request("/api/v1/market/download", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ workers, mode, market }),
  });
}

export function startLhbDownload(workers = 2, start = "20210101"): Promise<{ task: MarketStatus["task"] }> {
  return request("/api/v1/market/download/lhb", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ workers, start }),
  });
}

export function startValuationDownload(workers = 8): Promise<{ task: MarketStatus["task"] }> {
  return request("/api/v1/market/download/valuation", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ workers }),
  });
}

function postTask(url: string, body: Record<string, unknown>): Promise<{ task_id: number }> {
  return request(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...body, async_run: body.async_run ?? true }),
  });
}

export function factorRefine(req: {
  max_stocks?: number;
  horizon?: number;
  start?: string;
  min_abs_ic?: number;
  corr_threshold?: number;
  refresh?: boolean;
  recent_periods?: number;
  require_recent?: boolean;
}): Promise<{ task_id: number }> {
  return postTask("/api/v1/research/factor-refine", req);
}

export function factorOrtho(req: {
  factor_keys: string[];
  risk_keys?: string[];
  max_stocks?: number;
  horizon?: number;
  start?: string;
  fundamental_cols?: string[];
  refresh?: boolean;
}): Promise<{ task_id: number }> {
  return postTask("/api/v1/research/factor-ortho", req);
}

export function regimeCombo(req: {
  three_state?: boolean;
  max_stocks?: number;
  horizon?: number;
  start?: string;
  top_k?: number;
  fee?: number;
  slippage?: number;
  train_frac?: number | null;
  refresh?: boolean;
}): Promise<{ task_id: number }> {
  return postTask("/api/v1/research/regime-combo", req);
}

export function timingCombo(req: {
  factor_keys?: string[];
  max_stocks?: number;
  horizon?: number;
  start?: string;
  top_k?: number;
  fee?: number;
  window?: number;
  min_abs_ic?: number;
  mode?: "ic" | "icir";
  vote?: boolean;
  train_frac?: number | null;
  refresh?: boolean;
  hold_months?: number;
  market?: "A" | "HK";
}): Promise<{ task_id: number }> {
  return postTask("/api/v1/research/timing-combo", req);
}

export function deepFactor(req: {
  max_stocks?: number;
  horizon?: number;
  seq_len?: number;
  train_frac?: number;
  epochs?: number;
  start?: string;
  month_end?: boolean;
  cap_weight?: boolean;
}): Promise<{ task_id: number }> {
  return postTask("/api/v1/research/deep-factor", req);
}

export function lhbIc(req: {
  max_stocks?: number;
  horizon?: number;
  start?: string;
  refresh?: boolean;
}): Promise<{ task_id: number }> {
  return postTask("/api/v1/research/lhb-ic", req);
}

export interface LearnedFactorInfo {
  id: number;
  key: string;
  name: string;
  kind: string;
  n_values: number;
  metrics: Record<string, number | boolean>;
}

export function getLearnedFactors(): Promise<{ count: number; factors: LearnedFactorInfo[] }> {
  return request("/api/v1/research/learned-factors");
}

export interface ScreenRow {
  symbol: string;
  date: string;
  [key: string]: string | number;
}

export interface ScreenResult {
  as_of: string;
  count: number;
  rows: ScreenRow[];
}

export function runScreener(req: {
  conditions: { key: string; op: "gt" | "lt" | "top_n" | "bottom_n"; value?: number; n?: number }[];
  max_stocks?: number;
  start?: string;
}): Promise<ScreenResult> {
  return request("/api/v1/screener/run", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

export interface PortfolioResult {
  method: string;
  weights: Record<string, number>;
  frontier: { target: number; annual_return: number; volatility: number; sharpe: number }[];
}

export function optimizePortfolio(req: {
  symbols: string[];
  method: "equal" | "risk_parity" | "max_sharpe" | "frontier";
  max_weight?: number;
}): Promise<PortfolioResult> {
  return request("/api/v1/portfolio/optimize", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

export interface PaperState {
  account: { id: number; cash: number; init_cash: number; max_weight: number; stop_loss: number };
  equity: number;
  market_value: number;
  as_of: string | null;
  positions: { symbol: string; shares: number; cost: number; close: number | null; value: number; pnl: number | null }[];
  equity_curve?: { time: string; value: number }[];
  fills?: { symbol: string; side: string; shares: number; price: number; date: string; note: string }[];
}

export function getPaper(): Promise<PaperState> {
  return request("/api/v1/paper");
}

export function rebalancePaper(weights: Record<string, number>): Promise<PaperState> {
  return request("/api/v1/paper/rebalance", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ weights }),
  });
}

export function settlePaper(): Promise<PaperState> {
  return request("/api/v1/paper/settle", { method: "POST" });
}
