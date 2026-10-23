import { useCallback, useEffect, useMemo, useState } from "react";
import {
  getBars,
  getBacktestHistory,
  getFactors,
  getMlModels,
  getStrategies,
  getWarehouseStatus,
  refreshSymbol,
  runBacktest,
  type BacktestResult,
  type Bar,
  type FactorInfo,
  type MlModelInfo,
  type RunInfo,
  type SavedStrategyInfo,
  type StrategyInfo,
  type SymbolStatus,
} from "./api";
import { KLineChart } from "./components/KLineChart";
import { Sidebar } from "./components/Sidebar";
import { RightPanel } from "./components/RightPanel";
import { LineChart } from "./components/LineChart";
import { MetricsStrip, MonthlyHeatmap, ParamHeatmap, TradesTable } from "./components/Results";
import { StrategyParamsForm } from "./components/StrategyParamsForm";
import { MlModelsPanel, ResearchTab } from "./components/ResearchTab";
import { StrategyTab } from "./components/StrategyTab";
import { PaperTab, PortfolioTab, ScreenerTab } from "./components/TradingTabs";
import { Overview } from "./components/Overview";
import { deleteMlModel as deleteMlModelApi, refreshFundamentals as refreshFundamentalsApi, scanBacktest } from "./api";
import type { ParamScanResult } from "./api";

const TABS = [
  { key: "overview", label: "研究简报", no: "01" },
  { key: "kline", label: "行情", no: "02" },
  { key: "strategies", label: "策略", no: "03" },
  { key: "backtest", label: "回测", no: "04" },
  { key: "screener", label: "扫描器", no: "05" },
  { key: "portfolio", label: "组合", no: "06" },
  { key: "paper", label: "模拟盘", no: "07" },
  { key: "research", label: "研究台", no: "08" },
] as const;

type TabKey = (typeof TABS)[number]["key"];

