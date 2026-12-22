import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  getLearnedFactors,
  getPaper,
  getResearchOverview,
  optimizePortfolio,
  rebalancePaper,
  runScreener,
  settlePaper,
  type FactorInfo,
  type PortfolioResult,
  type ScreenResult,
  type SymbolStatus,
} from "../api";
import { LineChart } from "./LineChart";

export type TradeStep = "screen" | "weights" | "paper";

type CondOp = "gt" | "lt" | "top_n" | "bottom_n";

interface Cond {
  key: string;
  op: CondOp;
  value: string;
  n: string;
}

const PRESETS: { label: string; desc: string; conds: Cond[] }[] = [
  {
    label: "稳健低波防守",
    desc: "优选波动率最低、近期走势平稳的抗跌标的",
    conds: [
      { key: "vol20", op: "bottom_n", n: "40", value: "" },
      { key: "mom20", op: "gt", n: "", value: "-0.05" },
    ],
  },
  {
    label: "强势动量领涨",
    desc: "筛选近 20 日涨幅居前且波动受控的强势股",
    conds: [
      { key: "mom20", op: "top_n", n: "40", value: "" },
      { key: "vol20", op: "lt", n: "", value: "0.45" },
    ],
  },
  {
    label: "超跌缩量蓄势",
    desc: "筛选近期回调充分、等待均值回归的标的",
    conds: [
      { key: "mom20", op: "bottom_n", n: "50", value: "" },
      { key: "vol20", op: "lt", n: "", value: "0.4" },
    ],
  },
];

