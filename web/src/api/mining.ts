/** 全市场挖掘：截面 IC/ML、组合、精炼、正交、择时与龙虎榜。 */

import type { components } from "../api-types";
import { jsonInit, request } from "./client";

function postTask(
  url: string,
  body: Record<string, unknown>,
): Promise<components["schemas"]["TaskStarted"]> {
  return request(url, jsonInit("POST", { ...body, async_run: true }));
}

export function comboBacktest(req: {
  freq?: "D" | "W" | "M";
  factor_keys?: string[];
  top_n_factors?: number;
  max_stocks?: number;
  horizon?: number;
  start?: string;
  top_k?: number;
  fee?: number;
  slippage?: number;
  train_frac?: number | null;
  account_size?: number;
  fundamental_cols?: string[];
  refresh?: boolean;
  async_run?: true;
}): Promise<components["schemas"]["TaskStarted"]> {
  return request(
    "/api/v1/research/combo-backtest",
    jsonInit("POST", { ...req, async_run: req.async_run ?? true }),
  );
}

export function crossIc(req: {
  freq?: "D" | "W" | "M";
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
  return request(
    "/api/v1/research/cross-ic",
    jsonInit("POST", { ...req, async_run: req.async_run ?? true }),
  );
}

export function crossMl(req: {
  freq?: "D" | "W" | "M";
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
  return request(
    "/api/v1/research/cross-ml",
    jsonInit("POST", { ...req, async_run: req.async_run ?? true }),
  );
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
  freq?: "D" | "W" | "M";
  three_state?: boolean;
  max_stocks?: number;
  horizon?: number;
  start?: string;
  top_k?: number;
  fee?: number;
  slippage?: number;
  train_frac?: number | null;
  account_size?: number;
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
  account_size?: number;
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

export function getLearnedFactors(): Promise<components["schemas"]["LearnedFactorsResponse"]> {
  return request("/api/v1/research/learned-factors");
}

export function deleteLearnedFactor(id: number): Promise<void> {
  return request(`/api/v1/research/learned-factors/${id}`, { method: "DELETE" });
}
