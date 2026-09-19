import { useState } from "react";
import { type ComboResult, regimeCombo, timingCombo } from "../../api";
import { runMiningJob } from "../../researchTask";

export function useTiming({ onError }: { onError: (msg: string) => void }) {
  const [maxStocks, setMaxStocks] = useState("5000");
  const [horizon, setHorizon] = useState("60");
  const [start, setStart] = useState("20080101");
  const [topK, setTopK] = useState("50");
  const [fee, setFee] = useState("0.0003");
  const [windowN, setWindowN] = useState("12");
  const [holdMonths, setHoldMonths] = useState("3");
  const [oos, setOos] = useState(true);
  const [threeState, setThreeState] = useState(true);
  const [market, setMarket] = useState<"A" | "HK">("A");
  const [busy, setBusy] = useState<"timing" | "regime" | null>(null);
  const [timing, setTiming] = useState<ComboResult | null>(null);
  const [regime, setRegime] = useState<ComboResult | null>(null);

  const panel = {
    max_stocks: Number(maxStocks) || 5000,
    horizon: Number(horizon) || 60,
    start: start.trim() || undefined,
    top_k: Number(topK) || 50,
    fee: Number(fee) || 0,
    train_frac: oos ? 0.6 : null,
    market,
  };

  const doTiming = async () => {
    setBusy("timing");
    const r = await runMiningJob<ComboResult>(
      () =>
        timingCombo({
          ...panel,
          window: Number(windowN) || 12,
          mode: "ic",
          hold_months: Number(holdMonths) || 3,
        }),
      onError,
    );
    if (r) {
      setTiming(r);
      const view = r.out_of_sample ?? r;
      onError(`因子择时完成：${view.months} 期，超额 ${view.metrics.excess_annual == null ? "暂无统计" : (view.metrics.excess_annual * 100).toFixed(1) + "%"}`);
    }
    setBusy(null);
  };

  const doRegime = async () => {
    setBusy("regime");
    const r = await runMiningJob<ComboResult>(
      () => regimeCombo({ ...panel, three_state: threeState }),
      onError,
    );
    if (r) {
      setRegime(r);
      const view = r.out_of_sample ?? r;
      onError(`Regime 完成：${view.months} 期，超额 ${view.metrics.excess_annual == null ? "暂无统计" : (view.metrics.excess_annual * 100).toFixed(1) + "%"}`);
    }
    setBusy(null);
  };

  return { maxStocks, setMaxStocks, horizon, setHorizon, start, setStart, topK, setTopK, fee, setFee, windowN, setWindowN, holdMonths, setHoldMonths, oos, setOos, threeState, setThreeState, market, setMarket, busy, timing, regime, doTiming, doRegime };
}
