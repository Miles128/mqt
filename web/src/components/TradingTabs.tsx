import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  getLearnedFactors,
  getPaper,
  optimizePortfolio,
  rebalancePaper,
  runScreener,
  settlePaper,
  type FactorInfo,
  type PortfolioResult,
  type ScreenResult,
} from "../api";

export type ScreenerPick = { symbol: string };

type CondOp = "gt" | "lt" | "top_n" | "bottom_n";

interface Cond {
  key: string;
  op: CondOp;
  value: string;
  n: string;
}

export function ScreenerTab({
  factors,
  onError,
  onPicks,
}: {
  factors: FactorInfo[];
  onError: (msg: string) => void;
  onPicks: (symbols: string[]) => void;
}) {
  const learnedQuery = useQuery({
    queryKey: ["learned-factors"],
    queryFn: getLearnedFactors,
  });
  const learned = useMemo(
    () => (learnedQuery.data?.factors ?? []).map((f) => ({ key: f.key, name: f.name })),
    [learnedQuery.data],
  );
  const [maxStocks, setMaxStocks] = useState("600");
  const [conds, setConds] = useState<Cond[]>([
    { key: "mom20", op: "top_n", n: "50", value: "" },
    { key: "vol20", op: "lt", n: "", value: "0.4" },
  ]);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ScreenResult | null>(null);

  useEffect(() => {
    if (learnedQuery.error) onError((learnedQuery.error as Error).message);
  }, [learnedQuery.error, onError]);

  const options = useMemo(() => {
    const extra = learned.map((f) => ({ key: f.key, name: `${f.name}（学习）` }));
    const base = factors.slice(0, 80).map((f) => ({ key: f.key, name: f.name }));
    const seen = new Set<string>();
    return [...extra, ...base].filter((x) => (seen.has(x.key) ? false : (seen.add(x.key), true)));
  }, [factors, learned]);

  const setCond = (i: number, patch: Partial<Cond>) => {
    setConds((rows) => rows.map((row, idx) => (idx === i ? { ...row, ...patch } : row)));
  };

  const run = async () => {
    setBusy(true);
    try {
      const conditions = conds
        .filter((c) => c.key)
        .slice(0, 3)
        .map((c) => ({
          key: c.key,
          op: c.op,
          value: c.op === "gt" || c.op === "lt" ? Number(c.value) : undefined,
          n: c.op === "top_n" || c.op === "bottom_n" ? Number(c.n) || 20 : undefined,
        }));
      const r = await runScreener({ conditions, max_stocks: Number(maxStocks) || 600 });
      setResult(r);
      onPicks(r.rows.map((row) => row.symbol));
      onError(`扫描完成：${r.as_of} · ${r.count} 只`);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const keys = result ? Object.keys(result.rows[0] ?? {}).filter((k) => k !== "symbol" && k !== "date") : [];

  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          用最新数据做 2–3 个条件筛选。例：20 日动量排前 50，且波动率低于 0.4。
          这里只负责「选出一篮子股票」，下一步再决定每只买多少。
        </div>
        <div className="form-row">
          <label className="field advanced-field">
            <span className="field-label">股票数上限</span>
            <input type="number" min={50} max={5000} value={maxStocks} onChange={(e) => setMaxStocks(e.target.value)} />
          </label>
          <button className="btn" disabled={busy} onClick={() => void run()}>
            {busy ? "扫描中…" : "运行扫描"}
          </button>
        </div>
        {conds.map((c, i) => (
          <div className="form-row" key={i}>
            <label className="field">
              <span className="field-label">条件 {i + 1}</span>
              <select value={c.key} onChange={(e) => setCond(i, { key: e.target.value })}>
                {options.map((o) => (
                  <option key={o.key} value={o.key}>{o.name.replace("（兼容别名）", "")}</option>
                ))}
              </select>
            </label>
            <label className="field">
              <span className="field-label">条件</span>
              <select value={c.op} onChange={(e) => setCond(i, { op: e.target.value as CondOp })}>
                <option value="top_n">排名前 N</option>
                <option value="bottom_n">排名后 N</option>
                <option value="gt">大于</option>
                <option value="lt">小于</option>
              </select>
            </label>
            {(c.op === "top_n" || c.op === "bottom_n") && (
              <label className="field">
                <span className="field-label">N</span>
                <input value={c.n} onChange={(e) => setCond(i, { n: e.target.value })} />
              </label>
            )}
            {(c.op === "gt" || c.op === "lt") && (
              <label className="field">
                <span className="field-label">阈值</span>
                <input value={c.value} onChange={(e) => setCond(i, { value: e.target.value })} />
              </label>
            )}
            {conds.length > 1 && (
              <button className="btn btn-ghost" onClick={() => setConds((rows) => rows.filter((_, j) => j !== i))}>
                删
              </button>
            )}
          </div>
        ))}
        {conds.length < 3 && (
          <button className="btn btn-ghost" onClick={() => setConds((rows) => [...rows, { key: options[0]?.key ?? "mom20", op: "gt", value: "0", n: "20" }])}>
            加条件
          </button>
        )}
      </div>
      {result && (
        <div className="chart-card">
          <div className="chart-card-title">{result.as_of} · {result.count} 只</div>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>代码</th>
                  {keys.map((k) => <th key={k} className="num">{k}</th>)}
                </tr>
              </thead>
              <tbody>
                {result.rows.map((row) => (
                  <tr key={row.symbol}>
                    <td>{row.symbol}</td>
                    {keys.map((k) => (
                      <td key={k} className="num">{typeof row[k] === "number" ? (row[k] as number).toFixed(4) : row[k]}</td>
                    ))}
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

export function PortfolioTab({
  symbols,
  onError,
  onWeights,
}: {
  symbols: string[];
  onError: (msg: string) => void;
  onWeights: (weights: Record<string, number>) => void;
}) {
  const [method, setMethod] = useState<"equal" | "inverse_volatility" | "max_sharpe" | "frontier">("equal");
  const [maxWeight, setMaxWeight] = useState(25);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<PortfolioResult | null>(null);

  const run = async () => {
    if (symbols.length < 2) {
      onError("请先在「选股」步骤筛出至少 2 只股票");
      return;
    }
    setBusy(true);
    try {
      const r = await optimizePortfolio({ symbols, method, max_weight: maxWeight / 100 });
      setResult(r);
      onWeights(r.weights);
      onError(`组合完成：${method} · ${Object.keys(r.weights).length} 只`);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          当前候选 {symbols.length} 只。等权最简单；「波动率倒数」让波动小的股票占比更高；
          「最大夏普」追求性价比；「有效前沿」给出多组风险收益组合。
        </div>
        <div className="form-row">
          <label className="field">
            <span className="field-label">方法</span>
            <select value={method} onChange={(e) => setMethod(e.target.value as typeof method)}>
              <option value="equal">等权</option>
              <option value="inverse_volatility">波动率倒数加权</option>
              <option value="max_sharpe">最大夏普</option>
              <option value="frontier">有效前沿</option>
            </select>
          </label>
          <label className="field advanced-field">
            <span className="field-label">单票上限（%）</span>
            <input type="number" min={5} max={100} step={1} value={maxWeight}
              onChange={(e) => setMaxWeight(Number(e.target.value))} />
          </label>
          <button className="btn" disabled={busy} onClick={() => void run()}>
            {busy ? "计算中…" : "算出每只的权重"}
          </button>
        </div>
      </div>
      {result && (
        <div className="chart-card">
          <div className="chart-card-title">权重</div>
          <div className="table-scroll">
            <table className="data-table">
              <thead><tr><th>代码</th><th className="num">权重</th></tr></thead>
              <tbody>
                {Object.entries(result.weights).sort((a, b) => b[1] - a[1]).map(([s, w]) => (
                  <tr key={s}><td>{s}</td><td className="num">{(w * 100).toFixed(2)}%</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {result && result.frontier.length > 0 && (
        <div className="chart-card">
          <div className="chart-card-title">不同风险偏好的组合（有效前沿）</div>
          <div className="table-scroll">
            <table className="data-table">
              <thead><tr><th className="num">目标收益</th><th className="num">年化</th><th className="num">波动</th><th className="num">夏普</th></tr></thead>
              <tbody>
                {result.frontier.map((p) => (
                  <tr key={p.target}>
                    <td className="num">{(p.target * 100).toFixed(1)}%</td>
                    <td className="num">{(p.annual_return * 100).toFixed(1)}%</td>
                    <td className="num">{(p.volatility * 100).toFixed(1)}%</td>
                    <td className="num">{p.sharpe.toFixed(2)}</td>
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

export function PaperTab({
  weights,
  onError,
}: {
  weights: Record<string, number>;
  onError: (msg: string) => void;
}) {
  const queryClient = useQueryClient();
  const paperQuery = useQuery({ queryKey: ["paper"], queryFn: getPaper });
  const state = paperQuery.data ?? null;
  const [busy, setBusy] = useState<"load" | "reb" | "settle" | null>(null);

  useEffect(() => {
    if (paperQuery.error) onError((paperQuery.error as Error).message);
  }, [paperQuery.error, onError]);
  const doRebalance = async () => {
    if (Object.keys(weights).length < 1) {
      onError("请先在「配权」步骤算出权重");
      return;
    }
    setBusy("reb");
    try {
      queryClient.setQueryData(["paper"], await rebalancePaper(weights));
      onError("再平衡完成（含单票上限与止损）");
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const doSettle = async () => {
    setBusy("settle");
    try {
      queryClient.setQueryData(["paper"], await settlePaper());
      onError("今日结算已写入资金曲线");
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          本地模拟盘：按收盘价记账，用来跟踪组合表现，不会真的下单。
          每次看盘后点「今日结算」更新市值。
        </div>
        <div className="form-row">
          <button className="btn" disabled={busy !== null} onClick={() => void doRebalance()}>
            {busy === "reb" ? "下单中…" : "按组合权重再平衡"}
          </button>
          <button className="btn" disabled={busy !== null} onClick={() => void doSettle()}>
            {busy === "settle" ? "结算中…" : "今日结算"}
          </button>
        </div>
      </div>
      {state && (
        <>
          <div className="metric-strip">
            <div className="metric"><div className="metric-label">权益</div><div className="metric-value">{state.equity.toFixed(0)}</div></div>
            <div className="metric"><div className="metric-label">现金</div><div className="metric-value">{state.account.cash.toFixed(0)}</div></div>
            <div className="metric"><div className="metric-label">市值</div><div className="metric-value">{state.market_value.toFixed(0)}</div></div>
            <div className="metric"><div className="metric-label">日期</div><div className="metric-value">{state.as_of ?? "--"}</div></div>
          </div>
          <div className="chart-card">
            <div className="chart-card-title">持仓</div>
            {state.positions.length === 0 ? <div className="muted small" style={{ padding: 8 }}>空仓</div> : (
              <table className="data-table">
                <thead><tr><th>代码</th><th className="num">股数</th><th className="num">成本</th><th className="num">收盘</th><th className="num">浮盈</th></tr></thead>
                <tbody>
                  {state.positions.map((p) => (
                    <tr key={p.symbol}>
                      <td>{p.symbol}</td>
                      <td className="num">{p.shares}</td>
                      <td className="num">{p.cost.toFixed(2)}</td>
                      <td className="num">{p.close?.toFixed(2) ?? "--"}</td>
                      <td className={`num ${ (p.pnl ?? 0) >= 0 ? "up" : "down"}`}>{p.pnl == null ? "--" : `${(p.pnl * 100).toFixed(1)}%`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}
    </div>
  );
}
