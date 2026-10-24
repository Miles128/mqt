import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { cancelMarketTask, getMarketStatus, type MarketStatus, lhbIc, startLhbDownload, type OrthoResult } from "../../api";
import { runMiningJob } from "../../researchTask";

export function useLhb({ onError }: { onError: (msg: string) => void }) {
  const queryClient = useQueryClient();
  const statusQuery = useQuery({
    queryKey: ["market-status"],
    queryFn: getMarketStatus,
    refetchInterval: (query) =>
      query.state.data?.task?.status === "running" ? 2000 : false,
  });
  const status = (statusQuery.data ?? null) as MarketStatus | null;

  useEffect(() => {
    if (statusQuery.error) onError((statusQuery.error as Error).message);
  }, [statusQuery.error, onError]);
  const [maxStocks, setMaxStocks] = useState("5000");
  const [start, setStart] = useState("20210701");
  const [busy, setBusy] = useState<"download" | "ic" | null>(null);
  const [result, setResult] = useState<OrthoResult | null>(null);

  const loadStatus = async () => {
    await queryClient.invalidateQueries({ queryKey: ["market-status"] });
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

  const doCancelDownload = async () => {
    if (!status?.task) return;
    try {
      const r = await cancelMarketTask(status.task.id);
      onError(r.message || `下载任务${r.status === "cancelled" ? "已取消" : "取消请求已提交"}`);
      await loadStatus();
    } catch (e) {
      onError((e as Error).message);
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

  return { maxStocks, setMaxStocks, start, setStart, busy, result, loadStatus, doDownload, doCancelDownload, doIc, task, taskRunning, taskPct };
}
