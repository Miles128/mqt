import { useState } from "react";
import { type FactorInfo, type MlModelInfo } from "../api";
import { DiscoveryTab, FactorIcTab, MiningTab, MlTab, RotationTab } from "./Research";
import { DeepTab, LhbTab, RefineTab, TimingTab } from "./ResearchAdvanced";

export function ResearchTab({
  current,
  factors,
  running,
  onError,
  onRunMl,
  onReloadMlModels,
  onReloadFactors,
}: {
  current: string;
  factors: FactorInfo[];
  running: boolean;
  onError: (msg: string) => void;
  onRunMl: (kind: string, params: Record<string, number | boolean | string>) => void;
  onReloadMlModels: () => Promise<void>;
  onReloadFactors: () => Promise<void>;
}) {
  const [sub, setSub] = useState<
    "ic" | "discover" | "ml" | "rotation" | "mining" | "refine" | "timing" | "deep" | "lhb"
  >("ic");
  return (
    <div className="subtab-root">
      <nav className="subtabbar">
        <button className={`tab${sub === "ic" ? " active" : ""}`} onClick={() => setSub("ic")}>
          因子 IC
        </button>
        <button className={`tab${sub === "discover" ? " active" : ""}`} onClick={() => setSub("discover")}>
          因子发现
        </button>
        <button className={`tab${sub === "ml" ? " active" : ""}`} onClick={() => setSub("ml")}>
          简易 ML
        </button>
        <button className={`tab${sub === "rotation" ? " active" : ""}`} onClick={() => setSub("rotation")}>
          行业轮动
        </button>
        <button className={`tab${sub === "mining" ? " active" : ""}`} onClick={() => setSub("mining")}>
          全量挖掘
        </button>
        <button className={`tab${sub === "refine" ? " active" : ""}`} onClick={() => setSub("refine")}>
          精炼
        </button>
        <button className={`tab${sub === "timing" ? " active" : ""}`} onClick={() => setSub("timing")}>
          择时
        </button>
        <button className={`tab${sub === "deep" ? " active" : ""}`} onClick={() => setSub("deep")}>
          深度
        </button>
        <button className={`tab${sub === "lhb" ? " active" : ""}`} onClick={() => setSub("lhb")}>
          龙虎榜
        </button>
      </nav>
      {sub === "ic" && <FactorIcTab current={current} onError={onError} />}
      {sub === "discover" && (
        <DiscoveryTab
          current={current}
          factors={factors}
          onError={onError}
          onFactorAdded={async () => {
            await onReloadFactors();
          }}
        />
      )}
      {sub === "ml" && (
        <MlTab
          current={current}
          running={running}
          onError={onError}
          onTrain={(modelId) => {
            onRunMl("ml", { model_id: modelId, entry_pct: 60, exit_pct: 40 });
            onReloadMlModels();
          }}
        />
      )}
      {sub === "rotation" && <RotationTab onError={onError} />}
      {sub === "mining" && <MiningTab onError={onError} />}
      {sub === "refine" && <RefineTab onError={onError} />}
      {sub === "timing" && <TimingTab onError={onError} />}
      {sub === "deep" && <DeepTab onError={onError} />}
      {sub === "lhb" && <LhbTab onError={onError} />}
    </div>
  );
}

export function MlModelsPanel({
  models,
  running,
  onRun,
  onDelete,
  onError,
}: {
  models: MlModelInfo[];
  running: boolean;
  onRun: (kind: string, params: Record<string, number | boolean | string>) => void;
  onDelete: (id: number) => Promise<void>;
  onError: (msg: string) => void;
}) {
  const [deleting, setDeleting] = useState<number | null>(null);
  return (
    <aside className="right-panel">
      <div className="panel-card">
        <div className="panel-card-title">ML 模型（{models.length}）</div>
        {models.length === 0 && <div className="muted small">在「简易 ML」训练模型，walk-forward 无前视预测可直接回测</div>}
        {models.map((m) => (
          <div key={m.id} className="history-item">
            <div>
              <span className="history-main">
                {m.name} · {m.symbol}
              </span>
              <span className="history-meta">
                {m.created_at ? m.created_at.slice(0, 16).replace("T", " ") : ""}
                {" · IC "}
                {typeof m.metrics.test_ic === "number" ? m.metrics.test_ic.toFixed(4) : "--"}
                {" · "}
                {typeof m.metrics.beats_baseline === "boolean"
                  ? m.metrics.beats_baseline
                    ? "超基线"
                    : "未超基线"
                  : ""}
              </span>
            </div>
            <div className="list-item-actions">
              <button
                className="btn btn-ghost"
                disabled={running}
                onClick={() => onRun("ml", { model_id: m.id, entry_pct: 60, exit_pct: 40 })}
              >
                回测
              </button>
              <button
                className="btn btn-ghost"
                disabled={deleting === m.id}
                onClick={async () => {
                  setDeleting(m.id);
                  try {
                    await onDelete(m.id);
                  } catch (e) {
                    onError((e as Error).message);
                  } finally {
                    setDeleting(null);
                  }
                }}
              >
                删除
              </button>
            </div>
          </div>
        ))}
      </div>
    </aside>
  );
}
