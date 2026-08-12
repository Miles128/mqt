import { useMemo, useState } from "react";
import {
  createFactor,
  createStrategy,
  deleteFactor,
  deleteStrategy,
  previewFactor,
  type FactorInfo,
  type SavedStrategyInfo,
} from "../api";

const EXPR_HELP = [
  "可用列：open / high / low / close / volume / amount",
  "基础指标：sma ema rsi macd_line macd_signal bb_upper bb_mid bb_lower atr cross_up cross_down shift rolling_max rolling_min rolling_std pct_change log abs sqrt",
  "进阶算子：ewma zscore winsorize rank_ts rolling_corr rolling_cov ts_skew ts_kurt autocorr max_dd high_pos parkinson_vol garman_klass_vol downside_vol amihud vol_ratio amount_zscore price_volume_corr intraday_range cci adx stoch_k mfi obv_slope vwap_dev",
  "内置因子名可直接使用：mom mom_12_1 mom_ewm mom_vol_adj high_pos reversal reversal_intraday reversal_gap vol parkinson_vol gk_vol downside_vol vol_zscore max_dd amihud vol_ratio amount_zscore price_volume_corr obv_slope vwap_dev intraday_range rsi macd_hist boll_pos cci adx stoch_k mfi ts_skew ts_kurt autocorr rank_mom liquidity amplitude（旧名 mom20/vol20/rsi14 兼容）",
  "参数化模板：表达式用 {N} 占位，参数声明写 N=20, M=60（默认值），策略中可直接用模板名（默认参数）",
  "多语句：用分号分隔，最后一行作为结果：x = sma(close, 20); close > x",
  "多个条件用 and / or / not（或 & | ~），各条件记得加括号：(a > 1) and (b < 2)",
];

