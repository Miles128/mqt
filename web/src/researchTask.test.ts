import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { pollMiningTask, runMiningJob } from "./researchTask";
import * as api from "./api";

beforeEach(() => {
  // 单测不连网：SSE 连接失败后应静默回退轮询。
  vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("no sse"))));
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const done = (status: "done" | "failed", result?: unknown, message = "") =>
  ({ id: 1, status, result, message }) as unknown as api.MiningTaskInfo;

describe("pollMiningTask", () => {
  it("优先消费 SSE 进度流", async () => {
    const encoder = new TextEncoder();
    const body = [
      `event: task\ndata: {"id":1,"status":"running","done":1}\n\n`,
      `event: task\ndata: {"id":1,"status":"done","result":{"x":1}}\n\n`,
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          new ReadableStream({
            start(controller) {
              for (const chunk of body) controller.enqueue(encoder.encode(chunk));
              controller.close();
            },
          }),
          { status: 200, headers: { "Content-Type": "text/event-stream" } },
        ),
      ),
    );
    const poll = vi.spyOn(api, "getMiningTask");
    const task = await pollMiningTask(1, () => {});
    expect(task.status).toBe("done");
    expect(task.result).toEqual({ x: 1 });
    expect(poll).not.toHaveBeenCalled();
  });

  it("状态 done 时返回任务", async () => {
    vi.spyOn(api, "getMiningTask").mockResolvedValue(done("done", { x: 1 }));
    const task = await pollMiningTask(1, () => {});
    expect(task.status).toBe("done");
  });

  it("收到 abort 时以 AbortError 结束", async () => {
    vi.spyOn(api, "getMiningTask").mockResolvedValue(done("done"));
    const ctrl = new AbortController();
    ctrl.abort();
    await expect(pollMiningTask(1, () => {}, ctrl.signal)).rejects.toThrow("Aborted");
  });
});

describe("runMiningJob", () => {
  it("任务失败时回调错误并返回 null", async () => {
    vi.spyOn(api, "getMiningTask").mockResolvedValue(done("failed", undefined, "面板为空"));
    const errors: string[] = [];
    const out = await runMiningJob<unknown>(
      async () => ({ task_id: 1 }),
      (m) => errors.push(m),
    );
    expect(out).toBeNull();
    expect(errors).toContain("面板为空");
  });

  it("任务无结果时回调错误", async () => {
    vi.spyOn(api, "getMiningTask").mockResolvedValue(done("done", null));
    const errors: string[] = [];
    const out = await runMiningJob<unknown>(
      async () => ({ task_id: 1 }),
      (m) => errors.push(m),
    );
    expect(out).toBeNull();
    expect(errors).toContain("任务无结果");
  });

  it("成功时返回 result", async () => {
    vi.spyOn(api, "getMiningTask").mockResolvedValue(done("done", { ok: true }));
    const out = await runMiningJob<{ ok: boolean }>(
      async () => ({ task_id: 1 }),
      () => {},
    );
    expect(out).toEqual({ ok: true });
  });
});
