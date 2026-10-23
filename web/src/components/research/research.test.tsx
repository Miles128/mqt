import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useFactorIc } from "./useFactorIc";
import { ComboResultPanel } from "../ComboResultPanel";
import { runFactorIc, type ComboResult } from "../../api";

vi.mock("../../api", () => ({ runFactorIc: vi.fn() }));
vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
vi.mock("../LineChart", () => ({ LineChart: () => null }));
let root: Root | undefined;
afterEach(() => { if (root) act(() => root?.unmount()); root = undefined; vi.clearAllMocks(); });

function mount(node: ReactNode) {
  const container = document.createElement("div");
  root = createRoot(container);
  act(() => root?.render(node));
  return container;
}

describe("研究标签状态边界", () => {
  it("使用当前标的提交，失败后恢复可操作状态", async () => {
    let state!: ReturnType<typeof useFactorIc>;
    const onError = vi.fn();
    function Harness({ current }: { current: string }) { state = useFactorIc({ current, onError }); return null; }
    mount(<Harness current="600000" />);
    act(() => root?.render(<Harness current="000001" />));
    vi.mocked(runFactorIc).mockRejectedValue(new Error("数据不足"));
    await act(async () => { await state.run(); });
    expect(runFactorIc).toHaveBeenCalledWith("000001", "mom20", 5);
    expect(onError).toHaveBeenCalledWith("数据不足");
    expect(state.busy).toBe(false);
    expect(state.report).toBeNull();
  });
});


it("短样本组合缺失收益统计时显示空值标记", () => {
  const result: ComboResult = {
    months: 1, metrics: { avg_turnover: 1 }, equity: [], benchmark_equity: [], monthly: [],
  };
  const container = mount(<ComboResultPanel result={result} />);
  expect(container.textContent).toContain("—");
  expect(container.textContent).not.toMatch(/NaN|undefined/);
});


it("缺期指数不显示年化超额，完整全收益指数明确口径", () => {
  const result: ComboResult = {
    months: 2, metrics: { index_coverage: 0.5, excess_vs_index: null },
    equity: [], benchmark_equity: [], monthly: [], benchmark_kind: "total_return",
  };
  const container = mount(<ComboResultPanel result={result} />);
  expect(container.textContent).toContain("指数覆盖不足（50%）");
  expect(container.textContent).not.toContain("超额年化（沪深300全收益）");
  act(() => root?.render(<ComboResultPanel result={{ ...result, metrics: { index_coverage: 1, excess_vs_index: 0.02 } }} />));
  expect(container.textContent).toContain("超额年化（沪深300全收益）");
});
