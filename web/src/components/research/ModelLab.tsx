import { useState } from "react";

import { type MlModelInfo } from "../../api";
import { DeepTab } from "./DeepTab";
import { MlModelsPanel } from "./MlModelsPanel";
import { MlTab } from "./MlTab";

type Mode = "gbm" | "lstm";

export function ModelLab({
  current,
  running,
  models,
  onError,
  onRunMl,
  onDeleteModel,
}: {
  current: string;
  running: boolean;
  models: MlModelInfo[];
  onError: (msg: string) => void;
  onRunMl: (kind: string, params: Record<string, number | boolean | string>) => void;
  onDeleteModel: (id: number) => Promise<void>;
}) {
  const [mode, setMode] = useState<Mode>("gbm");
  return (
    <div className="lab">
      <div className="lab-switch" role="tablist" aria-label="模型类型">
        <button
          role="tab"
          aria-selected={mode === "gbm"}
          className={`lab-option${mode === "gbm" ? " active" : ""}`}
          onClick={() => setMode("gbm")}
        >
          <b>表格模型（推荐）</b>
          <span>用 8 个常用指标训练，速度快、容易解释，跑赢线性基准才可信。</span>
        </button>
        <button
          role="tab"
          aria-selected={mode === "lstm"}
          className={`lab-option${mode === "lstm" ? " active" : ""}`}
          onClick={() => setMode("lstm")}
        >
          <b>深度学习（实验）</b>
          <span>让模型看一段时间的量价序列。更慢，必须明显超过表格模型才有价值。</span>
        </button>
      </div>
      {mode === "gbm" ? (
        <MlTab
          current={current}
          running={running}
          onError={onError}
          onTrain={(modelId) => onRunMl("ml", { model_id: modelId, entry_pct: 60, exit_pct: 40 })}
        />
      ) : (
        <DeepTab onError={onError} />
      )}
      <MlModelsPanel
        models={models}
        running={running}
        onRun={onRunMl}
        onDelete={onDeleteModel}
        onError={onError}
      />
    </div>
  );
}
