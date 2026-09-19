import { afterEach, describe, expect, it, vi } from "vitest";

import { deleteFactor, getBars, getFactors } from "./api";

afterEach(() => {
  vi.restoreAllMocks();
});

function mockFetch(impl: (url: string, init?: RequestInit) => Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(impl as unknown as typeof fetch));
}

describe("api.request", () => {
  it("204 删除成功不解析空响应", async () => {
    mockFetch(async () => new Response(null, { status: 204 }));
    await expect(deleteFactor(1)).resolves.toBeUndefined();
  });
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


describe("getFactors 分页", () => {
  it("取齐 251 个因子，包括末页用户因子", async () => {
    const all = Array.from({ length: 251 }, (_, i) => ({ key: `factor_${i}` }));
    const urls: string[] = [];
    mockFetch(async (url) => {
      urls.push(url);
      const offset = Number(new URL(url, "http://localhost").searchParams.get("offset"));
      return new Response(JSON.stringify({ total: all.length, factors: all.slice(offset, offset + 100) }));
    });
    const result = await getFactors();
    expect(result.count).toBe(251);
    expect(result.factors).toEqual(all);
    expect(urls).toEqual([0, 100, 200].map(offset => `/api/v1/factors?limit=100&offset=${offset}`));
  });

  it("空列表正常结束", async () => {
    mockFetch(async () => new Response(JSON.stringify({ total: 0, factors: [] })));
    expect(await getFactors()).toEqual({ count: 0, factors: [] });
  });

  it("中间页失败不能静默返回残缺列表", async () => {
    mockFetch(async (url) => url.includes("offset=0")
      ? new Response(JSON.stringify({ total: 2, factors: [{ key: "a" }] }))
      : new Response(JSON.stringify({ detail: "分页失败" }), { status: 500 }));
    await expect(getFactors()).rejects.toThrow("分页失败");
  });

  it("总数未取齐但返回空页时停止并报错", async () => {
    mockFetch(async () => new Response(JSON.stringify({ total: 251, factors: [] })));
    await expect(getFactors()).rejects.toThrow("空页");
  });
});
