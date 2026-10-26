import type { BacktestResult, MonthlyRow } from "../api";

const pct = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined ? "--" : `${v >= 0 ? "+" : ""}${(v * 100).toFixed(digits)}%`;

export function MetricsStrip({ result, compact = false }: { result: BacktestResult; compact?: boolean }) {
  const m = result.metrics;
  const tiles: { label: string; hint: string; value: string; good?: boolean }[] = [
    { label: "年化收益", hint: "平均每年赚多少", value: pct(m.annual_return), good: (m.annual_return ?? 0) >= 0 },
    { label: "累计收益", hint: "整段时间总共赚多少", value: pct(m.cum_return), good: (m.cum_return ?? 0) >= 0 },
    { label: "最大回撤", hint: "从最高点最多跌多少", value: pct(m.max_drawdown), good: false },
    { label: "夏普", hint: "每承受一点波动，换来多少收益", value: m.sharpe?.toFixed(2) ?? "--", good: (m.sharpe ?? 0) > 1 },
    { label: "索提诺", hint: "只看下跌波动的夏普", value: m.sortino?.toFixed(2) ?? "--", good: (m.sortino ?? 0) > 1 },
    { label: "卡玛", hint: "年化收益 ÷ 最大回撤", value: m.calmar?.toFixed(2) ?? "--", good: (m.calmar ?? 0) > 1 },
    { label: "胜率", hint: "赚钱的交易占比", value: pct(m.win_rate, 1), good: (m.win_rate ?? 0) > 0.5 },
    { label: "盈亏比", hint: "总盈利 ÷ 总亏损", value: m.profit_factor?.toFixed(2) ?? "--", good: (m.profit_factor ?? 0) > 1 },
    { label: "交易数", hint: "一共买卖了多少笔", value: String(m.trades ?? 0) },
  ];
  if (m.excess_annual !== undefined && m.excess_annual !== null) {
    tiles.push({ label: "超额年化", hint: "比基准多赚多少", value: pct(m.excess_annual), good: (m.excess_annual ?? 0) >= 0 });
  }

  const primary = compact ? tiles.slice(0, 4) : tiles;
  const rest = compact ? tiles.slice(4) : [];

  const strip = (rows: typeof tiles) => (
    <div className="metric-strip">
      {rows.map((t) => (
        <div key={t.label} className="metric" title={t.hint}>
          <div className="metric-label">{t.label}</div>
          <div className={`metric-value${t.good === undefined ? "" : t.good ? " up" : " down"}`}>{t.value}</div>
        </div>
      ))}
    </div>
  );

  return (
    <>
      {strip(primary)}
      {rest.length > 0 && (
        <details className="advanced-block metric-more">
          <summary>更多指标（{rest.length}）</summary>
          {strip(rest)}
        </details>
      )}
    </>
  );
}

function cellColor(v: number | null): string {
  if (v === null) return "transparent";
  const alpha = Math.min(Math.abs(v) * 6, 0.65).toFixed(2);
  return v >= 0 ? `rgba(220, 38, 38, ${alpha})` : `rgba(5, 150, 105, ${alpha})`;
}

export function MonthlyHeatmap({ monthly }: { monthly: MonthlyRow[] }) {
  return (
    <div className="chart-card">
      <div className="chart-card-title">月度收益（%）</div>
      <table className="heatmap">
        <thead>
          <tr>
            <th>年</th>
            {Array.from({ length: 12 }, (_, i) => (
              <th key={i}>{i + 1}月</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {monthly.map((row) => (
            <tr key={row.year}>
              <td className="heatmap-year">{row.year}</td>
              {row.months.map((v, i) => (
                <td key={i} className="heatmap-cell" style={{ background: cellColor(v) }}>
                  {v === null ? "" : `${v >= 0 ? "+" : ""}${(v * 100).toFixed(1)}`}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ParamHeatmap({ scan }: { scan: { x_key: string; y_key: string; x: number[]; y: number[]; grid: (number | null)[][] } }) {
  return (
    <div className="chart-card">
      <div className="chart-card-title">参数扫描夏普（{scan.y_key} × {scan.x_key}）</div>
      <table className="heatmap">
        <thead>
          <tr>
            <th>{scan.y_key}\\{scan.x_key}</th>
            {scan.x.map((x) => (
              <th key={x}>{x}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {scan.y.map((y, i) => (
            <tr key={y}>
              <td className="heatmap-year">{y}</td>
              {(scan.grid[i] ?? []).map((v, j) => (
                <td key={j} className="heatmap-cell" style={{ background: cellColor(v == null ? null : v / 8) }}>
                  {v == null ? "" : v.toFixed(2)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function TradesTable({ trades }: { trades: BacktestResult["trades"] }) {
  return (
    <div className="chart-card">
      <div className="chart-card-title">
        交易明细（{trades.length} 笔）
      </div>
      {trades.length === 0 ? (
        <div className="muted small" style={{ padding: 8 }}>
          无交易记录
        </div>
      ) : (
        <div className="table-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>入场</th>
                <th>离场</th>
                <th>方向</th>
                <th className="num">入场价</th>
                <th className="num">离场价</th>
                <th className="num">盈亏</th>
                <th className="num">收益率</th>
                <th className="num">持仓日</th>
              </tr>
            </thead>
            <tbody>
              {trades.map((t, i) => (
                <tr key={i}>
                  <td>{t.entry_date ?? "--"}</td>
                  <td>{t.exit_date ?? "持有中"}</td>
                  <td>{t.direction}</td>
                  <td className="num">{t.entry_price.toFixed(2)}</td>
                  <td className="num">{t.exit_price.toFixed(2)}</td>
                  <td className={`num ${t.pnl >= 0 ? "up" : "down"}`}>
                    {t.pnl >= 0 ? "+" : ""}
                    {t.pnl.toLocaleString("zh-CN", { maximumFractionDigits: 0 })}
                  </td>
                  <td className={`num ${t.return >= 0 ? "up" : "down"}`}>
                    {t.return >= 0 ? "+" : ""}
                    {t.return.toFixed(2)}%
                  </td>
                  <td className="num">{t.duration}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
