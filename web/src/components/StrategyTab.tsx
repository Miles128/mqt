import { useState } from "react";
import {
  type FactorInfo,
  type SavedStrategyInfo,
  type StrategyInfo,
} from "../api";
import { FactorLib, MyStrategies } from "./CustomStrategies";

export function StrategyTab({
  strategies,
  userStrategies,
  factors,
  selectedKind,
  current,
  running,
  onSelect,
  onRun,
  onReloadStrategies,
  onReloadFactors,
  onError,
}: {
  strategies: StrategyInfo[];
  userStrategies: SavedStrategyInfo[];
  factors: FactorInfo[];
  selectedKind: string | null;
  current: string;
  running: boolean;
  onSelect: (kind: string) => void;
  onRun: (kind: string, params: Record<string, number | boolean | string>) => void;
  onReloadStrategies: () => Promise<void>;
  onReloadFactors: () => Promise<void>;
  onError: (msg: string) => void;
}) {
  const [sub, setSub] = useState<"builtin" | "mine" | "factors">("builtin");
  return (
    <div className="subtab-root">
      <nav className="subtabbar">
        <button className={`tab${sub === "builtin" ? " active" : ""}`} onClick={() => setSub("builtin")}>
          现成策略
        </button>
        <button className={`tab${sub === "mine" ? " active" : ""}`} onClick={() => setSub("mine")}>
          我保存的（{userStrategies.length}）
        </button>
        <button className={`tab${sub === "factors" ? " active" : ""}`} onClick={() => setSub("factors")}>
          指标库（{factors.length}）
        </button>
      </nav>
      {sub === "builtin" && (
        <>
          <p className="studio-note">
            点击卡片选择策略，然后到「看盘与回测」调整参数并运行；自定义策略可在「我保存的」直接回测。
          </p>
          <div className="strategy-grid">
          {strategies.map((s) => (
            <button
              key={s.kind}
              className={`strategy-card${s.kind === selectedKind ? " active" : ""}`}
              onClick={() => onSelect(s.kind)}
            >
              <div className="strategy-name">{s.name}</div>
              <div className="strategy-desc">{s.description}</div>
              <div className="strategy-kind">{s.kind}</div>
            </button>
          ))}
          </div>
        </>
      )}
      {sub === "mine" && (
        <MyStrategies
          strategies={userStrategies}
          current={current}
          running={running}
          onRun={onRun}
          onChange={onReloadStrategies}
          onError={onError}
        />
      )}
      {sub === "factors" && (
        <FactorLib factors={factors} current={current} onChange={onReloadFactors} onError={onError} />
      )}
    </div>
  );
}
