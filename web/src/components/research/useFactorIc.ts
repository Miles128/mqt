import { useState } from "react";
import { runFactorIc, type IcReport } from "../../api";

export function useFactorIc({ current, onError }: { current: string; onError: (msg: string) => void }) {
  const [expr, setExpr] = useState("mom20");
  const [horizon, setHorizon] = useState("5");
  const [report, setReport] = useState<IcReport | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    setBusy(true);
    try {
      const r = await runFactorIc(current, expr, Number(horizon) || 5);
      setReport(r);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const qColors = (v: number | null) => {
    if (v === null) return "#64748b";
    return v >= 0 ? "var(--up)" : "var(--down)";
  };

  return { expr, setExpr, horizon, setHorizon, report, busy, run, qColors };
}
