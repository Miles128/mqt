import { OrthoTable } from "./OrthoTable";

import { CancelTaskButton } from "./CancelTaskButton";
import { useRefine } from "./useRefine";

export function RefineTab({ onError }: { onError: (msg: string) => void }) {
  const { maxStocks, setMaxStocks, horizon, setHorizon, start, setStart, corr, setCorr, riskKeys, setRiskKeys, requireRecent, setRequireRecent, busy, refine, ortho, doRefine, doOrtho } = useRefine({ onError });
  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          批量净化：先用随机指标估计「运气能有多好」的门槛，再把讲同一件事的重复指标合并，每类只留最稳的一个。
          近 12 期已经失效的会被标出来，避免被长期平均值骗到。
        </div>
        <div className="form-row">
          <label className="field advanced-field">
            <span className="field-label">股票数上限</span>
            <input type="number" min={50} max={5000} value={maxStocks} onChange={(e) => setMaxStocks(e.target.value)} />
          </label>
          <label className="field advanced-field">
            <span className="field-label">预测期（日）</span>
            <input type="number" min={5} max={120} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
          </label>
          <label className="field advanced-field">
            <span className="field-label">起始日期</span>
            <input value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label className="field advanced-field">
            <span className="field-label">相关阈值</span>
            <input type="number" step="0.05" min={0.3} max={0.95} value={corr} onChange={(e) => setCorr(e.target.value)} />
          </label>
          <label className="field advanced-field">
            <span className="field-label">剔除近期失效</span>
            <input type="checkbox" checked={requireRecent} onChange={(e) => setRequireRecent(e.target.checked)} />
          </label>
          <button className="btn" disabled={busy !== null} onClick={() => void doRefine()}>
            {busy === "refine" ? "净化中…" : "开始净化"}
          </button>
          <CancelTaskButton visible={busy !== null} onError={onError} />
        </div>
      </div>

      {refine && (
        <>
          <div className="metric-strip">
            <div className="metric">
              <div className="metric-label">有效门槛</div>
              <div className="metric-value">{refine.calibrated_threshold.toFixed(3)}</div>
            </div>
            <div className="metric">
              <div className="metric-label">运气上限</div>
              <div className="metric-value">{refine.raw_noise_threshold.toFixed(3)}</div>
            </div>
            <div className="metric">
              <div className="metric-label">通过 / 仍有效 / 独立</div>
              <div className="metric-value">
                {refine.passed_count} / {refine.live_count ?? refine.passed_count} / {refine.independent_count}
              </div>
            </div>
            {(refine.stale_count ?? 0) > 0 && (
              <div className="metric">
                <div className="metric-label">近期失效</div>
                <div className="metric-value down">{refine.stale_count}</div>
              </div>
            )}
          </div>
          <div className="chart-card">
            <div className="chart-card-title">独立指标（每类只留最稳的代表）</div>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>代表指标</th>
                    <th className="num">稳定性</th>
                    <th>同类指标</th>
                  </tr>
                </thead>
                <tbody>
                  {refine.clusters.map((c, i) => (
                    <tr key={c.factor} className={i < 5 ? "row-highlight" : undefined}>
                      <td>{i + 1}</td>
                      <td>{c.factor}</td>
                      <td className={`num ${c.icir >= 0 ? "up" : "down"}`}>{c.icir.toFixed(2)}</td>
                      <td className="expr-line">{c.members.join(" · ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          {(refine.stale ?? []).length > 0 && (
            <div className="chart-card">
              <div className="chart-card-title">近期失效（长期看起来有效，最近 12 期已经不行）</div>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>因子</th>
                      <th className="num">全样本 IC</th>
                      <th className="num">近 12 期 IC</th>
                      <th className="num">近端 ICIR</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(refine.stale ?? []).map((r) => (
                      <tr key={r.factor} className="row-warn">
                        <td>{r.factor}</td>
                        <td className={`num ${r.ic_mean >= 0 ? "up" : "down"}`}>{r.ic_mean.toFixed(4)}</td>
                        <td className="num">{r.recent_ic != null ? r.recent_ic.toFixed(4) : "—"}</td>
                        <td className="num">{r.recent_icir != null ? r.recent_icir.toFixed(2) : "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
          <div className="card-form form advanced-field">
            <div className="muted small">
              检查：扣除波动率等常见风险暴露后，指标是否还有独立预测力。
            </div>
            <div className="form-row">
              <label className="field">
                <span className="field-label">要扣除的风险指标</span>
                <input value={riskKeys} onChange={(e) => setRiskKeys(e.target.value)} placeholder="vol20" />
              </label>
              <button className="btn" disabled={busy !== null} onClick={() => void doOrtho()}>
                {busy === "ortho" ? "检查中…" : "检查独立预测力"}
              </button>
            </div>
          </div>
        </>
      )}

      {ortho && <OrthoTable result={ortho} />}
    </div>
  );
}
