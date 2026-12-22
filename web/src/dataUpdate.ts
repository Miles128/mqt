import {
  refreshUniverse,
  startFinancialDownload,
  startLhbDownload,
  startMarketDownload,
  startValuationDownload,
} from "./api";
import { pollMarketTask } from "./marketTask";

type Progress = (message: string) => void;

async function runDownloadTask(
  label: string,
  start: () => Promise<{ task?: { id: number } | null }>,
  onProgress: Progress,
): Promise<void> {
  onProgress(`${label}…`);
  const started = await start();
  const taskId = started.task?.id;
  if (taskId == null) return;
  const task = await pollMarketTask(taskId, (t) => {
    const pct = t.total > 0 ? Math.round((t.done / t.total) * 100) : 0;
    onProgress(`${label} ${pct}%（${t.done}/${t.total}）`);
  });
  if (task.status === "failed") throw new Error(task.message || `${label}失败`);
}

/** 一键每日更新（A 股）：股票池 → 日线增量 → 龙虎榜 → 估值。 */
export async function updateDailyData(onProgress: Progress): Promise<void> {
  onProgress("刷新股票池…");
  await refreshUniverse("A");
  await runDownloadTask("增量行情", () => startMarketDownload(6, "update", "A"), onProgress);
  const since = new Date(Date.now() - 120 * 86400_000);
  const start = `${since.getFullYear()}${String(since.getMonth() + 1).padStart(2, "0")}${String(since.getDate()).padStart(2, "0")}`;
  await runDownloadTask("龙虎榜", () => startLhbDownload(2, start), onProgress);
  await runDownloadTask("估值", () => startValuationDownload(6), onProgress);
}

export async function refreshMarketUniverse(
  market: "A" | "HK",
  onProgress: Progress,
): Promise<string> {
  const label = market === "HK" ? "港股" : "A 股";
  onProgress(`刷新${label}股票池…`);
  const r = await refreshUniverse(market);
  const extra = r.delisted.length > 0 ? `，疑似退市 ${r.delisted.length} 只` : "";
  return `${label}股票池刷新完成：共 ${r.total} 只（新增 ${r.added}，改名 ${r.renamed}${extra}）`;
}

export async function downloadMarketData(
  mode: "missing" | "update",
  market: "A" | "HK",
  onProgress: Progress,
): Promise<string> {
  const label = market === "HK" ? "港股" : "A 股";
  const taskLabel = mode === "update" ? `${label}增量行情` : `${label}日线下载`;
  await runDownloadTask(taskLabel, () => startMarketDownload(6, mode, market), onProgress);
  return `${taskLabel}完成`;
}

export async function downloadFinancialData(onProgress: Progress): Promise<string> {
  await runDownloadTask("全市场财务", () => startFinancialDownload(6, "20140101"), onProgress);
  return "全市场财务下载完成";
}
