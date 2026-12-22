import { useState } from "react";
import { lhbIc, type OrthoResult } from "../../api";
import { runMiningJob } from "../../researchTask";

export function useLhb({ onError }: { onError: (msg: string) => void }) {
  const [maxStocks, setMaxStocks] = useState("5000");
  const [start, setStart] = useState("20210701");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<OrthoResult | null>(null);

  const doIc = async () => {
    setBusy(true);
    const r = await runMiningJob<OrthoResult>(
      () => lhbIc({ max_stocks: Number(maxStocks) || 5000, start: start.trim() || undefined }),
      onError,
    );
    if (r) {
      setResult(r);
      onError(`龙虎榜 IC 完成：${r.report.map((row) => `${row.factor} ${row.ic_mean}`).join(" · ")}`);
    }
    setBusy(false);
  };

  return { maxStocks, setMaxStocks, start, setStart, busy, result, doIc };
}
