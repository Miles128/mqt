import { LineChart } from "../LineChart";

import { useMl } from "./useMl";

export function MlTab({ current, running, onError, onTrain }: {
  current: string;
  running: boolean;
  onError: (msg: string) => void;
  onTrain: (modelId: number) => void;
}) {
  const { name, setName, horizon, setHorizon, report, busy, run, maxImportance } = useMl({ current, onError });
  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          特征 = 8 个默认量价因子（shift 1 防前视）；目标 = 未来 {horizon} 日收益；walk-forward 滚动训练（初始 2 年，每 3 月重训）；
          GBM 主模型 + Lasso 线性基准对照
        </div>
        <div className="form-row">
          <label className="field">
            <span className="field-label">模型名</span>
            <input value={name} placeholder={`${current} ML`} onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">预测期（日）</span>
            <input type="number" min={1} max={60} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
          </label>
          <button className="btn" disabled={busy} onClick={() => void run()}>
            {busy ? "训练中（约 1-2 分钟）…" : "训练模型"}
          </button>
        </div>
      </div>
      {report && (
        <>
          <div className="metric-strip">
            <div className="metric">
              <div className="metric-label">GBM 测试 IC</div>
              <div className={`metric-value ${report.test_ic >= 0.03 ? "up" : report.test_ic <= -0.03 ? "down" : ""}`}>
                {report.test_ic.toFixed(4)}
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">Lasso 基准 IC</div>
              <div className="metric-value">{report.lasso_test_ic.toFixed(4)}</div>
            </div>
            <div className="metric">
              <div className="metric-label">ICIR（月度）</div>
              <div className="metric-value">{report.test_ic_ir.toFixed(2)}</div>
            </div>
            <div className="metric">
              <div className="metric-label">超越线性基准</div>
              <div className={`metric-value ${report.beats_baseline ? "up" : "down"}`}>
                {report.beats_baseline ? "是" : "否"}
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">多空价差</div>
              <div className={`metric-value ${report.quantile_spread >= 0 ? "up" : "down"}`}>
                {(report.quantile_spread * 100).toFixed(2)}%
              </div>
            </div>
          </div>
          <div className="chart-card">
            <div className="chart-card-title">特征重要性（随机森林）</div>
            <div className="quantile-bars">
              {report.importance.map((i) => (
                <div key={i.feature} className="quantile-row">
                  <span className="quantile-label">{i.feature}</span>
                  <div className="quantile-track">
                    <div
                      className="quantile-fill accent-bg"
                      style={{ width: `${(i.importance / maxImportance) * 100}%` }}
                    />
                  </div>
                  <span className="num">{i.importance.toFixed(3)}</span>
                </div>
              ))}
            </div>
          </div>
          <LineChart
            title={`预测 vs 实际未来${report.horizon}日收益（测试段）`}
            series={[
              { name: "预测", data: report.predictions, color: "#3b9eff" },
              { name: "实际", data: report.actuals, color: "#c9a227" },
            ]}
          />
          <div className="result-head">
            <span className="muted">model #{report.model_id}</span>
            <button
              className="btn"
              disabled={running || report.model_id == null}
              onClick={() => report.model_id != null && onTrain(report.model_id)}
            >
              用此模型回测（60% / 40% 分位）
            </button>
          </div>
        </>
      )}
    </div>
  );
}
