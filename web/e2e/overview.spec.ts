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
  market_judgment: {
    stance: "defend",
    stance_label: "防守控仓",
    position_range: "10% – 30%",
    target_position: 0.2,
    headline: "大盘位于年线下方弱势区（低于年线 2.8%），建议防守控仓",
    summary: "沪深300处于 200 日年线下方，建议控制回撤。",
    ret_20d: -0.032,
    ret_60d: -0.068,
    sectors_as_of: "2026-09-18",
    top_sectors: [{ board: "贵金属", momentum_20d: 0.152, rel_strength_20d: 0.184 }],
    weak_sectors: [{ board: "半导体", momentum_20d: -0.121, rel_strength_20d: -0.089 }],
  },
  advice: {
    as_of: "2026-09-18",
    source_label: "因子级择时",
    style_headline: "当前算法偏好：低换手筹码沉淀 + 低波动抗跌 + 缩量回调蓄势",
    style_summary: "综合低换手、低波动的多因子打分。",
    principles: [
      {
        title: "避开放量爆炒，优选筹码沉淀",
        detail: "近期成交温和、换手偏低的股票。",
        factor_name: "成交额均值",
        direction: "越低越好",
      },
    ],
    picks: [
      {
        rank: 1,
        symbol: "000551",
        name: "创元科技",
        score: 95.5,
        weight: 0.125,
        close: 11.37,
        ret_20d: -0.051,
        tags: ["筹码沉淀", "低波动优选"],
        reason: "符合低换手 + 低波动",
      },
    ],
  },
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
    if (path.endsWith("/research/learned-factors")) {
      return route.fulfill({ json: { count: 0, total: 0, limit: 50, offset: 0, factors: [] } });
    }
    if (path.endsWith("/system/doctor")) {
      return route.fulfill({ json: { status: "ok", checked_at: "2026-12-23T00:00:00", findings: [] } });
    }
    if (path.endsWith("/system/schema")) {
      return route.fulfill({ json: { schema_version: 2, stored_version: "2", missing_core_tables: [], tables: 10, db_mb: 1, freelist_pages: 0 } });
    }
    if (path.endsWith("/system/cache")) {
      return route.fulfill({ json: { stats: { fingerprints: 0, rows: 0, blob_mb: 0 }, fingerprints: [] } });
    }
    if (path.endsWith("/system/backups")) {
      return route.fulfill({ json: { items: [] } });
    }
    if (path.endsWith("/system/constituents")) {
      return route.fulfill({ json: { items: [] } });
    }
    return route.fulfill({ json: {} });
  });
}

test("默认进入今日建议并展示大盘判断与因子投资建议", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await expect(page.locator(".shell.is-overview")).toBeVisible();
  await expect(page.getByText("大盘位于年线下方弱势区（低于年线 2.8%），建议防守控仓")).toBeVisible();
  await expect(page.getByText("10% – 30%", { exact: true })).toBeVisible();
  await expect(page.getByText("创元科技")).toBeVisible();
  await page.locator(".ov-more > summary").click();
  await expect(page.getByText("1 亿", { exact: true })).toBeVisible();
});

test("可从顶栏切换到看盘与回测再返回今日建议", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await page.getByRole("button", { name: "看盘与回测", exact: true }).click();
  await expect(page.locator(".shell.has-sidebar")).toBeVisible();
  await page.getByRole("button", { name: "今日建议", exact: true }).click();
  await expect(page.getByText("大盘位于年线下方弱势区（低于年线 2.8%），建议防守控仓")).toBeVisible();
});


test("因子实验室、策略管理与数据系统面板可打开", async ({ page }) => {
  await mockApi(page);
  await page.goto("/");
  await page.getByRole("button", { name: "看盘与回测", exact: true }).click();
  await expect(page.getByText(/管理我的策略/)).toBeVisible();
  await page.getByRole("button", { name: "因子实验室", exact: true }).click();
  await expect(page.getByText("因子有效性排行", { exact: true })).toBeVisible();
  await expect(page.getByText(/因子库管理/)).toBeVisible();
  await page.getByRole("button", { name: "数据与系统", exact: true }).click();
  await expect(page.getByText("数据维护与系统状态", { exact: true })).toBeVisible();
  await expect(page.getByText("行情与数据下载", { exact: true })).toBeVisible();
});
