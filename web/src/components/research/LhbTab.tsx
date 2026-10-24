import { OrthoTable } from "./OrthoTable";

import { CancelTaskButton } from "./CancelTaskButton";
import { useLhb } from "./useLhb";

export function LhbTab({ onError }: { onError: (msg: string) => void }) {
  const { maxStocks, setMaxStocks, start, setStart, busy, result, loadStatus, doDownload, doCancelDownload, doIc, task, taskRunning, taskPct } = useLhb({ onError });
  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          东财龙虎榜月度因子：上榜次数、净买入 log。截面 IC
          验证事件因子；经验上净买入多为反向（散户接盘）。先下载明细再跑 IC。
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
          <label className="field">
            <span className="field-label">股票数上限</span>
            <input type="number" min={50} max={5000} value={maxStocks} onChange={(e) => setMaxStocks(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">起始日期</span>
            <input value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <button className="btn" disabled={busy !== null} onClick={() => void doIc()}>
            {busy === "ic" ? "计算中…" : "龙虎榜截面 IC"}
          </button>
          <CancelTaskButton visible={busy === "ic"} onError={onError} />
        </div>
      </div>
      {result && <OrthoTable result={result} />}
    </div>
  );
}
