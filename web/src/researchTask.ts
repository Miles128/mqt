import { cancelMiningTask, getMiningTask, type MiningTaskInfo } from "./api";

const TERMINAL = new Set(["done", "failed", "cancelled"]);
const POLL_INTERVAL_MS = 2000;
const STREAM_IDLE_MS = 45_000;
const TOTAL_TIMEOUT_MS = 30 * 60 * 1000;

let activeTaskId: number | null = null;

/** 当前（最后启动的）后台挖掘任务 ID，供取消按钮使用。 */
export function activeMiningTask(): number | null {
  return activeTaskId;
}

export async function cancelActiveMiningTask(): Promise<boolean> {
  if (activeTaskId == null) return false;
  await cancelMiningTask(activeTaskId);
  return true;
}

function abortError(): DOMException {
  return new DOMException("Aborted", "AbortError");
}

function throwIfAborted(signal?: AbortSignal): void {
  if (signal?.aborted) throw abortError();
}

function delay(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    const onAbort = () => {
      window.clearTimeout(timer);
      reject(abortError());
    };
    const timer = window.setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    if (signal?.aborted) {
      onAbort();
      return;
    }
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

function parseEvent(chunk: string): MiningTaskInfo | null {
  const data = chunk
    .split("\n")
    .filter((line) => line.startsWith("data:"))
    .map((line) => line.slice(5).trim())
    .join("\n");
  if (!data) return null;
  const payload = JSON.parse(data) as MiningTaskInfo & { detail?: string };
  if (payload.detail && !payload.status) throw new Error(payload.detail);
  return payload;
}

/** 读取 SSE 进度流；连接不可用或中断时返回 null，由调用方回退轮询。 */
async function streamMiningTask(
  taskId: number,
  signal: AbortSignal | undefined,
  onUpdate?: (task: MiningTaskInfo) => void,
): Promise<MiningTaskInfo | null> {
  const controller = new AbortController();
  const linkAbort = () => controller.abort();
  signal?.addEventListener("abort", linkAbort, { once: true });

  let idle = window.setTimeout(() => controller.abort(), STREAM_IDLE_MS);
  let last: MiningTaskInfo | null = null;
  try {
    const resp = await fetch(`/api/v1/research/task/${taskId}/events`, {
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
        const chunk = buffer.slice(0, split);
        buffer = buffer.slice(split + 2);
        split = buffer.indexOf("\n\n");
        const task = parseEvent(chunk);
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
    signal?.removeEventListener("abort", linkAbort);
  }
}

export async function pollMiningTask(
  taskId: number,
  onError: (msg: string) => void,
  signal?: AbortSignal,
  onUpdate?: (task: MiningTaskInfo) => void,
): Promise<MiningTaskInfo> {
  throwIfAborted(signal);
  activeTaskId = taskId;
  try {
    return await watchMiningTask(taskId, onError, signal, onUpdate);
  } finally {
    if (activeTaskId === taskId) activeTaskId = null;
  }
}

async function watchMiningTask(
  taskId: number,
  onError: (msg: string) => void,
  signal?: AbortSignal,
  onUpdate?: (task: MiningTaskInfo) => void,
): Promise<MiningTaskInfo> {
  try {
    const task = await streamMiningTask(taskId, signal, onUpdate);
    if (task && TERMINAL.has(task.status)) return task;
  } catch (error) {
    throwIfAborted(signal);
    if ((error as DOMException)?.name === "AbortError") {
      // 空闲超时 → 回退轮询；调用方主动取消 → 传播。
      if (signal?.aborted) throw abortError();
    }
    // SSE 不可用（代理缓冲/旧后端）不应中断任务，静默回退。
  }

  const deadline = Date.now() + TOTAL_TIMEOUT_MS;
  while (Date.now() < deadline) {
    await delay(POLL_INTERVAL_MS, signal);
    const task = await getMiningTask(taskId);
    onUpdate?.(task);
    if (TERMINAL.has(task.status)) return task;
  }
  onError("挖掘任务超时（30 分钟）");
  return getMiningTask(taskId);
}

export async function runMiningJob<T>(
  start: () => Promise<{ task_id: number }>,
  onError: (msg: string) => void,
  signal?: AbortSignal,
  onUpdate?: (task: MiningTaskInfo) => void,
): Promise<T | null> {
  try {
    throwIfAborted(signal);
    const { task_id } = await start();
    const task = await pollMiningTask(task_id, onError, signal, onUpdate);
    if (task.status === "failed") {
      onError(task.message || "任务失败");
      return null;
    }
    if (task.status === "cancelled") {
      onError(task.message || "任务已取消");
      return null;
    }
    if (!task.result) {
      onError("任务无结果");
      return null;
    }
    return task.result as T;
  } catch (e) {
    if ((e as DOMException).name === "AbortError") return null;
    onError((e as Error).message);
    return null;
  }
}
