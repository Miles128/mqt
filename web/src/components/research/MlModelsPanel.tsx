import { useState } from "react";

import { type MlModelInfo } from "../../api";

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
    <details className="advanced-block model-shelf">
      <summary>已保存的模型（{models.length}）</summary>
      {models.length === 0 && (
        <div className="muted small">训练完成后，模型会出现在这里，可以直接回测或删除。</div>
      )}
      {models.map((m) => (
        <div key={m.id} className="history-item">
          <div>
            <span className="history-main">
              {m.name} · {m.symbol}
            </span>
            <span className="history-meta">
              {m.created_at ? m.created_at.slice(0, 16).replace("T", " ") : ""}
              {" · 测试 IC "}
              {typeof m.metrics.test_ic === "number" ? m.metrics.test_ic.toFixed(4) : "--"}
              {" · "}
              {typeof m.metrics.beats_baseline === "boolean"
                ? m.metrics.beats_baseline
                  ? "跑赢基准"
                  : "未跑赢基准"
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
    </details>
  );
}
