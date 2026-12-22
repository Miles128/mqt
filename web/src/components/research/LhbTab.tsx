import { OrthoTable } from "./OrthoTable";

import { CancelTaskButton } from "./CancelTaskButton";
import { useLhb } from "./useLhb";

export function LhbTab({ onError }: { onError: (msg: string) => void }) {
  const { maxStocks, setMaxStocks, start, setStart, busy, result, doIc } = useLhb({ onError });
  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          龙虎榜信号：统计每月上榜次数和净买入金额，检验大资金动向能不能预测涨跌。
          经验上「净买入多」有时反而是反向信号（散户接盘）。龙虎榜明细下载已并入顶栏「数据与系统」的每日更新。
        </div>
        <div className="form-row">
          <label className="field advanced-field">
            <span className="field-label">股票数上限</span>
            <input type="number" min={50} max={5000} value={maxStocks} onChange={(e) => setMaxStocks(e.target.value)} />
          </label>
          <label className="field advanced-field">
            <span className="field-label">起始日期</span>
            <input value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <button className="btn" disabled={busy} onClick={() => void doIc()}>
            {busy ? "计算中…" : "检查龙虎榜预测力"}
          </button>
          <CancelTaskButton visible={busy} onError={onError} />
        </div>
      </div>
      {result && <OrthoTable result={result} />}
    </div>
  );
}
