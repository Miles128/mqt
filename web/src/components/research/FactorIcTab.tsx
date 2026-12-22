import { LineChart } from "../LineChart";

import { useFactorIc } from "./useFactorIc";

export function FactorIcTab({ current, onError }: {
  current: string;
  onError: (msg: string) => void;
}) {
  const { expr, setExpr, horizon, setHorizon, report, busy, run, qColors } = useFactorIc({ current, onError });
  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <label className="field">
          <span className="field-label">指标表达式（可用 mom20 / rsi(close,14) / vol20 等）</span>
          <input value={expr} onChange={(e) => setExpr(e.target.value)} placeholder="mom20 / rsi(close,14) / vol20" />
        </label>
        <div className="form-row">
          <label className="field advanced-field">
            <span className="field-label">预测期（日）</span>
            <input type="number" min={1} max={120} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
          </label>
          <button className="btn" disabled={busy || !expr.trim()} onClick={() => void run()}>
            {busy ? "计算中…" : "检查预测力"}
          </button>
        </div>
      </div>
      {report && (
        <>
          <div className="metric-strip">
            <div className="metric">
              <div className="metric-label">平均预测力 (IC)</div>
              <div className={`metric-value ${report.ic_mean >= 0.03 ? "up" : report.ic_mean <= -0.03 ? "down" : ""}`}>
                {report.ic_mean.toFixed(4)}
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">稳定性 (ICIR)</div>
              <div className="metric-value">{report.ic_ir.toFixed(2)}</div>
            </div>
            <div className="metric">
              <div className="metric-label">方向正确占比</div>
              <div className="metric-value">{(report.ic_positive_ratio * 100).toFixed(0)}%</div>
            </div>
            <div className="metric">
              <div className="metric-label">最好与最差组收益差</div>
              <div className={`metric-value ${report.spread_return >= 0 ? "up" : "down"}`}>
                {(report.spread_return * 100).toFixed(2)}%
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">分层是否单调</div>
              <div className="metric-value">{report.monotonic ? "是" : "否"}</div>
            </div>
            <div className="metric">
              <div className="metric-label">|IC|&gt;0.03</div>
              <div className={`metric-value ${Math.abs(report.ic_mean) > 0.03 ? "up" : "down"}`}>
                {Math.abs(report.ic_mean) > 0.03 ? "达标" : "未达"}
              </div>
            </div>
          </div>
          <LineChart title={`IC 滚动曲线（窗口 20）· ${current}`} series={[{ name: "IC", data: report.ic_series, color: "var(--accent)" }]} />
          <div className="chart-card">
            <div className="chart-card-title">分层收益（Q0 最低 → Q4 最高）</div>
            <div className="quantile-bars">
              {report.quantile_returns.map((q) => (
                <div key={q.quantile} className="quantile-row">
                  <span className="quantile-label">Q{q.quantile}</span>
                  <div className="quantile-track">
                    <div
                      className={`quantile-fill${(q.return ?? 0) >= 0 ? " up-bg" : " down-bg"}`}
                      style={{ width: `${Math.min(Math.abs((q.return ?? 0) * 100) * 10, 100)}%` }}
                    />
                  </div>
                  <span className="num" style={{ color: qColors(q.return) }}>
                    {q.return === null ? "--" : `${(q.return * 100).toFixed(2)}%`}
                    <span className="muted">（{q.count}）</span>
                  </span>
                </div>
              ))}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
