import { useState } from "react";
import { deepFactor, type DeepFactorResult } from "../../api";
import { runMiningJob } from "../../researchTask";

export function useDeep({ onError }: { onError: (msg: string) => void }) {
  const [maxStocks, setMaxStocks] = useState("800");
  const [start, setStart] = useState("20180101");
  const [seqLen, setSeqLen] = useState("60");
  const [epochs, setEpochs] = useState("15");
  const [capWeight, setCapWeight] = useState(true);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<DeepFactorResult | null>(null);

  const run = async () => {
    setBusy(true);
    const r = await runMiningJob<DeepFactorResult>(
      () =>
        deepFactor({
          max_stocks: Number(maxStocks) || 800,
          start: start.trim() || undefined,
          seq_len: Number(seqLen) || 60,
          epochs: Number(epochs) || 15,
          cap_weight: capWeight,
        }),
      onError,
    );
    if (r) {
      setResult(r);
      const saved = r.saved ? ` · 已保存 ${r.saved.key}（${r.saved.n_values} 条）` : "";
      onError(
        `LSTM 完成：测试 IC ${r.test_ic} vs GBM ${r.gbm_ic}（${r.beats_gbm ? "超过" : "未超过"}树模型）· ${r.device}${saved}`,
      );
    }
    setBusy(false);
  };

  return { maxStocks, setMaxStocks, start, setStart, seqLen, setSeqLen, epochs, setEpochs, capWeight, setCapWeight, busy, result, run };
}
