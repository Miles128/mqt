

import { useDiscovery } from "./useDiscovery";

export function DiscoveryTab({ current, factors, onError, onFactorAdded }: {
  current: string;
  factors: { key: string }[];
  onError: (msg: string) => void;
  onFactorAdded: () => Promise<void>;
}) {
  const { horizon, setHorizon, candidates, busy, run, saveAsFactor } = useDiscovery({ current, factors, onError, onFactorAdded });
  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          只研究当前股票：快速试动量、反转、波动、RSI 等常见指标，按预测力排序（|IC| &gt; 0.03 起算）。
        </div>
        <div className="form-row">
          <label className="field advanced-field">
            <span className="field-label">预测期（日）</span>
            <input type="number" min={1} max={120} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
          </label>
          <button className="btn" disabled={busy} onClick={() => void run()}>
            {busy ? "扫描中…" : "扫描因子"}
          </button>
        </div>
      </div>
      {candidates.length > 0 && (
        <div className="chart-card">
          <div className="chart-card-title">
            候选因子（{candidates.length}）· 按 |IC| 排序
          </div>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>因子</th>
                  <th>表达式</th>
                  <th className="num">IC</th>
                  <th className="num">ICIR</th>
                  <th className="num">多空价差</th>
                  <th>单调</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {candidates.map((c) => (
                  <tr key={c.label}>
                    <td>{c.label}</td>
                    <td className="expr-line">{c.expression}</td>
                    <td className={`num ${c.ic_mean >= 0 ? "up" : "down"}`}>{c.ic_mean.toFixed(4)}</td>
                    <td className="num">{c.ic_ir.toFixed(2)}</td>
                    <td className={`num ${c.spread_return >= 0 ? "up" : "down"}`}>
                      {(c.spread_return * 100).toFixed(2)}%
                    </td>
                    <td>{c.monotonic ? "✓" : "—"}</td>
                    <td>
                      <button className="btn btn-ghost" onClick={() => void saveAsFactor(c)}>
                        存为因子
                      </button>
                    </td>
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
