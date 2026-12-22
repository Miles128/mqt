/** 单票研究、模型库与研究简报。 */

import type { components } from "../api-types";
import { jsonInit, longRequest, request } from "./client";
import type { IcReport, MiningTaskInfo, MlReport, ResearchOverview } from "./types";

export function runFactorIc(
  symbol: string,
  expression: string,
  horizon: number,
): Promise<IcReport> {
  return longRequest(
    "/api/v1/research/factor-ic",
    jsonInit("POST", { symbol, expression, horizon }),
  );
}

export function discoverFactors(
  symbol: string,
  horizon: number,
  topN = 20,
): Promise<components["schemas"]["DiscoveryResponse"]> {
  return longRequest(
    "/api/v1/research/discover",
    jsonInit("POST", { symbol, horizon, top_n: topN }),
  );
}

export function trainMl(symbol: string, name: string, horizon: number): Promise<MlReport> {
  return longRequest("/api/v1/research/ml-train", jsonInit("POST", { symbol, name, horizon }));
}

export function getMlModels(): Promise<components["schemas"]["MlModelsResponse"]> {
  return request("/api/v1/research/ml-models");
}

export function deleteMlModel(id: number): Promise<void> {
  return request(`/api/v1/research/ml-models/${id}`, { method: "DELETE" });
}

export function getMiningTask(taskId: number): Promise<MiningTaskInfo> {
  return request(`/api/v1/research/task/${taskId}`, undefined, 15_000);
}

export function cancelMiningTask(
  taskId: number,
): Promise<components["schemas"]["TaskCancelResponse"]> {
  return request(`/api/v1/research/task/${taskId}/cancel`, { method: "POST" });
}

export function runMetron(req: Partial<components["schemas"]["MetronRequest"]>): Promise<components["schemas"]["TaskStarted"]> {
  return request(
    "/api/v1/research/metron",
    jsonInit("POST", { ...req, async_run: true }),
    60_000,
  );
}

export function getResearchOverview(): Promise<ResearchOverview> {
  return request("/api/v1/research/overview");
}
