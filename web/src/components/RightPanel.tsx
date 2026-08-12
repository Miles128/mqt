import type { Bar, SymbolStatus } from "../api";

interface Props {
  symbol: string;
  status: SymbolStatus | null;
  bars: Bar[];
  mas: number[];
  onToggleMa: (period: number) => void;
  onRefresh: () => Promise<void>;
  onRefreshFundamentals: () => Promise<void>;
  busy: boolean;
  error: string | null;
  fundamentalNote: string | null;
}

export function RightPanel({ symbol, status, bars, mas, onToggleMa, onRefresh, onRefreshFundamentals, busy, error, fundamentalNote }: Props) {
  const last = bars.length > 0 ? bars[bars.length - 1] : null;
  const prev = bars.length > 1 ? bars[bars.length - 2] : null;
  const changePct = last && prev && prev.close > 0 ? ((last.close - prev.close) / prev.close) * 100 : null;

  return (
    <aside className="right-panel">
      <div className="panel-card">
        <div className="panel-card-title">{symbol}</div>
        {last && (
          <div className="quote">
            <span className={`quote-price${changePct !== null && changePct >= 0 ? " up" : " down"}`}>
              {last.close.toFixed(2)}
            </span>
            <span className={changePct !== null && changePct >= 0 ? "up" : "down"}>
              {changePct !== null ? `${changePct >= 0 ? "+" : ""}${changePct.toFixed(2)}%` : "--"}
            </span>
            <span className="muted">
              量 {last.volume >= 1e8 ? (last.volume / 1e8).toFixed(2) + " 亿" : last.volume.toLocaleString()}
            </span>
          </div>
        )}
        <div className="muted small">
          {status
            ? `${status.first_date} ~ ${status.last_date} · ${status.bar_count.toLocaleString()} 根`
            : "仓库无此标的"}
        </div>
        <button className="btn full" disabled={busy} onClick={() => void onRefresh()}>
          {busy ? "下载中…" : "补齐数据"}
        </button>
        {error && <div className="error-box">{error}</div>}
      </div>
      <div className="panel-card">
        <div className="panel-card-title">均线叠加</div>
        {[5, 10, 20, 60].map((p) => (
          <label key={p} className="ma-toggle">
            <input type="checkbox" checked={mas.includes(p)} onChange={() => onToggleMa(p)} />
            <span>MA{p}</span>
          </label>
        ))}
      </div>
      <div className="panel-card">
        <div className="panel-card-title">数据源</div>
        <div className="muted small">
          历史：新浪优先 / 东方财富备（复用 StockResearch 行情降级哲学）
          <br />
          估值/财务：百度股市通 + 新浪财务（公告日对齐防前视）
          <br />
          行业板块：东财一级行业
        </div>
        <button className="btn full" disabled={busy} onClick={() => void onRefreshFundamentals()}>
          {busy ? "下载中…" : "刷新估值 + 财务"}
        </button>
        {fundamentalNote && <div className="preview-line">{fundamentalNote}</div>}
      </div>
    </aside>
  );
}
