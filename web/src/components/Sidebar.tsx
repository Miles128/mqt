import { useMemo, useState } from "react";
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

  const filtered = useMemo(() => {
    const q = input.trim().toLowerCase();
    if (!q) {
      const currentItem = symbols.find((s) => s.symbol === current);
      const head = symbols.slice(0, 80);
      if (currentItem && !head.some((s) => s.symbol === current)) {
        return [currentItem, ...head];
      }
      return head;
    }
    return symbols
      .filter((s) => s.symbol.toLowerCase().includes(q) || (s.name ?? "").toLowerCase().includes(q))
      .slice(0, 80);
  }, [symbols, input, current]);

  const submit = async () => {
    const sym = input.trim();
    if (!sym || busy) return;
    const match = symbols.find((s) => s.symbol === sym || s.name === sym);
    if (match) {
      onSelect(match.symbol);
      return;
    }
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
        <span className="sidebar-title">股票列表（{symbols.length.toLocaleString()}）</span>
        <button
          className="btn btn-ghost"
          disabled={refreshing}
          onClick={() => void onRefreshAll()}
          title="增量更新列表内股票行情"
        >
          {refreshing ? "…" : "更新"}
        </button>
      </div>
      <div className="sidebar-add">
        <input
          value={input}
          placeholder="搜名称或代码，如 茅台 / 600519"
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && void submit()}
        />
        <button className="btn" disabled={busy || !input.trim()} onClick={() => void submit()} title="选择或下载该代码">
          {busy ? "…" : "定位"}
        </button>
      </div>
      <ul className="symbol-list">
        {filtered.map((s) => (
          <li
            key={s.symbol}
            className={`symbol-item${s.symbol === current ? " active" : ""}`}
            onClick={() => onSelect(s.symbol)}
          >
            <div className="symbol-row-top">
              <span className="symbol-name">{s.name || s.symbol}</span>
              <span className="symbol-code">{s.symbol}</span>
            </div>
            <span className="symbol-meta">
              截至 {s.last_date} · {s.bar_count.toLocaleString()} 日
            </span>
          </li>
        ))}
        {symbols.length === 0 && (
          <li className="symbol-empty">仓库为空，输入代码后自动下载日线</li>
        )}
      </ul>
    </aside>
  );
}
