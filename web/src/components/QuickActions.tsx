import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  comboBacktest,
  crossIc,
  getMarketStatus,
  refreshUniverse,
  regimeCombo,
  startMarketDownload,
  timingCombo,
} from "../api";
import { pollMiningTask } from "../researchTask";

const sleep = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

export function QuickActions({ onError }: { onError: (msg: string) => void }) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<"data" | "analysis" | null>(null);
  const [progress, setProgress] = useState("");

  const invalidateData = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["warehouse-status"] }),
      queryClient.invalidateQueries({ queryKey: ["bars"] }),
      queryClient.invalidateQueries({ queryKey: ["market-status"] }),
    ]);
  };

  const updateData = async () => {
    setBusy("data");
    setProgress("");
    try {
      setProgress("刷新股票池…");
      await refreshUniverse("A");
      setProgress("下载增量行情…");
      const started = await startMarketDownload(6, "update", "A");
      const taskId = started.task?.id;
      for (let i = 0; i < 600; i += 1) {
        const status = await getMarketStatus();
        const task = status.task;
        if (!task || (taskId != null && task.id !== taskId)) break;
        const pct = task.total > 0 ? Math.round((task.done / task.total) * 100) : 0;
        setProgress(`${pct}%（${task.done}/${task.total}）`);
        if (task.status !== "running") {
          if (task.status === "failed") throw new Error(task.message || "行情更新失败");
          break;
        }
        await sleep(3000);
      }
      await invalidateData();
      onError("市场数据已更新");
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
      setProgress("");
    }
  };

  const refreshAnalysis = async () => {
    setBusy("analysis");
    setProgress("");
    const pending = (label: string) => setProgress(label);
    const runStage = async (label: string, submit: () => Promise<{ task_id: number }>) => {
      pending(label);
      const { task_id } = await submit();
      const task = await pollMiningTask(task_id, onError, undefined, (info) => {
        setProgress(`${label}${info.message ? ` · ${info.message}` : ""}`);
      });
      if (task.status !== "done") throw new Error(task.message || `${label}失败`);
    };
    const common = { freq: "M" as const, max_stocks: 5000, start: "20140101" };
    try {
      await runStage("1/4 截面 IC", () =>
        crossIc({ ...common, horizon: 20, min_abs_ic: 0.02, recent_periods: 12 }),
      );
      await runStage("2/4 IC 组合", () =>
        comboBacktest({
          ...common,
          horizon: 20,
          top_n_factors: 10,
          top_k: 20,
          train_frac: 0.6,
          account_size: 1_000_000,
          fundamental_cols: ["total_mv"],
        }),
      );
      await runStage("3/4 三态 Regime", () =>
        regimeCombo({
          ...common,
          horizon: 20,
          three_state: true,
          top_k: 30,
          train_frac: 0.6,
          account_size: 1_000_000,
        }),
      );
      await runStage("4/4 因子择时", () =>
        timingCombo({
          ...common,
          top_k: 20,
          train_frac: 0.6,
          account_size: 1_000_000,
          hold_months: 1,
        }),
      );
      await queryClient.invalidateQueries({ queryKey: ["research-overview"] });
      await queryClient.invalidateQueries({ queryKey: ["factors"] });
      onError("研究链已完成，首页已刷新");
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
      setProgress("");
    }
  };

  return (
    <div className="quick-actions">
      <button className="btn btn-ghost" disabled={busy !== null} onClick={() => void updateData()}>
        {busy === "data" ? `更新中 ${progress}` : "更新市场数据"}
      </button>
      <button className="btn btn-solid" disabled={busy !== null} onClick={() => void refreshAnalysis()}>
        {busy === "analysis" ? `分析中 ${progress}` : "重新分析"}
      </button>
    </div>
  );
}
