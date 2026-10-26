

import { CancelTaskButton } from "./CancelTaskButton";
import { useDeep } from "./useDeep";

export function DeepTab({ onError }: { onError: (msg: string) => void }) {
  const { maxStocks, setMaxStocks, start, setStart, seqLen, setSeqLen, epochs, setEpochs, capWeight, setCapWeight, busy, result, run } = useDeep({ onError });
  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          深度学习模型：看过去 {seqLen} 日的量价走势，预测未来 20 日收益。训练慢、结果波动大，
          只有明显超过表格模型才值得继续用。样本按时间滚动，不会偷看未来。
        </div>
        <div className="form-row">
          <label className="field advanced-field">
            <span className="field-label">股票数</span>
            <input type="number" min={100} max={5000} value={maxStocks} onChange={(e) => setMaxStocks(e.target.value)} />
          </label>
          <label className="field advanced-field">
            <span className="field-label">起始日期</span>
            <input value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label className="field advanced-field">
            <span className="field-label">序列长度</span>
            <input type="number" min={20} max={120} value={seqLen} onChange={(e) => setSeqLen(e.target.value)} />
          </label>
          <label className="field advanced-field">
            <span className="field-label">epochs</span>
            <input type="number" min={3} max={50} value={epochs} onChange={(e) => setEpochs(e.target.value)} />
          </label>
          <label className="field advanced-field">
            <span className="field-label">市值加权</span>
            <input type="checkbox" checked={capWeight} onChange={(e) => setCapWeight(e.target.checked)} />
          </label>
          <button className="btn" disabled={busy} onClick={() => void run()}>
            {busy ? "训练中（数分钟）…" : "训练深度学习模型"}
          </button>
          <CancelTaskButton visible={busy} onError={onError} />
        </div>
      </div>
      {result && (
        <div className="metric-strip">
          <div className="metric">
            <div className="metric-label">测试预测力</div>
            <div className={`metric-value ${result.test_ic >= 0.03 ? "up" : ""}`}>{result.test_ic.toFixed(4)}</div>
          </div>
          {result.test_ic_vw != null && (
            <div className="metric">
              <div className="metric-label">大票加权预测力</div>
              <div className={`metric-value ${result.test_ic_vw >= 0.03 ? "up" : ""}`}>
                {result.test_ic_vw.toFixed(4)}
              </div>
            </div>
          )}
          <div className="metric">
            <div className="metric-label">稳定性</div>
            <div className="metric-value">{result.test_icir.toFixed(2)}</div>
          </div>
          <div className="metric">
            <div className="metric-label">表格模型预测力</div>
            <div className="metric-value">{result.gbm_ic.toFixed(4)}</div>
          </div>
          <div className="metric">
            <div className="metric-label">超过表格模型</div>
            <div className={`metric-value ${result.beats_gbm ? "up" : "down"}`}>{result.beats_gbm ? "是" : "否"}</div>
          </div>
          <div className="metric">
            <div className="metric-label">股票 / 窗口</div>
            <div className="metric-value">
              {result.n_stocks} / {result.n_windows}
            </div>
          </div>
          <div className="metric">
            <div className="metric-label">训练 / 测试月</div>
            <div className="metric-value">
              {result.train_months} / {result.test_months}
            </div>
          </div>
          <div className="metric">
            <div className="metric-label">设备</div>
            <div className="metric-value">{result.device}</div>
          </div>
        </div>
      )}
    </div>
  );
}
