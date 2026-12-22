import type { QueryClient } from "@tanstack/react-query";
import { rebalancePaper, type PaperState } from "./api";

export function picksToWeights(
  picks: { symbol: string; weight: number }[],
): Record<string, number> {
  const weights: Record<string, number> = {};
  for (const p of picks) weights[p.symbol] = p.weight;
  return weights;
}

export async function rebalancePaperAndCache(
  queryClient: QueryClient,
  weights: Record<string, number>,
  asOf?: string,
): Promise<PaperState> {
  const updated = await rebalancePaper(weights, asOf);
  queryClient.setQueryData(["paper"], updated);
  return updated;
}
