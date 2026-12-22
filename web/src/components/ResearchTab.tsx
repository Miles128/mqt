import { useState } from "react";

import { type FactorInfo, type MlModelInfo } from "../api";
import { FactorLib } from "./CustomStrategies";
import { DeepTab } from "./research/DeepTab";
import { FactorIcTab } from "./research/FactorIcTab";
import { DiscoveryTab } from "./research/DiscoveryTab";
import { LearnedFactorsPanel } from "./research/LearnedFactorsPanel";
import { LhbTab } from "./research/LhbTab";
import { MetronPanel } from "./research/MetronPanel";
import { MiningTab } from "./research/MiningTab";
import { MlModelsPanel } from "./research/MlModelsPanel";
import { MlTab } from "./research/MlTab";
import { RefineTab } from "./research/RefineTab";
import { RotationTab } from "./research/RotationTab";
import { TimingTab } from "./research/TimingTab";

type LabKey = "factors" | "timing" | "models" | "rotation";

const TABS: { key: LabKey; label: string; desc: string }[] = [
  {
    key: "factors",
    label: "因子有效性排行",
    desc: "扫描 75 个选股指标，找出长期有效且近期未失效的信号，并支持一键净化去重",
  },
  {
    key: "timing",
    label: "大盘择时与组合回测",
    desc: "检验结合大盘牛熊状态动态切换选股因子的历史超额与最大回撤",
  },
  {
    key: "models",
    label: "模型与验证",
    desc: "训练机器学习 / 深度学习预测模型、管理学习因子，检验龙虎榜席位与 Metron 外部模型选择",
  },
  {
    key: "rotation",
    label: "行业板块轮动",
    desc: "查看各行业板块动量、相对沪深 300 强度与反转排名，并刷新板块行情数据",
  },
];

export function ResearchTab({
  current,
  factors,
  running,
  models,
  onError,
  onRunMl,
  onReloadFactors,
  onDeleteModel,
}: {
  current: string;
  factors: FactorInfo[];
  running: boolean;
  models: MlModelInfo[];
  onError: (msg: string) => void;
  onRunMl: (kind: string, params: Record<string, number | boolean | string>) => void;
  onReloadFactors: () => Promise<void>;
  onDeleteModel: (id: number) => Promise<void>;
}) {
  const [lab, setLab] = useState<LabKey>("factors");

  return (
    <div className="subtab-root research-page">
      <nav className="clean-lab-nav" aria-label="因子实验室功能">
        {TABS.map((t) => (
          <button
            key={t.key}
            className={`clean-lab-tab${lab === t.key ? " active" : ""}`}
            onClick={() => setLab(t.key)}
            aria-current={lab === t.key ? "page" : undefined}
          >
            <b>{t.label}</b>
          </button>
        ))}
      </nav>
      <p className="clean-lab-desc">{TABS.find((t) => t.key === lab)?.desc}</p>

      <div className="lab-body">
        {lab === "factors" && (
          <div className="subtab-scroll">
            <MiningTab onError={onError} />
            <details className="advanced-block">
              <summary>因子库管理（{factors.length} 个因子 · 新建 / 预览 / 删除）</summary>
              <FactorLib factors={factors} current={current} onChange={onReloadFactors} onError={onError} />
            </details>
            <details className="advanced-block">
              <summary>进阶工具：单股因子发现 · 假信号净化 · 单因子检验（当前标的 {current}）</summary>
              <DiscoveryTab
                current={current}
                factors={factors}
                onError={onError}
                onFactorAdded={onReloadFactors}
              />
              <RefineTab onError={onError} />
              <FactorIcTab current={current} onError={onError} />
            </details>
          </div>
        )}

        {lab === "timing" && <TimingTab onError={onError} />}

        {lab === "rotation" && <RotationTab onError={onError} />}

        {lab === "models" && (
          <div className="subtab-scroll">
            <MlTab
              current={current}
              running={running}
              onError={onError}
              onTrain={(modelId) => onRunMl("ml", { model_id: modelId, entry_pct: 60, exit_pct: 40 })}
            />
            <MlModelsPanel
              models={models}
              running={running}
              onRun={onRunMl}
              onDelete={onDeleteModel}
              onError={onError}
            />
            <LearnedFactorsPanel onError={onError} />
            <details className="advanced-block">
              <summary>进阶实验：训练跨股票 LSTM 深度学习因子（耗时长）</summary>
              <DeepTab onError={onError} />
            </details>
            <details className="advanced-block">
              <summary>事件信号：东财龙虎榜席位净买入因子检验</summary>
              <LhbTab onError={onError} />
            </details>
            <details className="advanced-block">
              <summary>Metron 稳健性验证（外部模型选择 / 闭环，需要本地 Metron 环境）</summary>
              <MetronPanel onError={onError} />
            </details>
          </div>
        )}
      </div>
    </div>
  );
}