export default function App() {
  const [symbols, setSymbols] = useState<SymbolStatus[]>([]);
  const [current, setCurrent] = useState<string>("600519");
  const [bars, setBars] = useState<Bar[]>([]);
  const [mas, setMas] = useState<number[]>([5, 10, 20]);
  const [tab, setTab] = useState<TabKey>("overview");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [fundamentalNote, setFundamentalNote] = useState<string | null>(null);

  const [strategies, setStrategies] = useState<StrategyInfo[]>([]);
  const [userStrategies, setUserStrategies] = useState<SavedStrategyInfo[]>([]);
  const [factors, setFactors] = useState<FactorInfo[]>([]);
  const [mlModels, setMlModels] = useState<MlModelInfo[]>([]);
  const [selectedKind, setSelectedKind] = useState<string | null>(null);
  const [params, setParams] = useState<Record<string, number | boolean | string>>({});
  const [fee, setFee] = useState("0.0003");
  const [slippage, setSlippage] = useState("0");
  const [useBenchmark, setUseBenchmark] = useState(true);
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [running, setRunning] = useState(false);
  const [history, setHistory] = useState<RunInfo[]>([]);
  const [screenerSymbols, setScreenerSymbols] = useState<string[]>([]);
  const [portfolioWeights, setPortfolioWeights] = useState<Record<string, number>>({});
  const [paramScan, setParamScan] = useState<ParamScanResult | null>(null);
  const [scanning, setScanning] = useState(false);

  const selectedStrategy = useMemo(
    () => strategies.find((s) => s.kind === selectedKind) ?? null,
    [strategies, selectedKind],
  );

  const status = useMemo(() => symbols.find((s) => s.symbol === current) ?? null, [symbols, current]);

  const loadStatus = useCallback(async () => {
    try {
      const r = await getWarehouseStatus();
      setSymbols(r.warehouse);
      if (r.warehouse.length > 0) {
        setCurrent((c) => (r.warehouse.some((s) => s.symbol === c) ? c : r.warehouse[0].symbol));
      }
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  const loadBars = useCallback(async (symbol: string) => {
    try {
      setError(null);
      const r = await getBars(symbol);
      setBars(r.bars);
    } catch (e) {
      setBars([]);
      setError((e as Error).message);
    }
  }, []);

  const loadStrategies = useCallback(async () => {
    try {
      const r = await getStrategies();
      setStrategies(r.builtin);
      setUserStrategies(r.user);
      if (r.builtin.length > 0) {
        setSelectedKind((k) => k ?? r.builtin[0].kind);
      }
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  const loadFactors = useCallback(async () => {
    try {
      const r = await getFactors();
      setFactors(r.factors);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  const loadMlModels = useCallback(async () => {
    try {
      const r = await getMlModels();
      setMlModels(r.models);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  const loadHistory = useCallback(async () => {
    try {
      const r = await getBacktestHistory();
      setHistory(r.runs);
    } catch {
      /* 历史加载失败不阻塞 */
    }
  }, []);

  useEffect(() => {
    void loadStatus();
    void loadStrategies();
    void loadFactors();
    void loadHistory();
    void loadMlModels();
  }, [loadStatus, loadStrategies, loadFactors, loadHistory, loadMlModels]);

  useEffect(() => {
    void loadBars(current);
  }, [current, loadBars]);

  useEffect(() => {
    if (selectedStrategy) {
      const defaults: Record<string, number | boolean | string> = {};
      for (const p of selectedStrategy.params) defaults[p.key] = p.default;
      setParams(defaults);
    }
  }, [selectedStrategy]);

  const handleAdd = async (symbol: string) => {
    try {
      setError(null);
      setBusy(true);
      await refreshSymbol(symbol);
      await loadStatus();
      setCurrent(symbol);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleRefreshAll = async () => {
    setRefreshing(true);
    try {
      for (const s of symbols) await refreshSymbol(s.symbol);
      await loadStatus();
      await loadBars(current);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRefreshing(false);
    }
  };

  const handleRefreshCurrent = async () => {
    setBusy(true);
    try {
      setError(null);
      await refreshSymbol(current);
      await loadStatus();
      await loadBars(current);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleRefreshFundamentals = async () => {
    setBusy(true);
    setFundamentalNote(null);
    try {
      const r = await refreshFundamentalsApi(current);
      const fin = r.financial ? `财务 ${r.financial.inserted} 期` : "财务不可用";
      setFundamentalNote(`估值 ${r.valuation.inserted} 条 · ${fin}`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const toggleMa = (period: number) => {
    setMas((m) => (m.includes(period) ? m.filter((p) => p !== period) : [...m, period].sort((a, b) => a - b)));
  };

  const executeBacktest = async (kind: string, p: Record<string, number | boolean | string>) => {
    if (!kind) return;
    setRunning(true);
    setError(null);
    try {
      const r = await runBacktest({
        symbol: current,
        kind,
        params: p,
        fee: Number(fee) || 0,
        slippage: Number(slippage) || 0,
        benchmark: useBenchmark ? "000300" : null,
      });
      setResult(r);
      setTab("backtest");
      void loadHistory();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRunning(false);
    }
  };

  const executeScan = async () => {
    if (!result) return;
    setScanning(true);
    setError(null);
    try {
      const scan = await scanBacktest({
        symbol: result.symbol,
        kind: result.kind,
        n: 6,
        fee: Number(fee) || 0,
      });
      setParamScan(scan);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setScanning(false);
    }
  };

  const showSidebar = tab === "kline" || tab === "strategies" || tab === "backtest";
  const showRight =
    tab === "kline" || tab === "strategies" || tab === "backtest" || tab === "research";
  const shellClass = [
    "shell",
    showSidebar ? "has-sidebar" : "",
    showRight ? "has-panel" : "",
    tab === "overview" ? "is-overview" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">M</span>
          <div className="brand-text">
            <b>MQT</b>
            <span>QUANT RESEARCH SYSTEM</span>
          </div>
        </div>
        <div className="topbar-center">
          <span className="live-dot" />
          AI 自主研究 · 结果优先
        </div>
        <div className="topbar-meta">
          <span>{symbols.length} 标的 · 本地研究库</span>
        </div>
      </header>

      <div className={shellClass}>
        <nav className="rail" aria-label="主导航">
          {TABS.map((t) => (
            <button
              key={t.key}
              className={`rail-item${tab === t.key ? " active" : ""}`}
              onClick={() => setTab(t.key)}
              aria-current={tab === t.key ? "page" : undefined}
            >
              <span className="rail-no">{t.no}</span>
              <span className="rail-label">{t.label}</span>
            </button>
          ))}
          <div className="rail-foot">RESEARCH<br />2026</div>
        </nav>

        {showSidebar && (
          <Sidebar
            symbols={symbols}
            current={current}
            onSelect={setCurrent}
            onAdd={handleAdd}
            onRefreshAll={handleRefreshAll}
            refreshing={refreshing}
          />
        )}

        <main className={`center${tab === "overview" ? " ov-center" : ""}`}>
          {tab === "overview" && <Overview onError={setError} />}
          {tab === "kline" && <KLineChart bars={bars} symbol={current} mas={mas} />}
          {tab === "strategies" && (
            <StrategyTab
              strategies={strategies}
              userStrategies={userStrategies}
              factors={factors}
              selectedKind={selectedKind}
              current={current}
              running={running}
              onSelect={setSelectedKind}
              onRun={executeBacktest}
              onReloadStrategies={loadStrategies}
              onReloadFactors={loadFactors}
              onError={setError}
            />
          )}
          {tab === "backtest" &&
            (result ? (
              <div className="result-scroll">
                <div className="result-head">
                  <div>
                    <span className="result-title">{result.strategy_name}</span>
                    <span className="muted">
                      {" "}
                      · {result.symbol} · {result.start} ~ {result.end}
                    </span>
                  </div>
                  <div className="form-row">
                    <button
                      className="btn"
                      disabled={running}
                      onClick={() => void executeBacktest(result.kind, result.params)}
                    >
                      {running ? "回测中…" : "重新回测"}
                    </button>
                    <button
                      className="btn btn-ghost"
                      disabled={scanning || result.kind === "ml"}
                      onClick={() => void executeScan()}
                    >
                      {scanning ? "扫描中…" : "参数扫描"}
                    </button>
                  </div>
                </div>
                <MetricsStrip result={result} />
                {paramScan && <ParamHeatmap scan={paramScan} />}
                <LineChart
                  title="净值曲线"
                  series={[
                    { name: "策略", data: result.equity, color: "var(--accent)" },
                    ...(result.benchmark_equity.length > 0
                      ? [
                          {
                            name: `${result.benchmark ?? "基准"}`,
                            data: result.benchmark_equity,
                            color: "var(--muted)",
                          },
                        ]
                      : []),
                  ]}
                />
                <LineChart
                  title="回撤"
                  area={{ name: "回撤", data: result.drawdown, color: "var(--accent)" }}
                  series={[]}
                />
                <MonthlyHeatmap monthly={result.monthly} />
                <TradesTable trades={result.trades} />
              </div>
            ) : (
              <div className="placeholder">
                <div className="placeholder-title">尚未运行回测</div>
                <div>在「策略」页选择策略与参数后运行</div>
              </div>
            ))}
          {tab === "screener" && (
            <ScreenerTab factors={factors} onError={setError} onPicks={setScreenerSymbols} />
          )}
          {tab === "portfolio" && (
            <PortfolioTab
              symbols={screenerSymbols}
              onError={setError}
              onWeights={setPortfolioWeights}
            />
          )}
          {tab === "paper" && <PaperTab weights={portfolioWeights} onError={setError} />}
          {tab === "research" && (
            <ResearchTab
              current={current}
              factors={factors}
              running={running}
              onError={setError}
              onRunMl={executeBacktest}
              onReloadMlModels={loadMlModels}
              onReloadFactors={loadFactors}
            />
          )}
        </main>

        {tab === "kline" && (
          <RightPanel
            symbol={current}
            status={status}
            bars={bars}
            mas={mas}
            onToggleMa={toggleMa}
            onRefresh={handleRefreshCurrent}
            onRefreshFundamentals={handleRefreshFundamentals}
            busy={busy}
            error={error}
            fundamentalNote={fundamentalNote}
          />
        )}
        {tab === "strategies" && (
          <aside className="right-panel">
            <div className="panel-card">
              <div className="panel-card-title">策略参数 · {current}</div>
              <StrategyParamsForm
                strategy={selectedStrategy}
                params={params}
                onChange={(k, v) => setParams((p) => ({ ...p, [k]: v }))}
              />
            </div>
            <div className="panel-card">
              <div className="panel-card-title">回测配置</div>
              <label className="field">
                <span className="field-label">手续费（单向）</span>
                <input
                  type="number"
                  step="0.0001"
                  min="0"
                  value={fee}
                  onChange={(e) => setFee(e.target.value)}
                />
              </label>
              <label className="field">
                <span className="field-label">滑点</span>
                <input
                  type="number"
                  step="0.0001"
                  min="0"
                  value={slippage}
                  onChange={(e) => setSlippage(e.target.value)}
                />
              </label>
              <label className="field">
                <span className="field-label">对比基准 沪深300</span>
                <input
                  type="checkbox"
                  checked={useBenchmark}
                  onChange={(e) => setUseBenchmark(e.target.checked)}
                />
              </label>
              <button
                className="btn full"
                disabled={running || !selectedStrategy}
                onClick={() => void executeBacktest(selectedKind ?? "", params)}
              >
                {running ? "回测中…" : "运行回测"}
              </button>
              {error && <div className="error-box">{error}</div>}
            </div>
          </aside>
        )}
        {tab === "backtest" && (
          <aside className="right-panel">
            <div className="panel-card">
              <div className="panel-card-title">运行历史</div>
              {history.length === 0 && <div className="muted small">暂无记录</div>}
              {history.map((h) => (
                <div key={h.id} className="history-item">
                  <div>
                    <span className="history-main">
                      {h.strategy_name} · {h.symbol}
                    </span>
                    <span className="history-meta">
                      {h.created_at ? h.created_at.slice(0, 16).replace("T", " ") : ""}
                      {" · "}
                      年化 {(h.metrics.annual_return ?? 0) * 100 >= 0 ? "+" : ""}
                      {((h.metrics.annual_return ?? 0) * 100).toFixed(1)}%
                    </span>
                  </div>
                  <button
                    className="btn btn-ghost"
                    disabled={running}
                    onClick={() => void executeBacktest(h.kind, h.params)}
                  >
                    重跑
                  </button>
                </div>
              ))}
            </div>
          </aside>
        )}
        {tab === "research" && (
          <MlModelsPanel
            models={mlModels}
            running={running}
            onRun={executeBacktest}
            onDelete={async (id) => {
              await deleteMlModelApi(id);
              await loadMlModels();
            }}
            onError={setError}
          />
        )}
      </div>

      {error && tab !== "overview" && (
        <div className="toast-note" role="status">
          <span>{error}</span>
          <button onClick={() => setError(null)} aria-label="关闭提示">
            ×
          </button>
        </div>
      )}
    </div>
  );
}