export function TradeWorkspace({
  factors,
  warehouseSymbols,
  weights,
  onPicks,
  onWeights,
  onInspectSymbol,
  onError,
}: {
  step?: TradeStep;
  onStep?: (step: TradeStep) => void;
  factors: FactorInfo[];
  warehouseSymbols?: SymbolStatus[];
  symbols?: string[];
  weights: Record<string, number>;
  onPicks: (symbols: string[]) => void;
  onWeights: (weights: Record<string, number>) => void;
  onInspectSymbol?: (symbol: string) => void;
  onError: (msg: string) => void;
}) {
  const queryClient = useQueryClient();
  const paperQuery = useQuery({ queryKey: ["paper"], queryFn: getPaper });
  const overviewQuery = useQuery({ queryKey: ["research-overview"], queryFn: getResearchOverview });
  const learnedQuery = useQuery({ queryKey: ["learned-factors"], queryFn: getLearnedFactors });

  useEffect(() => {
    if (learnedQuery.error) onError((learnedQuery.error as Error).message);
  }, [learnedQuery.error, onError]);

  const nameMap = useMemo(() => {
    const map: Record<string, string> = {};
    for (const s of warehouseSymbols ?? []) {
      if (s.name) map[s.symbol] = s.name;
    }
    for (const p of overviewQuery.data?.advice?.picks ?? []) {
      if (p.name) map[p.symbol] = p.name;
    }
    return map;
  }, [warehouseSymbols, overviewQuery.data]);

  const formatSymbol = (sym: string) => {
    const nm = nameMap[sym];
    return nm && nm !== sym ? `${nm} (${sym})` : sym;
  };

  const state = paperQuery.data ?? null;
  const overviewPicks = overviewQuery.data?.advice?.picks ?? [];

  const [busyPaper, setBusyPaper] = useState<"reb" | "settle" | "picks" | null>(null);
  const [conds, setConds] = useState<Cond[]>(PRESETS[0].conds);
  const [method, setMethod] = useState<"equal" | "inverse_volatility" | "max_sharpe" | "frontier">(
    "inverse_volatility",
  );
  const [maxWeight, setMaxWeight] = useState(20);
  const [maxStocks, setMaxStocks] = useState("600");
  const [screenHorizon, setScreenHorizon] = useState("20");
  const [screenStart, setScreenStart] = useState("");
  const [fundamentalCols, setFundamentalCols] = useState("");
  const [forceRefresh, setForceRefresh] = useState(false);
  const [optimizeLimit, setOptimizeLimit] = useState("15");
  const [asOf, setAsOf] = useState("");
  const [busyScreen, setBusyScreen] = useState(false);
  const [screenResult, setScreenResult] = useState<ScreenResult | null>(null);
  const [portResult, setPortResult] = useState<PortfolioResult | null>(null);

  const options = useMemo(() => {
    const seen = new Set<string>();
    const learned = (learnedQuery.data?.factors ?? []).map((f) => ({
      key: f.key,
      name: `${f.name}（学习）`,
    }));
    const base = factors
      .slice(0, 80)
      .map((f) => ({ key: f.key, name: f.name.replace("（兼容别名）", "") }));
    return [...learned, ...base].filter((x) => (seen.has(x.key) ? false : (seen.add(x.key), true)));
  }, [factors, learnedQuery.data]);

  const doApplyOverviewPicks = async () => {
    if (overviewPicks.length === 0) {
      onError("主页暂无因子精选股");
      return;
    }
    setBusyPaper("picks");
    try {
      const nextWeights: Record<string, number> = {};
      for (const p of overviewPicks) nextWeights[p.symbol] = p.weight;
      onWeights(nextWeights);
      onPicks(overviewPicks.map((p) => p.symbol));
      const updated = await rebalancePaper(nextWeights, asOf.trim() || undefined);
      queryClient.setQueryData(["paper"], updated);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusyPaper(null);
    }
  };

  const doRebalanceCustom = async () => {
    if (Object.keys(weights).length < 1) {
      onError("请先在下方选出股票并生成权重，或点击「一键采用今日因子精选股」");
      return;
    }
    setBusyPaper("reb");
    try {
      const updated = await rebalancePaper(weights, asOf.trim() || undefined);
      queryClient.setQueryData(["paper"], updated);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusyPaper(null);
    }
  };

  const doSettle = async () => {
    setBusyPaper("settle");
    try {
      const updated = await settlePaper();
      queryClient.setQueryData(["paper"], updated);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusyPaper(null);
    }
  };

  const runScreenAndWeight = async (presetConds?: Cond[]) => {
    const activeConds = presetConds ?? conds;
    if (presetConds) setConds(presetConds);
    setBusyScreen(true);
    try {
      const conditions = activeConds
        .filter((c) => c.key)
        .slice(0, 3)
        .map((c) => ({
          key: c.key,
          op: c.op,
          value: c.op === "gt" || c.op === "lt" ? Number(c.value) : undefined,
          n: c.op === "top_n" || c.op === "bottom_n" ? Number(c.n) || 20 : undefined,
        }));
      const r = await runScreener({
        conditions,
        max_stocks: Math.min(5000, Math.max(50, Number(maxStocks) || 600)),
        start: screenStart.trim() || undefined,
        horizon: Math.min(120, Math.max(5, Number(screenHorizon) || 20)),
        fundamental_cols: fundamentalCols
          .split(",")
          .map((x) => x.trim())
          .filter(Boolean),
        refresh: forceRefresh,
      });
      setScreenResult(r);
      const picked = r.rows.map((row) => row.symbol);
      onPicks(picked);
      if (picked.length < 2) {
        setPortResult(null);
        onWeights({});
        onError("筛选结果不足 2 只，未生成组合权重");
        return;
      }
      const limit = Math.min(80, Math.max(2, Number(optimizeLimit) || 15));
      const port = await optimizePortfolio({
        symbols: picked.slice(0, limit),
        method,
        max_weight: maxWeight / 100,
      });
      setPortResult(port);
      onWeights(port.weights);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusyScreen(false);
    }
  };

  const weightEntries = Object.entries(weights).sort((a, b) => b[1] - a[1]);
  const screenKeys = screenResult
    ? Object.keys(screenResult.rows[0] ?? {}).filter((k) => k !== "symbol" && k !== "date")
    : [];
  const METHOD_LABELS: Record<string, string> = {
    equal: "等权",
    inverse_volatility: "波动率倒数加权",
    risk_parity: "波动率倒数加权",
    max_sharpe: "最大夏普",
    frontier: "有效前沿",
  };

  return (
    <div className="trade-workbench">
      {/* ── 第一部分：我的模拟盘账户 ── */}
      <section className="panel paper-hero-panel">
        <header className="panel-head">
          <div>
            <div className="eyebrow">本地模拟盘跟踪</div>
            <h2>我的模拟组合账户</h2>
          </div>
          <div className="form-row">
            <label className="field">
              <span className="field-label">调仓日期（可选，默认最新交易日）</span>
              <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} />
            </label>
            {overviewPicks.length > 0 && (
              <button
                className="btn btn-solid"
                disabled={busyPaper !== null}
                onClick={() => void doApplyOverviewPicks()}
              >
                {busyPaper === "picks"
                  ? "调仓中…"
                  : `一键买入「今日因子精选 ${overviewPicks.length} 股」`}
              </button>
            )}
            <button
              className="btn"
              disabled={busyPaper !== null}
              onClick={() => void doSettle()}
              title="按最新收盘价更新持仓市值与盈亏曲线"
            >
              {busyPaper === "settle" ? "结算中…" : "今日收盘结算"}
            </button>
          </div>
        </header>

        {state && (
          <>
            <div className="metric-strip">
              <div className="metric">
                <div className="metric-label">账户总资产</div>
                <div className="metric-value">¥{state.equity.toLocaleString("zh-CN", { maximumFractionDigits: 0 })}</div>
              </div>
              <div className="metric">
                <div className="metric-label">持仓市值</div>
                <div className="metric-value">¥{state.market_value.toLocaleString("zh-CN", { maximumFractionDigits: 0 })}</div>
              </div>
              <div className="metric">
                <div className="metric-label">可用现金</div>
                <div className="metric-value">¥{state.account.cash.toLocaleString("zh-CN", { maximumFractionDigits: 0 })}</div>
              </div>
              <div className="metric">
                <div className="metric-label">持仓股票数 / 最新结算日</div>
                <div className="metric-value">
                  {state.positions.length} 只 · {state.as_of ?? "未结算"}
                </div>
              </div>
            </div>

            {state.positions.length === 0 ? (
              <div className="paper-empty-box">
                <b>当前模拟盘为空仓</b>
                <span>
                  你可以直接点击右上角「一键买入今日因子精选股」，或在下方用选股模板生成组合后调仓。模拟盘按收盘价记账，不涉及真实资金。
                </span>
              </div>
            ) : (
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>持仓股票</th>
                      <th className="num">股数</th>
                      <th className="num">成本价</th>
                      <th className="num">最新收盘</th>
                      <th className="num">持仓市值</th>
                      <th className="num">浮盈浮亏</th>
                      {onInspectSymbol && <th />}
                    </tr>
                  </thead>
                  <tbody>
                    {state.positions.map((p) => (
                      <tr key={p.symbol}>
                        <td>
                          <b>{formatSymbol(p.symbol)}</b>
                        </td>
                        <td className="num">{p.shares}</td>
                        <td className="num">¥{p.cost.toFixed(2)}</td>
                        <td className="num">{p.close != null ? `¥${p.close.toFixed(2)}` : "—"}</td>
                        <td className="num">¥{p.value.toLocaleString("zh-CN", { maximumFractionDigits: 0 })}</td>
                        <td className={`num ${(p.pnl ?? 0) >= 0 ? "up" : "down"}`}>
                          {p.pnl == null ? "—" : `${(p.pnl * 100) >= 0 ? "+" : ""}${(p.pnl * 100).toFixed(1)}%`}
                        </td>
                        {onInspectSymbol && (
                          <td className="num">
                            <button
                              className="btn btn-ghost"
                              onClick={() => onInspectSymbol(p.symbol)}
                            >
                              看 K 线
                            </button>
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {state.equity_curve && state.equity_curve.length > 1 && (
              <LineChart
                title="模拟盘资金曲线"
                series={[{ name: "账户权益", data: state.equity_curve, color: "#2563eb" }]}
              />
            )}

            {state.fills && state.fills.length > 0 && (
              <details className="advanced-block">
                <summary>成交记录（共 {state.fills.length} 笔）</summary>
                <div className="table-scroll">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>日期</th>
                        <th>方向</th>
                        <th>股票</th>
                        <th className="num">价格</th>
                        <th className="num">股数</th>
                        <th>备注</th>
                      </tr>
                    </thead>
                    <tbody>
                      {state.fills.map((f, idx) => (
                        <tr key={`${f.date}-${f.symbol}-${idx}`}>
                          <td>{f.date}</td>
                          <td className={f.side === "buy" ? "up" : "down"}>{f.side === "buy" ? "买入" : "卖出"}</td>
                          <td>{formatSymbol(f.symbol)}</td>
                          <td className="num">¥{f.price.toFixed(2)}</td>
                          <td className="num">{f.shares}</td>
                          <td>{f.note}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </details>
            )}
          </>
        )}
      </section>

      {/* ── 第二部分：选股与配权生成器 ── */}
      <section className="panel screener-builder-panel">
        <header className="panel-head">
          <div>
            <div className="eyebrow">自定义选股与配权</div>
            <h2>按风格模板筛选股票并生成仓位权重</h2>
          </div>
          <span className="panel-note">一键筛股 + 自动计算每只股票买多少</span>
        </header>

        <div className="preset-cards">
          {PRESETS.map((preset) => (
            <button
              key={preset.label}
              className="preset-card"
              disabled={busyScreen}
              onClick={() => void runScreenAndWeight(preset.conds)}
            >
              <b>{preset.label}</b>
              <span>{preset.desc}</span>
              <small>点击一键筛选并配权 →</small>
            </button>
          ))}
        </div>

        <details className="advanced-block">
          <summary>自定义筛选条件与配权方式（可选）</summary>
          <div className="form" style={{ marginTop: 8 }}>
            {conds.map((c, i) => (
              <div className="form-row" key={i}>
                <label className="field">
                  <span className="field-label">条件 {i + 1} 指标</span>
                  <select
                    value={c.key}
                    onChange={(e) =>
                      setConds((rows) =>
                        rows.map((row, idx) => (idx === i ? { ...row, key: e.target.value } : row)),
                      )
                    }
                  >
                    {options.map((o) => (
                      <option key={o.key} value={o.key}>
                        {o.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span className="field-label">筛选方式</span>
                  <select
                    value={c.op}
                    onChange={(e) =>
                      setConds((rows) =>
                        rows.map((row, idx) =>
                          idx === i ? { ...row, op: e.target.value as CondOp } : row,
                        ),
                      )
                    }
                  >
                    <option value="top_n">排名前 N 名</option>
                    <option value="bottom_n">排名最低 N 名</option>
                    <option value="gt">大于阈值</option>
                    <option value="lt">小于阈值</option>
                  </select>
                </label>
                {(c.op === "top_n" || c.op === "bottom_n") && (
                  <label className="field">
                    <span className="field-label">前/后 N 只</span>
                    <input
                      value={c.n}
                      onChange={(e) =>
                        setConds((rows) =>
                          rows.map((row, idx) => (idx === i ? { ...row, n: e.target.value } : row)),
                        )
                      }
                    />
                  </label>
                )}
                {(c.op === "gt" || c.op === "lt") && (
                  <label className="field">
                    <span className="field-label">阈值</span>
                    <input
                      value={c.value}
                      onChange={(e) =>
                        setConds((rows) =>
                          rows.map((row, idx) =>
                            idx === i ? { ...row, value: e.target.value } : row,
                          ),
                        )
                      }
                    />
                  </label>
                )}
                {conds.length > 1 && (
                  <button
                    className="btn btn-ghost"
                    onClick={() => setConds((rows) => rows.filter((_, j) => j !== i))}
                  >
                    删除
                  </button>
                )}
              </div>
            ))}
            {conds.length < 3 && (
              <button
                className="btn btn-ghost"
                onClick={() =>
                  setConds((rows) => [
                    ...rows,
                    { key: options[0]?.key ?? "mom20", op: "top_n", n: "20", value: "" },
                  ])
                }
              >
                + 加条件（最多 3 个）
              </button>
            )}

            <div className="form-row">
              <label className="field">
                <span className="field-label">股票数上限（50–5000）</span>
                <input
                  type="number"
                  min={50}
                  max={5000}
                  value={maxStocks}
                  onChange={(e) => setMaxStocks(e.target.value)}
                />
              </label>
              <label className="field">
                <span className="field-label">预测期（交易日）</span>
                <input
                  type="number"
                  min={5}
                  max={120}
                  value={screenHorizon}
                  onChange={(e) => setScreenHorizon(e.target.value)}
                />
              </label>
              <label className="field">
                <span className="field-label">起始日期（YYYYMMDD，可留空）</span>
                <input
                  value={screenStart}
                  onChange={(e) => setScreenStart(e.target.value)}
                  placeholder="默认 DATA_START"
                />
              </label>
              <label className="field">
                <span className="field-label">基本面列（逗号分隔，可留空）</span>
                <input
                  value={fundamentalCols}
                  onChange={(e) => setFundamentalCols(e.target.value)}
                  placeholder="total_mv,pe_ttm"
                />
              </label>
              <label className="field checkbox-field">
                <input
                  type="checkbox"
                  checked={forceRefresh}
                  onChange={(e) => setForceRefresh(e.target.checked)}
                />
                <span>强制重算（忽略面板缓存）</span>
              </label>
            </div>

            <div className="form-row">
              <label className="field">
                <span className="field-label">仓位分配方法</span>
                <select
                  value={method}
                  onChange={(e) => setMethod(e.target.value as typeof method)}
                >
                  <option value="inverse_volatility">波动率倒数加权（风险平价，稳健推荐）</option>
                  <option value="equal">平均等权分配</option>
                  <option value="max_sharpe">历史最大夏普比</option>
                  <option value="frontier">有效前沿（多组风险收益组合）</option>
                </select>
              </label>
              <label className="field">
                <span className="field-label">单只股票最高占比（%）</span>
                <input
                  type="number"
                  min={5}
                  max={100}
                  value={maxWeight}
                  onChange={(e) => setMaxWeight(Number(e.target.value))}
                />
              </label>
              <label className="field">
                <span className="field-label">组合最多使用前 N 只（2–80）</span>
                <input
                  type="number"
                  min={2}
                  max={80}
                  value={optimizeLimit}
                  onChange={(e) => setOptimizeLimit(e.target.value)}
                />
              </label>
              <button
                className="btn btn-solid"
                disabled={busyScreen}
                onClick={() => void runScreenAndWeight()}
              >
                {busyScreen ? "筛选与配权计算中…" : "按此条件筛选并计算权重"}
              </button>
            </div>
          </div>
        </details>

        {weightEntries.length > 0 && (
          <div className="generated-portfolio-card">
            <div className="generated-head">
              <div>
                <h3>
                  已生成候选组合权重（共 {weightEntries.length} 只股票）
                  {screenResult ? ` · 筛选出 ${screenResult.count} 只` : ""}
                  {portResult ? ` · 配权方式：${METHOD_LABELS[portResult.method] ?? portResult.method}` : ""}
                </h3>
                <span className="muted small">确认无误后点击右侧按钮即可按此比例调仓至上方模拟盘</span>
              </div>
              <button
                className="btn btn-solid"
                disabled={busyPaper !== null}
                onClick={() => void doRebalanceCustom()}
              >
                {busyPaper === "reb" ? "调仓中…" : "按此权重调仓至模拟盘 →"}
              </button>
            </div>

            <div className="weight-chips">
              {weightEntries.map(([sym, w]) => (
                <div className="weight-chip" key={sym}>
                  <b>{formatSymbol(sym)}</b>
                  <span>{(w * 100).toFixed(1)}%</span>
                </div>
              ))}
            </div>
          </div>
        )}

        {screenResult && screenResult.rows.length > 0 && (
          <div className="chart-card">
            <div className="chart-card-title">
              筛选结果（{screenResult.count} 只 · 截至 {screenResult.as_of ?? "—"}）
            </div>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>代码</th>
                    {screenKeys.map((k) => (
                      <th key={k} className="num">{k}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {screenResult.rows.slice(0, 200).map((row) => (
                    <tr key={String(row.symbol)}>
                      <td>{formatSymbol(String(row.symbol))}</td>
                      {screenKeys.map((k) => {
                        const v = row[k];
                        return (
                          <td key={k} className="num">
                            {typeof v === "number" ? v.toFixed(4) : String(v ?? "—")}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {screenResult.rows.length > 200 && (
              <div className="muted small">仅展示前 200 只，共 {screenResult.rows.length} 只。</div>
            )}
          </div>
        )}

        {portResult && portResult.frontier.length > 0 && (
          <div className="chart-card">
            <div className="chart-card-title">有效前沿 · 不同风险偏好的组合</div>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th className="num">目标收益</th>
                    <th className="num">年化</th>
                    <th className="num">波动</th>
                    <th className="num">夏普</th>
                  </tr>
                </thead>
                <tbody>
                  {portResult.frontier.map((p) => (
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
      </section>
    </div>
  );
}
