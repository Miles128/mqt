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
  if (resp.status === 204) return undefined as T;
  return resp.json() as Promise<T>;
}

export function getWarehouseStatus(): Promise<components["schemas"]["WarehouseStatusOut"]> {
  return request("/api/v1/bars/status");
}

export function getBars(symbol: string, limit = 2000): Promise<components["schemas"]["BarsOut"]> {
  return request(`/api/v1/bars?symbol=${encodeURIComponent(symbol)}&limit=${limit}`);
}

export function refreshSymbol(
  symbol: string,
): Promise<components["schemas"]["BarsRefreshOut"]> {
  return request("/api/v1/bars/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol }),
  });
}

/* ── 策略与回测 ── */

export type StrategyParam = components["schemas"]["StrategyParam"];

export type StrategyInfo = components["schemas"]["StrategyInfo"];

export type Trade = components["schemas"]["Trade"];

export type MonthlyRow = components["schemas"]["MonthlyRow"];

export type TimePoint = components["schemas"]["TimePoint"];

export type BacktestResult = components["schemas"]["BacktestResult"];

export type RunInfo = components["schemas"]["RunInfo"];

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

export function getBacktestHistory(limit = 20): Promise<components["schemas"]["BacktestsResponse"]> {
  return request(`/api/v1/backtests?limit=${limit}`);
}

export type ParamScanResult = components["schemas"]["ParamScanResult"];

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

export type FactorParamInfo = components["schemas"]["FactorParamInfo"];

export type FactorInfo = components["schemas"]["FactorInfo"];

export type BoardInfo = components["schemas"]["BoardInfo"];

export type RotationRow = components["schemas"]["RotationRow"];

export type FactorPreview = components["schemas"]["FactorPreviewResult"];

export type SavedStrategyInfo = components["schemas"]["SavedStrategyInfo"];

export type StrategiesResponse = components["schemas"]["StrategiesResponse"];

export function getStrategies(): Promise<StrategiesResponse> {
  return request("/api/v1/strategies");
}

export async function getFactors(): Promise<{ count: number; factors: FactorInfo[] }> {
  const factors: FactorInfo[] = [];
  let total = Infinity;
  while (factors.length < total) {
    const page = await request<components["schemas"]["FactorsResponse"]>(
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

export type IcReport = components["schemas"]["IcReport"];

export type DiscoveryCandidate = components["schemas"]["DiscoveryCandidate"];

export type MlModelInfo = components["schemas"]["MlModelInfo"];

export type MlReport = components["schemas"]["MlReport"];

export function runFactorIc(symbol: string, expression: string, horizon: number): Promise<IcReport> {
  return request("/api/v1/research/factor-ic", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol, expression, horizon }),
  });
}

export function discoverFactors(symbol: string, horizon: number, topN = 20): Promise<components["schemas"]["DiscoveryResponse"]> {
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

export function getMlModels(): Promise<components["schemas"]["MlModelsResponse"]> {
  return request("/api/v1/research/ml-models");
}

export function deleteMlModel(id: number): Promise<void> {
  return request(`/api/v1/research/ml-models/${id}`, { method: "DELETE" });
}

/* ── 基本面 / 行业板块 ── */

export function refreshFundamentals(symbol: string): Promise<components["schemas"]["FundamentalsRefresh"]> {
  return request("/api/v1/fundamentals/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol }),
  });
}

export function getBoards(): Promise<components["schemas"]["BoardsResponse"]> {
  return request("/api/v1/boards");
}

export function refreshAllBoards(): Promise<components["schemas"]["BoardsRefresh"]> {
  return request("/api/v1/boards/refresh", { method: "POST" });
}

export function sectorRotation(horizon = 20): Promise<components["schemas"]["RotationResponse"]> {
  return request("/api/v1/research/sector-rotation", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ horizon }),
  });
}

/* ── 全市场挖掘 ── */

export type MarketStatus = components["schemas"]["MarketStatus"];

export type CrossIcRow = components["schemas"]["CrossIcRow"];

export type CrossCacheInfo = components["schemas"]["CrossCacheInfo"];

export type CrossIcResult = components["schemas"]["CrossIcResult"];

export type SavedLearnedInfo = components["schemas"]["SavedLearnedInfo"];

export type CrossMlResult = components["schemas"]["CrossMlResult"];

export type MiningTaskInfo = components["schemas"]["MiningTaskInfo"];

export type ComboResult = components["schemas"]["ComboResult"];

export type RefineCluster = components["schemas"]["RefineCluster"];

export type RefineResult = components["schemas"]["RefineResult"];

export type OrthoRow = components["schemas"]["OrthoRow"];

export type OrthoResult = components["schemas"]["OrthoResult"];

export type DeepFactorResult = components["schemas"]["DeepFactorResult"];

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
  async_run?: true;
}): Promise<components["schemas"]["TaskStarted"]> {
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
  async_run?: true;
  recent_periods?: number;
  market?: "A" | "HK";
}): Promise<components["schemas"]["TaskStarted"]> {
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
  async_run?: true;
  market?: "A" | "HK";
}): Promise<components["schemas"]["TaskStarted"]> {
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
): Promise<components["schemas"]["UniverseRefresh"]> {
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
): Promise<components["schemas"]["MarketTaskResponse"]> {
  return request("/api/v1/market/download", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ workers, mode, market }),
  });
}

export function startLhbDownload(workers = 2, start = "20210101"): Promise<components["schemas"]["MarketTaskResponse"]> {
  return request("/api/v1/market/download/lhb", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ workers, start }),
  });
}

export function startValuationDownload(workers = 8): Promise<components["schemas"]["MarketTaskResponse"]> {
  return request("/api/v1/market/download/valuation", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ workers }),
  });
}

function postTask(url: string, body: Record<string, unknown>): Promise<components["schemas"]["TaskStarted"]> {
  return request(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...body, async_run: true }),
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
}): Promise<components["schemas"]["TaskStarted"]> {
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
}): Promise<components["schemas"]["TaskStarted"]> {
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
}): Promise<components["schemas"]["TaskStarted"]> {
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
}): Promise<components["schemas"]["TaskStarted"]> {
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
}): Promise<components["schemas"]["TaskStarted"]> {
  return postTask("/api/v1/research/deep-factor", req);
}

export function lhbIc(req: {
  max_stocks?: number;
  horizon?: number;
  start?: string;
  refresh?: boolean;
}): Promise<components["schemas"]["TaskStarted"]> {
  return postTask("/api/v1/research/lhb-ic", req);
}

export type LearnedFactorInfo = components["schemas"]["LearnedFactorInfo"];

export function getLearnedFactors(): Promise<components["schemas"]["LearnedFactorsResponse"]> {
  return request("/api/v1/research/learned-factors");
}

export type ScreenRow = components["schemas"]["ScreenRow"];

export type ScreenResult = components["schemas"]["ScreenResult"];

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

export type PortfolioResult = components["schemas"]["PortfolioResult"];

export function optimizePortfolio(req: {
  symbols: string[];
  method: "equal" | "inverse_volatility" | "risk_parity" | "max_sharpe" | "frontier";
  max_weight?: number;
}): Promise<PortfolioResult> {
  return request("/api/v1/portfolio/optimize", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

export type PaperState = components["schemas"]["PaperState"];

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

export type ResearchOverview = components["schemas"]["ResearchOverview"];

export function getResearchOverview(): Promise<ResearchOverview> {
  return request("/api/v1/research/overview");
}
