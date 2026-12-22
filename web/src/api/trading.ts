/** 扫描器、组合优化与模拟盘。 */

import { jsonInit, longRequest, request } from "./client";
import type { PaperState, PortfolioResult, ScreenResult } from "./types";

export function runScreener(req: {
  conditions: { key: string; op: "gt" | "lt" | "top_n" | "bottom_n"; value?: number; n?: number }[];
  max_stocks?: number;
  start?: string;
  horizon?: number;
  refresh?: boolean;
  fundamental_cols?: string[];
}): Promise<ScreenResult> {
  return longRequest("/api/v1/screener/run", jsonInit("POST", req));
}

export function optimizePortfolio(req: {
  symbols: string[];
  method: "equal" | "inverse_volatility" | "risk_parity" | "max_sharpe" | "frontier";
  max_weight?: number;
}): Promise<PortfolioResult> {
  return longRequest("/api/v1/portfolio/optimize", jsonInit("POST", req));
}

export function getPaper(): Promise<PaperState> {
  return request("/api/v1/paper");
}

export function rebalancePaper(weights: Record<string, number>, asOf?: string): Promise<PaperState> {
  return request(
    "/api/v1/paper/rebalance",
    jsonInit("POST", asOf ? { weights, as_of: asOf } : { weights }),
    60_000,
  );
}

export function settlePaper(): Promise<PaperState> {
  return request("/api/v1/paper/settle", { method: "POST" }, 60_000);
}
