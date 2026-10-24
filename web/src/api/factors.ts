/** 因子库、基本面与行业板块。 */

import type { components } from "../api-types";
import { jsonInit, longRequest, request } from "./client";
import type { FactorInfo, FactorPreview } from "./types";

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
  return request("/api/v1/factors", jsonInit("POST", body), 60_000);
}

export function deleteFactor(id: number): Promise<void> {
  return request(`/api/v1/factors/${id}`, { method: "DELETE" });
}

export function previewFactor(symbol: string, expression: string): Promise<FactorPreview> {
  return request(
    "/api/v1/factors/preview",
    jsonInit("POST", { symbol, expression }),
    60_000,
  );
}

export function refreshFundamentals(
  symbol: string,
): Promise<components["schemas"]["FundamentalsRefresh"]> {
  return request("/api/v1/fundamentals/refresh", jsonInit("POST", { symbol }), 90_000);
}

export function getBoards(): Promise<components["schemas"]["BoardsResponse"]> {
  return request("/api/v1/boards");
}

export function refreshAllBoards(): Promise<components["schemas"]["BoardsRefresh"]> {
  return longRequest("/api/v1/boards/refresh", jsonInit("POST", {}));
}

export function sectorRotation(
  horizon = 20,
): Promise<components["schemas"]["RotationResponse"]> {
  return longRequest("/api/v1/research/sector-rotation", jsonInit("POST", { horizon }));
}
