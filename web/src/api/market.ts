/** 行情仓库、股票池与下载任务。 */

import type { components } from "../api-types";
import { jsonInit, request } from "./client";
import type { MarketStatus } from "./types";

export function getWarehouseStatus(): Promise<components["schemas"]["WarehouseStatusOut"]> {
  return request("/api/v1/bars/status");
}

export function getBars(symbol: string, limit = 2000): Promise<components["schemas"]["BarsOut"]> {
  return request(`/api/v1/bars?symbol=${encodeURIComponent(symbol)}&limit=${limit}`);
}

export function refreshSymbol(
  symbol: string,
): Promise<components["schemas"]["BarsRefreshOut"]> {
  return request("/api/v1/bars/refresh", jsonInit("POST", { symbol }));
}

export function getMarketStatus(): Promise<MarketStatus> {
  return request("/api/v1/market/status");
}

export function refreshUniverse(
  market: "A" | "HK" = "A",
): Promise<components["schemas"]["UniverseRefresh"]> {
  return request("/api/v1/market/universe/refresh", jsonInit("POST", { market }), 90_000);
}

export function startMarketDownload(
  workers = 6,
  mode: "missing" | "update" = "missing",
  market: "A" | "HK" = "A",
): Promise<components["schemas"]["MarketTaskResponse"]> {
  return request("/api/v1/market/download", jsonInit("POST", { workers, mode, market }));
}

export function startFinancialDownload(
  workers = 6,
  start = "20140101",
): Promise<components["schemas"]["MarketTaskResponse"]> {
  return request("/api/v1/market/download/financial", jsonInit("POST", { workers, start }), 60_000);
}

export function startLhbDownload(
  workers = 2,
  start = "20210101",
): Promise<components["schemas"]["MarketTaskResponse"]> {
  return request("/api/v1/market/download/lhb", jsonInit("POST", { workers, start }));
}

export function startValuationDownload(
  workers = 8,
): Promise<components["schemas"]["MarketTaskResponse"]> {
  return request("/api/v1/market/download/valuation", jsonInit("POST", { workers }));
}

export function cancelMarketTask(
  taskId: number,
): Promise<components["schemas"]["TaskCancelResponse"]> {
  return request(`/api/v1/market/task/${taskId}/cancel`, { method: "POST" });
}
