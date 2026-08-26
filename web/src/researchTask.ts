import { getMiningTask, type MiningTaskInfo } from "./api";

export async function pollMiningTask(
  taskId: number,
  onError: (msg: string) => void,
  signal?: AbortSignal,
): Promise<MiningTaskInfo> {
  const delay = (ms: number) =>
    new Promise<void>((resolve, reject) => {
      const timer = window.setTimeout(resolve, ms);
      const onAbort = () => {
        window.clearTimeout(timer);
        reject(new DOMException("Aborted", "AbortError"));
      };
      if (signal?.aborted) {
        onAbort();
        return;
      }
      signal?.addEventListener("abort", onAbort, { once: true });
    });

  for (let attempt = 0; attempt < 900; attempt++) {
    await delay(2000);
    const task = await getMiningTask(taskId);
    if (task.status === "done" || task.status === "failed") return task;
  }
  onError("挖掘任务超时（30 分钟）");
  return getMiningTask(taskId);
}

export async function runMiningJob<T>(
  start: () => Promise<{ task_id: number }>,
  onError: (msg: string) => void,
  signal?: AbortSignal,
): Promise<T | null> {
  try {
    const { task_id } = await start();
    const task = await pollMiningTask(task_id, onError, signal);
    if (task.status === "failed") {
      onError(task.message || "任务失败");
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
