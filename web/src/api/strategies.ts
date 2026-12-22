/** 策略库与回测。 */

import type { components } from "../api-types";
import { jsonInit, LONG_TIMEOUT_MS, request } from "./client";
import type { BacktestResult, ParamScanResult } from "./types";

export function runBacktest(req: {
  symbol: string;
  kind: string;
  params: Record<string, number | boolean | string>;
  fee: number;
  slippage: number;
  benchmark: string | null;
  start?: string;
  end?: string;
  init_cash?: number;
  execution_constraints?: boolean;
  save?: boolean;
}): Promise<BacktestResult> {
  return request("/api/v1/backtests/run", jsonInit("POST", req), 120_000);
}

export function getBacktestHistory(
  limit = 20,
  offset = 0,
): Promise<components["schemas"]["BacktestsResponse"]> {
  return request(`/api/v1/backtests?limit=${limit}&offset=${offset}`);
}

export function scanBacktest(req: {
  symbol: string;
  kind: string;
  n?: number;
  fee?: number;
}): Promise<ParamScanResult> {
  return request("/api/v1/backtests/scan", jsonInit("POST", req), LONG_TIMEOUT_MS);
}

export function getStrategies(): Promise<components["schemas"]["StrategiesResponse"]> {
  return request("/api/v1/strategies");
}

export function createStrategy(body: {
  name: string;
  entry_expr: string;
  exit_expr: string;
  description: string;
}): Promise<components["schemas"]["SavedStrategyInfo"]> {
  return request("/api/v1/strategies", jsonInit("POST", body), 60_000);
}

export function deleteStrategy(id: number): Promise<void> {
  return request(`/api/v1/strategies/${id}`, { method: "DELETE" });
}
