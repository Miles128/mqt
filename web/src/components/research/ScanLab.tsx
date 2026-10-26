import { useState } from "react";

import { DiscoveryTab } from "./DiscoveryTab";
import { MiningTab } from "./MiningTab";

type Mode = "market" | "single";

export function ScanLab({
  current,
  factors,
  onError,
  onFactorAdded,
}: {
  current: string;
  factors: { key: string; name?: string }[];
  onError: (msg: string) => void;
  onFactorAdded: () => Promise<void>;
}) {
  const [mode, setMode] = useState<Mode>("market");
  return (
    <div className="lab">
      <div className="lab-switch" role="tablist" aria-label="扫描范围">
        <button
          role="tab"
          aria-selected={mode === "market"}
          className={`lab-option${mode === "market" ? " active" : ""}`}
          onClick={() => setMode("market")}
        >
          <b>全市场扫描</b>
          <span>一次评估几十个指标，找出长期有效的信号。第一次用选这个。</span>
        </button>
        <button
          role="tab"
          aria-selected={mode === "single"}
          className={`lab-option${mode === "single" ? " active" : ""}`}
          onClick={() => setMode("single")}
        >
          <b>单只股票试算</b>
          <span>只看当前股票，快速试几组参数，几秒出结果。</span>
        </button>
      </div>
      {mode === "market" ? (
        <MiningTab onError={onError} />
      ) : (
        <DiscoveryTab
          current={current}
          factors={factors}
          onError={onError}
          onFactorAdded={onFactorAdded}
        />
      )}
    </div>
  );
}
