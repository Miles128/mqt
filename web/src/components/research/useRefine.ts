import { useState } from "react";
import { factorOrtho, factorRefine, type OrthoResult, type RefineResult } from "../../api";
import { runMiningJob } from "../../researchTask";
import { parseKeys } from "./utils";

export function useRefine({ onError }: { onError: (msg: string) => void }) {
  const [maxStocks, setMaxStocks] = useState("600");
  const [horizon, setHorizon] = useState("20");
  const [start, setStart] = useState("20230101");
  const [corr, setCorr] = useState("0.7");
  const [riskKeys, setRiskKeys] = useState("vol20");
  const [requireRecent, setRequireRecent] = useState(true);
  const [busy, setBusy] = useState<"refine" | "ortho" | null>(null);
  const [refine, setRefine] = useState<RefineResult | null>(null);
  const [ortho, setOrtho] = useState<OrthoResult | null>(null);

  const panel = {
    max_stocks: Number(maxStocks) || 600,
    horizon: Number(horizon) || 20,
    start: start.trim() || undefined,
  };

  const doRefine = async () => {
    setBusy("refine");
    const r = await runMiningJob<RefineResult>(
      () => factorRefine({ ...panel, corr_threshold: Number(corr) || 0.7, require_recent: requireRecent }),
      onError,
    );
    if (r) {
      setRefine(r);
      onError(
        `精炼完成：噪声阈值 ${r.calibrated_threshold}，通过 ${r.passed_count}，近期有效 ${r.live_count ?? r.passed_count}，独立 ${r.independent_count}` +
          ((r.stale_count ?? 0) > 0 ? `，剔除陈旧 ${r.stale_count}` : ""),
      );
    }
    setBusy(null);
  };

  const doOrtho = async () => {
    const keys = refine?.clusters.map((c) => c.factor) ?? [];
    if (keys.length < 1) {
      onError("请先运行因子精炼，用独立代表做正交");
      return;
    }
    setBusy("ortho");
    const r = await runMiningJob<OrthoResult>(
      () =>
        factorOrtho({
          ...panel,
          factor_keys: keys,
          risk_keys: parseKeys(riskKeys).length > 0 ? parseKeys(riskKeys) : ["vol20"],
        }),
      onError,
    );
    if (r) {
      setOrtho(r);
      onError(`正交完成：${r.report.length} 个因子 vs ${r.risk_keys.join("/") || "无风险列"}`);
    }
    setBusy(null);
  };

  return { maxStocks, setMaxStocks, horizon, setHorizon, start, setStart, corr, setCorr, riskKeys, setRiskKeys, requireRecent, setRequireRecent, busy, refine, ortho, doRefine, doOrtho };
}
