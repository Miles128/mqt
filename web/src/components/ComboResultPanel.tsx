import { type ReactNode } from "react";
import { type ComboResult } from "../api";
import { LineChart } from "./LineChart";

function percent(value: number | null | undefined, digits = 1): string {
  return value == null ? "—" : `${(value * 100).toFixed(digits)}%`;
}

export function unwrapCombo(result: ComboResult): ComboResult {
  return result.out_of_sample ?? result;
}

export function ComboResultPanel({
  result,
  title,
  extra,
}: {
  result: ComboResult;
  title?: string;
  extra?: ReactNode;
}) {
  const view = unwrapCombo(result);
  const weights = view.weights ?? result.weights ?? {};
  const topK = view.top_k ?? result.top_k ?? 0;
  const usage = view.factor_usage ?? result.factor_usage;
  const lastIc = view.last_window_ic ?? result.last_window_ic;
  const indexLabel = result.benchmark_kind === "total_return" ? "沪深300全收益" : "沪深300价格指数";
  const staleDropped = result.stale_dropped ?? [];
  const oosNote = result.out_of_sample && result.train_months != null ? ` · 训练 ${result.train_months} 期 / 样本外` : "";

  return (
    <>
      <div className="metric-strip">
        <div className="metric">
          <div className="metric-label">组合年化</div>
          <div className={`metric-value ${(view.metrics.annual_return ?? 0) >= 0 ? "up" : "down"}`}>
            {percent(view.metrics.annual_return, 1)}
          </div>
        </div>
        <div className="metric">
          <div className="metric-label">超额年化（对池）</div>
          <div className={`metric-value ${(view.metrics.excess_annual ?? 0) >= 0 ? "up" : "down"}`}>
            {percent(view.metrics.excess_annual, 1)}
          </div>
        </div>
        {view.metrics.excess_vs_index != null && (
          <div className="metric">
            <div className="metric-label">超额年化（{indexLabel}）</div>
            <div className={`metric-value ${view.metrics.excess_vs_index >= 0 ? "up" : "down"}`}>
              {percent(view.metrics.excess_vs_index, 1)}
            </div>
          </div>
        )}
        <div className="metric">
          <div className="metric-label">最大回撤</div>
          <div className={`metric-value ${(view.metrics.max_drawdown ?? 0) <= 0 ? "down" : ""}`}>
            {percent(view.metrics.max_drawdown, 1)}
          </div>
        </div>
        <div className="metric">
          <div className="metric-label">夏普（月频）</div>
          <div className="metric-value">{view.metrics.sharpe?.toFixed(2) ?? "—"}</div>
        </div>
        <div className="metric">
          <div className="metric-label">月胜率 / 跑赢基准</div>
          <div className="metric-value">
            {percent(view.metrics.win_rate, 0)} / {percent(view.metrics.beat_ratio, 0)}
          </div>
        </div>
        <div className="metric">
          <div className="metric-label">平均月换手</div>
          <div className="metric-value">{percent(view.metrics.avg_turnover, 0)}</div>
        </div>
      </div>
      {view.metrics.index_coverage != null && view.metrics.index_coverage < 1 && (
        <div className="muted small">指数覆盖不足（{(view.metrics.index_coverage * 100).toFixed(0)}%），暂不计算指数年化超额。</div>
      )}
      {extra}
      <LineChart
        title={`${title ?? "月度调仓组合净值"}（${topK ? `Top${topK} · ` : ""}${view.months} 期${oosNote}）`}
        series={[
          { name: "组合", data: view.equity, color: "#3b9eff" },
          { name: "全市场等权", data: view.benchmark_equity, color: "#c9a227" },
        ]}
      />
      {Object.keys(weights).length > 0 && (
        <div className="chart-card">
          <div className="chart-card-title">ICIR 权重（负值 = 反向因子）</div>
          <div className="quantile-bars">
            {Object.entries(weights)
              .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
              .map(([key, weight]) => (
                <div key={key} className="quantile-row">
                  <span className="quantile-label">{key}</span>
                  <div className="quantile-track">
                    <div
                      className={`quantile-fill${weight >= 0 ? " up-bg" : " down-bg"}`}
                      style={{ width: `${Math.min(Math.abs(weight) * 300, 100)}%` }}
                    />
                  </div>
                  <span className={`num ${weight >= 0 ? "up" : "down"}`}>{weight.toFixed(3)}</span>
                </div>
              ))}
          </div>
        </div>
      )}
      {staleDropped.length > 0 && (
        <div className="muted small">近期门禁已剔除：{staleDropped.join(" · ")}</div>
      )}
      {lastIc && Object.keys(lastIc).length > 0 && (
        <div className="chart-card">
          <div className="chart-card-title">末窗滚动 IC（近期是否仍有效）</div>
          <div className="quantile-bars">
            {Object.entries(lastIc)
              .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
              .map(([key, ic]) => (
                <div key={key} className="quantile-row">
                  <span className="quantile-label">{key}</span>
                  <div className="quantile-track">
                    <div
                      className={`quantile-fill${ic >= 0 ? " up-bg" : " down-bg"}`}
                      style={{ width: `${Math.min(Math.abs(ic) * 500, 100)}%` }}
                    />
                  </div>
                  <span className={`num ${ic >= 0 ? "up" : "down"}`}>{ic.toFixed(3)}</span>
                </div>
              ))}
          </div>
        </div>
      )}
      {usage && Object.keys(usage).length > 0 && (
        <div className="chart-card">
          <div className="chart-card-title">因子启用占比（择时）</div>
          <div className="quantile-bars">
            {Object.entries(usage)
              .sort((a, b) => b[1] - a[1])
              .map(([key, share]) => (
                <div key={key} className="quantile-row">
                  <span className="quantile-label">{key}</span>
                  <div className="quantile-track">
                    <div className="quantile-fill accent-bg" style={{ width: `${Math.min(share * 100, 100)}%` }} />
                  </div>
                  <span className="num">{(share * 100).toFixed(0)}%</span>
                </div>
              ))}
          </div>
        </div>
      )}
      <div className="chart-card">
        <div className="chart-card-title">月度明细</div>
        <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>月份</th>
                {view.monthly.some((m) => m.regime) && <th>状态</th>}
                <th className="num">组合收益</th>
                <th className="num">基准</th>
                <th className="num">换手</th>
                <th>持仓 / 因子</th>
              </tr>
            </thead>
            <tbody>
              {view.monthly.map((m) => (
                <tr key={m.date}>
                  <td>{m.date}</td>
                  {view.monthly.some((row) => row.regime) && <td>{m.regime ?? ""}</td>}
                  <td className={`num ${m.combo >= 0 ? "up" : "down"}`}>{(m.combo * 100).toFixed(2)}%</td>
                  <td className={`num ${m.benchmark >= 0 ? "up" : "down"}`}>{(m.benchmark * 100).toFixed(2)}%</td>
                  <td className="num">{(m.turnover * 100).toFixed(0)}%</td>
                  <td className="expr-line">
                    {(m.active_factors && m.active_factors.length > 0 ? m.active_factors : m.top).join(" · ")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
