import { useState, useEffect } from "react";
import { getMarketStatus, type MarketStatus, lhbIc, startLhbDownload, type OrthoResult } from "../../api";
import { runMiningJob } from "../../researchTask";

export function useLhb({ onError }: { onError: (msg: string) => void }) {
  const [status, setStatus] = useState<MarketStatus | null>(null);
  const [maxStocks, setMaxStocks] = useState("5000");
  const [start, setStart] = useState("20210701");
  const [busy, setBusy] = useState<"download" | "ic" | null>(null);
  const [result, setResult] = useState<OrthoResult | null>(null);

  useEffect(() => {
    void loadStatus();
  }, []);

  const loadStatus = async () => {
    try {
      setStatus(await getMarketStatus());
    } catch (e) {
      onError((e as Error).message);
    }
  };

  const doDownload = async () => {
    setBusy("download");
    try {
      const r = await startLhbDownload(2, start.trim() || "20210101");
      onError(`龙虎榜下载已启动（${r.task?.total ?? "?"} 个交易日）`);
      await loadStatus();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const doIc = async () => {
    setBusy("ic");
    const r = await runMiningJob<OrthoResult>(
      () => lhbIc({ max_stocks: Number(maxStocks) || 5000, start: start.trim() || undefined }),
      onError,
    );
    if (r) {
      setResult(r);
      onError(`龙虎榜 IC 完成：${r.report.map((row) => `${row.factor} ${row.ic_mean}`).join(" · ")}`);
    }
    setBusy(null);
  };

  const task = status?.task;
  const taskRunning = task?.status === "running";
  const taskPct = task && task.total > 0 ? Math.round((task.done / task.total) * 100) : 0;

  return { maxStocks, setMaxStocks, start, setStart, busy, result, loadStatus, doDownload, doIc, task, taskRunning, taskPct };
}
