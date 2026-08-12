import { useState } from "react";
import type { SymbolStatus } from "../api";

interface Props {
  symbols: SymbolStatus[];
  current: string;
  onSelect: (symbol: string) => void;
  onAdd: (symbol: string) => Promise<void>;
  onRefreshAll: () => Promise<void>;
  refreshing: boolean;
}

export function Sidebar({ symbols, current, onSelect, onAdd, onRefreshAll, refreshing }: Props) {
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    const sym = input.trim();
    if (!sym || busy) return;
    setBusy(true);
    try {
      await onAdd(sym);
      setInput("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <aside className="sidebar">
      <div className="sidebar-head">
        <span className="sidebar-title">数据仓库</span>
        <button className="btn btn-ghost" disabled={refreshing} onClick={() => void onRefreshAll()}>
          {refreshing ? "…" : "刷新"}
        </button>
      </div>
      <div className="sidebar-add">
        <input
          value={input}
          placeholder="添加标的，如 600519"
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && void submit()}
        />
        <button className="btn" disabled={busy} onClick={() => void submit()}>
          +
        </button>
      </div>
      <ul className="symbol-list">
        {symbols.map((s) => (
          <li
            key={s.symbol}
            className={`symbol-item${s.symbol === current ? " active" : ""}`}
            onClick={() => onSelect(s.symbol)}
          >
            <span className="symbol-code">{s.symbol}</span>
            <span className="symbol-meta">
              {s.bar_count.toLocaleString()} 根 · 至 {s.last_date}
            </span>
          </li>
        ))}
        {symbols.length === 0 && <li className="symbol-empty">仓库为空，添加标的后自动下载全量日线</li>}
      </ul>
    </aside>
  );
}
