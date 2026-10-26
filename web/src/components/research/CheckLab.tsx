import { useState } from "react";

import { FactorIcTab } from "./FactorIcTab";
import { RefineTab } from "./RefineTab";

type Mode = "single" | "batch";

export function CheckLab({ current, onError }: { current: string; onError: (msg: string) => void }) {
  const [mode, setMode] = useState<Mode>("single");
  return (
    <div className="lab">
      <div className="lab-switch" role="tablist" aria-label="体检方式">
        <button
          role="tab"
          aria-selected={mode === "single"}
          className={`lab-option${mode === "single" ? " active" : ""}`}
          onClick={() => setMode("single")}
        >
          <b>查单个指标</b>
          <span>输入一个指标，看看它预测未来涨跌的能力有多强、稳不稳。</span>
        </button>
        <button
          role="tab"
          aria-selected={mode === "batch"}
          className={`lab-option${mode === "batch" ? " active" : ""}`}
          onClick={() => setMode("batch")}
        >
          <b>批量净化</b>
          <span>给全市场扫描结果去掉假信号和重复指标，只留下真正独立的。</span>
        </button>
      </div>
      {mode === "single" ? (
        <FactorIcTab current={current} onError={onError} />
      ) : (
        <RefineTab onError={onError} />
      )}
    </div>
  );
}