function SyntaxHelp() {
  const [open, setOpen] = useState(false);
  return (
    <div className="syntax-help">
      <button className="btn btn-ghost" onClick={() => setOpen(!open)}>
        {open ? "收起" : "展开"}表达式语法参考
      </button>
      {open && (
        <ul>
          {EXPR_HELP.map((h) => (
            <li key={h}>{h}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

/* ── 我的策略 ── */

interface StrategyTabProps {
  strategies: SavedStrategyInfo[];
  current: string;
  running: boolean;
  onRun: (kind: string, params: Record<string, string>) => void;
  onChange: () => Promise<void>;
  onError: (msg: string) => void;
}

export function MyStrategies({ strategies, current, running, onRun, onChange, onError }: StrategyTabProps) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [entry, setEntry] = useState("(close > sma(close, 20)) and (mom20 > 0)");
  const [exit, setExit] = useState("close < sma(close, 20)");
  const [desc, setDesc] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setBusy(true);
    try {
      await createStrategy({ name, entry_expr: entry, exit_expr: exit, description: desc });
      setName("");
      setDesc("");
      setOpen(false);
      await onChange();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id: number) => {
    await deleteStrategy(id);
    await onChange();
  };

  return (
    <div className="subtab-scroll">
      <SyntaxHelp />
      <div className="list-head">
        <span className="muted">{strategies.length} 个自定义策略</span>
        <button className="btn" onClick={() => setOpen(!open)}>
          {open ? "取消" : "新建策略"}
        </button>
      </div>
      {open && (
        <div className="form card-form">
          <label className="field">
            <span className="field-label">策略名</span>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="如 均线+动量 过滤" />
          </label>
          <label className="field">
            <span className="field-label">入场条件（表达式）</span>
            <textarea rows={2} value={entry} onChange={(e) => setEntry(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">离场条件（表达式）</span>
            <textarea rows={2} value={exit} onChange={(e) => setExit(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">说明</span>
            <input value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="策略逻辑一句话" />
          </label>
          <button className="btn full" disabled={busy || !name.trim() || !entry.trim() || !exit.trim()} onClick={() => void submit()}>
            保存并校验
          </button>
        </div>
      )}
      {strategies.map((s) => (
        <div key={s.id} className="list-item">
          <div className="list-item-main">
            <div className="strategy-name">{s.name}</div>
            <div className="expr-line">入：{s.entry_expr}</div>
            <div className="expr-line">出：{s.exit_expr}</div>
            {s.description && <div className="muted small">{s.description}</div>}
          </div>
          <div className="list-item-actions">
            <button className="btn" disabled={running} onClick={() => onRun("rule", { entry_expr: s.entry_expr, exit_expr: s.exit_expr })}>
              回测 {current}
            </button>
            <button className="btn btn-ghost" onClick={() => void remove(s.id)}>
              删除
            </button>
          </div>
        </div>
      ))}
      {strategies.length === 0 && <div className="muted small">暂无自定义策略，点「新建策略」用表达式定义一个</div>}
    </div>
  );
}

/* ── 因子库 ── */

interface FactorTabProps {
  factors: FactorInfo[];
  current: string;
  onChange: () => Promise<void>;
  onError: (msg: string) => void;
}

export function FactorLib({ factors, current, onChange, onError }: FactorTabProps) {
  const [open, setOpen] = useState(false);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [key, setKey] = useState("");
  const [name, setName] = useState("");
  const [expr, setExpr] = useState("");
  const [desc, setDesc] = useState("");
  const [paramsDecl, setParamsDecl] = useState("");
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<{ expr: string; current: number | null; tail: string } | null>(null);

  const groups = useMemo(() => {
    const map = new Map<string, Map<string, FactorInfo[]>>();
    for (const f of factors) {
      const cat = f.category ?? "其他";
      const sub = f.group ?? "";
      if (!map.has(cat)) map.set(cat, new Map());
      const subMap = map.get(cat)!;
      subMap.set(sub, [...(subMap.get(sub) ?? []), f]);
    }
    return [...map.entries()].map(([cat, subMap]) => [cat, [...subMap.entries()]] as const);
  }, [factors]);

  const toggleCollapse = (cat: string) => {
    setCollapsed((c) => ({ ...c, [cat]: !c[cat] }));
  };

  const submit = async () => {
    setBusy(true);
    try {
      await createFactor({
        key,
        name,
        expression: expr,
        description: desc,
        params_decl: paramsDecl.trim(),
      });
      setKey("");
      setName("");
      setExpr("");
      setDesc("");
      setParamsDecl("");
      setOpen(false);
      await onChange();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const previewEval = async (expression: string) => {
    try {
      const r = await previewFactor(current, expression);
      const tail = r.series.slice(-5).map((p) => `${p.time} ${p.value}`).join("  ");
      setPreview({ expr: expression, current: r.current, tail });
    } catch (e) {
      onError((e as Error).message);
    }
  };

  return (
    <div className="subtab-scroll">
      <SyntaxHelp />
      <div className="list-head">
        <span className="muted">
          {factors.length} 个因子（6 类：动量/反转/波动/量价/形态/分布，可直接在策略与扫描中引用）
        </span>
        <button className="btn" onClick={() => setOpen(!open)}>
          {open ? "取消" : "新建因子"}
        </button>
      </div>
      {open && (
        <div className="form card-form">
          <label className="field">
            <span className="field-label">因子名（标识符）</span>
            <input value={key} onChange={(e) => setKey(e.target.value)} placeholder="如 vol_spike" />
          </label>
          <label className="field">
            <span className="field-label">显示名</span>
            <input value={name} onChange={(e) => setName(e.target.value)} placeholder="波动突增" />
          </label>
          <label className="field">
            <span className="field-label">表达式（支持多语句；参数化用 {`{N}`} 占位）</span>
            <textarea rows={2} value={expr} onChange={(e) => setExpr(e.target.value)} placeholder="vol20 > vol20.shift(1) * 1.5" />
          </label>
          <label className="field">
            <span className="field-label">参数声明（可选，逗号分隔）</span>
            <input value={paramsDecl} onChange={(e) => setParamsDecl(e.target.value)} placeholder="N=20, M=60" />
          </label>
          <label className="field">
            <span className="field-label">说明</span>
            <input value={desc} onChange={(e) => setDesc(e.target.value)} />
          </label>
          <button className="btn full" disabled={busy || !key.trim() || !name.trim() || !expr.trim()} onClick={() => void submit()}>
            保存并校验
          </button>
        </div>
      )}
      {groups.map(([cat, subGroups]) => {
        const total = subGroups.reduce((acc, [, items]) => acc + items.length, 0);
        const isCollapsed = collapsed[cat];
        return (
          <div key={cat} className="factor-group">
            <button className="factor-category" onClick={() => toggleCollapse(cat)}>
              <span className={`caret${isCollapsed ? " collapsed" : ""}`}>▾</span>
              {cat}
              <span className="factor-category-count">{total}</span>
            </button>
            {!isCollapsed &&
              subGroups.map(([sub, items]) => (
                <div key={sub} className="factor-subgroup">
                  <div className="factor-group-title">
                    {sub}（{items.length}）
                  </div>
                  {items.map((f) => (
                    <div key={f.key} className="list-item compact">
                      <div className="list-item-main">
                        <div className="factor-row">
                          <span className="factor-row-name">{f.name}</span>
                          <span className="factor-key">{f.key}</span>
                          {f.builtin && <span className="factor-badge">内置</span>}
                          {f.params && f.params.length > 0 && (
                            <span className="factor-badge">
                              参数 {f.params.map((p) => `${p.key}=${p.default}`).join(" ")}
                            </span>
                          )}
                          <span className="factor-row-actions">
                            <button className="btn btn-ghost" onClick={() => void previewEval(f.expression)}>
                              预览
                            </button>
                            {!f.builtin && f.id !== undefined && (
                              <button
                                className="btn btn-ghost"
                                onClick={async () => {
                                  await deleteFactor(f.id!);
                                  await onChange();
                                }}
                              >
                                删除
                              </button>
                            )}
                          </span>
                        </div>
                        <div className="expr-line" title={f.description || undefined}>
                          {f.expression}
                        </div>
                        {preview?.expr === f.expression && (
                          <div className="preview-line">
                            当前值 {preview.current ?? "--"} · 近 5 日 {preview.tail}
                          </div>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              ))}
          </div>
        );
      })}
    </div>
  );
}
