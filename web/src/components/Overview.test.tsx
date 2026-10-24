import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { getResearchOverview, type ResearchOverview } from "../api";
import { Overview } from "./Overview";

vi.mock("../api", () => ({ getResearchOverview: vi.fn() }));
vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);

let root: Root | undefined;

afterEach(() => {
  if (root) act(() => root?.unmount());
  root = undefined;
  vi.clearAllMocks();
});

async function mount(node: ReactNode) {
  const container = document.createElement("div");
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  root = createRoot(container);
  await act(async () => {
    root?.render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
    await Promise.resolve();
  });
  return container;
}

const overview = {
  generated_at: "2026-10-23T12:00:00",
  snapshot_label: "固定样本复算 · 2026-10-08",
  latest_factor_task_at: "2026-09-22T00:21:00",
  data: { bars: 11783521, symbols: 5570, first_date: "2014-01-02", last_date: "2026-09-11", benchmark_last_date: "2026-09-18", benchmark_symbol: "H00300" },
  regime: { label: "bear", label_cn: "熊市", distance: -0.028, close: 6768, ma200: 6964, as_of: "2026-09-18", spark: [] },
  verdict: { label: "研究态", score: 58, headline: "信号有效，但容量与回撤不允许实盘", subline: "继续研究，不投入真实资金。", tone: "warn" },
  headline_metrics: { annual_return: 0.188, excess_annual: 0.0316, excess_vs_index: 0.1619, max_drawdown: -0.4253, capacity_excess: -0.0885 },
  factors: [{ factor: "turnover", name: "成交额均值", group: "量价", category: "流动性", direction: "反向", ic_mean: -0.1012, ic_ir: -0.75, ic_positive_ratio: 0.3, recent_ic: -0.1572, strength: 0.1012, stale: false, sign_flip: false }],
  strategies: [{ key: "v7", title: "v7 固定样本复算", note: "固定 5000 只 · 100 万规模", kind: "combo", months: 72, status: "validated", status_label: "可复现", out_of_sample: false, equity: [], benchmark_equity: [], metrics: { annual_return: 0.188, excess_annual: 0.0316, max_drawdown: -0.4253 } }],
  models: [{ key: "lstm", name: "LSTM 滚动预测", kind: "lstm", note: "20 期测试", test_ic: 0.0782, baseline_ic: 0.044, beats_baseline: true }],
  capacity: [{ key: "100000000", label: "1 亿", excess_annual: -0.0885, annual_return: 0.01, max_drawdown: -0.46 }],
  insights: [{ key: "factor", title: "因子层仍有信号", body: "流动性、Amihud 方向稳定。", tone: "good" }],
  pipeline: [{ key: "data", label: "数据更新", detail: "截止 2026-09-11", status: "done" }],
  logs: [{ id: 1, kind: "cross_ic", kind_label: "因子挖掘", status: "success", summary: "完成截面 IC 检验", started_at: "2026-09-22T00:21:00" }],
  risks: [{ key: "capacity", title: "容量", detail: "1 亿规模超额为负。", level: "high" }],
} as unknown as ResearchOverview;

describe("AI 研究简报", () => {
  it("展示结论、信号与容量边界", async () => {
    vi.mocked(getResearchOverview).mockResolvedValue(overview);
    const container = await mount(<Overview onError={vi.fn()} />);
    await vi.waitFor(() => {
      expect(container.textContent).toContain("信号有效，但容量与回撤不允许实盘");
    });
    expect(container.textContent).toContain("成交额均值");
    expect(container.textContent).toContain("-8.8%");
    expect(container.textContent).toContain("1 亿");
  });

  it("接口失败时给出可重试的空状态", async () => {
    const onError = vi.fn();
    vi.mocked(getResearchOverview).mockRejectedValue(new Error("研究库不可读"));
    const container = await mount(<Overview onError={onError} />);
    await vi.waitFor(() => {
      expect(onError).toHaveBeenCalledWith("研究库不可读");
    });
    expect(container.textContent).toContain("研究结果暂不可读");
    expect(container.textContent).toContain("重新读取");
  });
});
