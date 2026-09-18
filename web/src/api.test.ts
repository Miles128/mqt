import { afterEach, describe, expect, it, vi } from "vitest";

import { getBars } from "./api";

afterEach(() => {
  vi.restoreAllMocks();
});

function mockFetch(impl: (url: string, init?: RequestInit) => Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(impl as unknown as typeof fetch));
}

describe("api.request", () => {
  it("成功时返回 JSON", async () => {
    mockFetch(async () => new Response(JSON.stringify({ symbol: "600519", count: 1, bars: [] }), { status: 200 }));
    const r = await getBars("600519");
    expect(r.symbol).toBe("600519");
  });

  it("非 2xx 时抛出后端 detail", async () => {
    mockFetch(async () => new Response(JSON.stringify({ detail: "无该标的" }), { status: 404 }));
    await expect(getBars("X")).rejects.toThrow("无该标的");
  });

  it("非 2xx 且无 detail 时回退 HTTP 状态码", async () => {
    mockFetch(async () => new Response("oops", { status: 500 }));
    await expect(getBars("X")).rejects.toThrow("HTTP 500");
  });

  it("symbol 做 URL 编码", async () => {
    const spy = vi.fn(
      async (_url: string, _init?: RequestInit) =>
        new Response(JSON.stringify({ symbol: "a", count: 0, bars: [] }), { status: 200 }),
    );
    vi.stubGlobal("fetch", spy);
    await getBars("a b");
    expect(String(spy.mock.calls[0][0])).toContain("symbol=a%20b");
  });
});
