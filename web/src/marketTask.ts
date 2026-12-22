import { getMarketStatus, type MarketStatus } from "./api";

type MarketTask = NonNullable<MarketStatus["task"]>;

const TERMINAL = new Set(["done", "failed", "cancelled"]);
const STREAM_IDLE_MS = 45_000;
const POLL_INTERVAL_MS = 2_000;
const TOTAL_TIMEOUT_MS = 30 * 60 * 1000;

const sleep = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

function parseTaskEvent(chunk: string): MarketTask | null {
  const data = chunk
    .split("\n")
    .filter((line) => line.startsWith("data:"))
    .map((line) => line.slice(5).trim())
    .join("\n");
  if (!data) return null;
  const payload = JSON.parse(data) as (MarketTask & { detail?: string }) | { detail?: string };
  if ("detail" in payload && payload.detail) throw new Error(payload.detail);
  return payload as MarketTask;
}

async function streamMarketTask(
  taskId: number,
  onUpdate?: (task: MarketTask) => void,
): Promise<MarketTask | null> {
  const controller = new AbortController();
  let idle = window.setTimeout(() => controller.abort(), STREAM_IDLE_MS);
  let last: MarketTask | null = null;
  try {
    const resp = await fetch(`/api/v1/market/task/${taskId}/events`, {
      headers: { Accept: "text/event-stream" },
      signal: controller.signal,
    });
    if (!resp.ok || !resp.body) return null;
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      window.clearTimeout(idle);
      idle = window.setTimeout(() => controller.abort(), STREAM_IDLE_MS);
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
      let split = buffer.indexOf("\n\n");
      while (split >= 0) {
        const task = parseTaskEvent(buffer.slice(0, split));
        buffer = buffer.slice(split + 2);
        split = buffer.indexOf("\n\n");
        if (!task) continue;
        last = task;
        onUpdate?.(task);
        if (TERMINAL.has(task.status)) {
          await reader.cancel();
          return task;
        }
      }
    }
    return last;
  } finally {
    window.clearTimeout(idle);
  }
}

/** 监听市场下载任务：优先 SSE，断开时自动回退 2 秒轮询。 */
export async function pollMarketTask(
  taskId: number,
  onUpdate?: (task: MarketTask) => void,
): Promise<MarketTask> {
  try {
    const task = await streamMarketTask(taskId, onUpdate);
    if (task && TERMINAL.has(task.status)) return task;
  } catch (error) {
    if ((error as Error)?.message) {
      // SSE 返回业务错误（如任务不存在）直接抛给调用方，网络错误回退轮询。
      if ((error as Error).message.includes("不存在")) throw error;
    }
  }
  const deadline = Date.now() + TOTAL_TIMEOUT_MS;
  while (Date.now() < deadline) {
    const status = await getMarketStatus();
    const task = status.task;
    if (!task) throw new Error("下载任务已结束或不存在");
    if (task.id !== taskId) throw new Error("下载任务已被其他任务替换");
    onUpdate?.(task);
    if (TERMINAL.has(task.status)) return task;
    await sleep(POLL_INTERVAL_MS);
  }
  throw new Error("下载任务超时（30 分钟）");
}
