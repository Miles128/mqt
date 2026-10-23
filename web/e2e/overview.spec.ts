import { expect, test, type Page } from "@playwright/test";

const overview = {
  generated_at: "2026-10-23T12:00:00",
  snapshot_label: "固定样本复算 · 2026-10-08",
  latest_factor_task_at: "2026-09-22T00:21:00",
  data: {
    bars: 11_783_521,
    symbols: 5_570,
    first_date: "2014-01-02",
    last_date: "2026-09-11",
    benchmark_last_date: "2026-09-18",
    benchmark_symbol: "H00300",
  },
  regime: {
    label: "bear",
    label_cn: "熊市",
    distance: -0.028,
    close: 6768,
    ma200: 6964,
    as_of: "2026-09-18",
    spark: [],
  },
  verdict: {
    label: "研究态",
    score: 58,
    headline: "信号有效，但容量与回撤不允许实盘",
    subline: "继续研究，不投入真实资金。",
    tone: "warn",
  },
  headline_metrics: {
    annual_return: 0.188,
    excess_annual: 0.0316,
    excess_vs_index: 0.1619,
    max_drawdown: -0.4253,
    capacity_excess: -0.0885,
  },
  factors: [
    {
      factor: "turnover",
      name: "成交额均值",
      group: "量价",
      category: "流动性",
      direction: "反向",
      ic_mean: -0.1012,
      ic_ir: -0.75,
      ic_positive_ratio: 0.3,
      recent_ic: -0.1572,
      strength: 0.1012,
      stale: false,
      sign_flip: false,
    },
  ],
  strategies: [
    {
      key: "v7",
      title: "v7 固定样本复算",
      note: "固定 5000 只 · 100 万规模",
      kind: "combo",
      months: 72,
      status: "validated",
      status_label: "可复现",
      out_of_sample: false,
      equity: [],
      benchmark_equity: [],
      metrics: { annual_return: 0.188, excess_annual: 0.0316, max_drawdown: -0.4253 },
    },
  ],
  models: [],
  capacity: [
    { key: "100000000", label: "1 亿", excess_annual: -0.0885, annual_return: 0.01, max_drawdown: -0.46 },
  ],
  insights: [{ key: "factor", title: "因子层仍有信号", body: "流动性、Amihud 方向稳定。", tone: "good" }],
  pipeline: [{ key: "data", label: "数据更新", detail: "截止 2026-09-11", status: "done" }],
  logs: [],
  risks: [{ key: "capacity", title: "容量", detail: "1 亿规模超额为负。", level: "high" }],
};

async function mockApi(page: Page) {
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/research/overview")) return route.fulfill({ json: overview });
    if (path.endsWith("/bars/status")) return route.fulfill({ json: { symbols: 0, warehouse: [] } });
    if (path.endsWith("/bars")) {
      return route.fulfill({ json: { symbol: "600519", bars: [], count: 0 } });
    }
    if (path.endsWith("/strategies")) {
      return route.fulfill({ json: { builtin: [], user: [], builtin_count: 0, user_count: 0 } });
    }
    if (path.endsWith("/factors")) {
      return route.fulfill({ json: { factors: [], total: 0, count: 0, limit: 100, offset: 0 } });
    }
    if (path.endsWith("/research/ml-models")) {
      return route.fulfill({ json: { models: [], count: 0, total: 0, limit: 20, offset: 0 } });
    }
    if (path.endsWith("/backtests")) {
      return route.fulfill({ json: { runs: [], total: 0, count: 0, limit: 20, offset: 0 } });
    }
    return route.fulfill({ json: {} });
  });
}

test("默认进入研究简报并展示核心结论", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await expect(page.locator(".shell.is-overview")).toBeVisible();
  await expect(page.getByText("信号有效，但容量与回撤不允许实盘")).toBeVisible();
  await expect(page.getByText("成交额均值")).toBeVisible();
  await expect(page.getByText("1 亿", { exact: true })).toBeVisible();
  await expect(page.getByText("标的 · 本地研究库")).toBeVisible();
});

test("可从侧栏切换到行情页再返回", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await page.getByRole("button", { name: /02\s*行情/ }).click();
  await expect(page.locator(".shell.has-sidebar")).toBeVisible();
  await page.getByRole("button", { name: /01\s*研究简报/ }).click();
  await expect(page.getByText("信号有效，但容量与回撤不允许实盘")).toBeVisible();
});
