

import { useRotation } from "./useRotation";

export function RotationTab({ onError }: { onError: (msg: string) => void }) {
  const { horizon, setHorizon, rows, asOf, busy, run, refreshData } = useRotation({ onError });
  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          看哪些行业最近在走强：动量 = 过去 N 日涨幅排名；相对强度 = 比沪深 300 多涨多少。
          强势行业可能延续，也可能反转，只作为线索。
        </div>
        <div className="form-row">
          <label className="field advanced-field">
            <span className="field-label">动量回看期（日）</span>
            <input type="number" min={5} max={120} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
          </label>
          <button className="btn" disabled={busy} onClick={() => void run()}>
            {busy ? "计算中…" : "看行业强弱"}
          </button>
          <button className="btn btn-ghost" disabled={busy} onClick={() => void refreshData()}>
            刷新板块数据（约 30s）
          </button>
        </div>
      </div>
      {rows.length > 0 && (
        <div className="chart-card">
          <div className="chart-card-title">
            行业强弱排名（{rows.length} 个板块 · {asOf ?? ""}）
          </div>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>板块</th>
                  <th className="num">动量</th>
                  <th className="num">相对强度</th>
                  <th className="num">反转</th>
                  <th className="num">收盘</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={r.board} className={i < 5 ? "row-highlight" : undefined}>
                    <td>{i + 1}</td>
                    <td>{r.board}</td>
                    <td className={`num ${r.momentum >= 0 ? "up" : "down"}`}>
                      {(r.momentum * 100).toFixed(1)}%
                    </td>
                    <td className={`num ${r.rel_strength >= 0 ? "up" : "down"}`}>
                      {(r.rel_strength * 100).toFixed(1)}%
                    </td>
                    <td className={`num ${r.reversal >= 0 ? "up" : "down"}`}>
                      {(r.reversal * 100).toFixed(1)}%
                    </td>
                    <td className="num">{r.close.toFixed(2)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
