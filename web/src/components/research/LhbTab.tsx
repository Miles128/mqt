import { OrthoTable } from "./OrthoTable";

import { CancelTaskButton } from "./CancelTaskButton";
import { useLhb } from "./useLhb";

export function LhbTab({ onError }: { onError: (msg: string) => void }) {
  const { maxStocks, setMaxStocks, start, setStart, busy, result, loadStatus, doDownload, doCancelDownload, doIc, task, taskRunning, taskPct } = useLhb({ onError });
  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          龙虎榜信号：统计每月上榜次数和净买入金额，检验大资金动向能不能预测涨跌。
          经验上「净买入多」有时反而是反向信号（散户接盘）。先下载明细，再检查预测力。
        </div>
        <div className="list-head">
          <span className="muted">
            {task && taskRunning && task.kind === "lhb"
              ? `下载中 ${taskPct}%（${task.done}/${task.total}）`
              : "龙虎榜明细入库后可计算月末截面 IC"}
          </span>
          <div className="form-row">
            <button className="btn btn-ghost" disabled={busy !== null} onClick={() => void loadStatus()}>
              刷新任务
            </button>
            <button className="btn btn-ghost" disabled={busy !== null || taskRunning} onClick={() => void doDownload()}>
              {busy === "download" ? "启动中…" : "下载龙虎榜"}
            </button>
            {taskRunning && (
              <button className="btn btn-ghost" onClick={() => void doCancelDownload()}>
                取消下载
              </button>
            )}
          </div>
        </div>
        {task && taskRunning && (
          <div className="progress-track">
            <div className="progress-fill" style={{ width: `${taskPct}%` }} />
          </div>
        )}
        {task && !taskRunning && task.message && <div className="muted small">{task.message}</div>}
        <div className="form-row">
          <label className="field advanced-field">
            <span className="field-label">股票数上限</span>
            <input type="number" min={50} max={5000} value={maxStocks} onChange={(e) => setMaxStocks(e.target.value)} />
          </label>
          <label className="field advanced-field">
            <span className="field-label">起始日期</span>
            <input value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <button className="btn" disabled={busy !== null} onClick={() => void doIc()}>
            {busy === "ic" ? "计算中…" : "检查龙虎榜预测力"}
          </button>
          <CancelTaskButton visible={busy === "ic"} onError={onError} />
        </div>
      </div>
      {result && <OrthoTable result={result} />}
    </div>
  );
}
