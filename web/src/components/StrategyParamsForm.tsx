import type { StrategyInfo, StrategyParam } from "../api";

interface Props {
  strategy: StrategyInfo | null;
  params: Record<string, number | boolean | string>;
  onChange: (key: string, value: number | boolean | string) => void;
}

export function StrategyParamsForm({ strategy, params, onChange }: Props) {
  if (!strategy) {
    return <div className="muted small">从左侧选择策略以编辑参数</div>;
  }
  return (
    <div className="form">
      {strategy.params.map((p: StrategyParam) => (
        <label key={p.key} className="field">
          <span className="field-label">{p.label}</span>
          {p.type === "bool" ? (
            <input
              type="checkbox"
              checked={Boolean(params[p.key])}
              onChange={(e) => onChange(p.key, e.target.checked)}
            />
          ) : p.type === "choice" ? (
            <select
              value={String(params[p.key])}
              onChange={(e) => onChange(p.key, e.target.value)}
            >
              {p.choices.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          ) : (
            <input
              type="number"
              value={String(params[p.key] ?? p.default)}
              min={p.min ?? undefined}
              max={p.max ?? undefined}
              step={p.step}
              onChange={(e) => {
                const v = Number(e.target.value);
                if (!Number.isNaN(v)) onChange(p.key, v);
              }}
            />
          )}
          {p.hint && <span className="field-hint">{p.hint}</span>}
        </label>
      ))}
    </div>
  );
}
