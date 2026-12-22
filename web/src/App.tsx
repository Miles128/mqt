import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  deleteMlModel as deleteMlModelApi,
  getBars,
  getBacktestHistory,
  getFactors,
  getMlModels,
  getStrategies,
  getWarehouseStatus,
  rebalancePaper,
  refreshFundamentals as refreshFundamentalsApi,
  refreshSymbol,
  runBacktest,
  scanBacktest,
  type BacktestResult,
  type ParamScanResult,
} from "./api";
import { BacktestPage } from "./components/BacktestPage";
import { Glossary } from "./components/Glossary";
import { Overview } from "./components/Overview";
import { ResearchTab } from "./components/ResearchTab";
import { Sidebar } from "./components/Sidebar";
import { StrategyTab } from "./components/StrategyTab";
import { SystemPanel } from "./components/SystemPanel";
import { TradeWorkspace } from "./components/TradeWorkspace";

const TABS = [
  { key: "today", label: "今日建议" },
  { key: "stock", label: "看盘与回测" },
  { key: "trade", label: "模拟盘与选股" },
  { key: "research", label: "因子实验室" },
  { key: "studio", label: "策略与因子" },
] as const;

type TabKey = (typeof TABS)[number]["key"];

export default function App() {
  const queryClient = useQueryClient();
  const [current, setCurrent] = useState<string>("600519");
  const [mas, setMas] = useState<number[]>([5, 10, 20]);
  const [tab, setTab] = useState<TabKey>("today");
  const [glossaryOpen, setGlossaryOpen] = useState(false);
  const [systemOpen, setSystemOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [fundamentalNote, setFundamentalNote] = useState<string | null>(null);

  const [selectedKind, setSelectedKind] = useState<string | null>(null);
  const [params, setParams] = useState<Record<string, number | boolean | string>>({});
  const [fee, setFee] = useState("0.0003");
  const [slippage, setSlippage] = useState("0");
  const [useBenchmark, setUseBenchmark] = useState(true);
  const [backtestStart, setBacktestStart] = useState("");
  const [backtestEnd, setBacktestEnd] = useState("");
  const [initCash, setInitCash] = useState("100000");
  const [executionConstraints, setExecutionConstraints] = useState(true);
  const [saveRun, setSaveRun] = useState(true);
  const [historyLimit, setHistoryLimit] = useState(20);
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [running, setRunning] = useState(false);
  const [screenerSymbols, setScreenerSymbols] = useState<string[]>([]);
  const [portfolioWeights, setPortfolioWeights] = useState<Record<string, number>>({});
  const [paramScan, setParamScan] = useState<ParamScanResult | null>(null);
  const [scanning, setScanning] = useState(false);

  const statusQuery = useQuery({ queryKey: ["warehouse-status"], queryFn: getWarehouseStatus });
  const barsQuery = useQuery({ queryKey: ["bars", current], queryFn: () => getBars(current) });
  const strategiesQuery = useQuery({ queryKey: ["strategies"], queryFn: getStrategies });
  const factorsQuery = useQuery({ queryKey: ["factors"], queryFn: getFactors });
  const mlQuery = useQuery({ queryKey: ["ml-models"], queryFn: getMlModels });
  const historyQuery = useQuery({
    queryKey: ["backtest-history", historyLimit],
    queryFn: () => getBacktestHistory(historyLimit),
  });

  const symbols = statusQuery.data?.warehouse ?? [];
  const bars = barsQuery.data?.bars ?? [];
  const strategies = strategiesQuery.data?.builtin ?? [];
  const userStrategies = strategiesQuery.data?.user ?? [];
  const factors = factorsQuery.data?.factors ?? [];
  const mlModels = mlQuery.data?.models ?? [];
  const history = historyQuery.data?.runs ?? [];
  const historyTotal = historyQuery.data?.total ?? history.length;

  const loadError =
    statusQuery.error ?? barsQuery.error ?? strategiesQuery.error ??
    factorsQuery.error ?? mlQuery.error;

  useEffect(() => {
    if (loadError) setError((loadError as Error).message);
  }, [loadError]);

  useEffect(() => {
    if (symbols.length === 0) return;
    setCurrent((c) => (symbols.some((s) => s.symbol === c) ? c : symbols[0].symbol));
  }, [symbols]);

  useEffect(() => {
    if (strategies.length > 0) setSelectedKind((k) => k ?? strategies[0].kind);
  }, [strategies]);

  const selectedStrategy = useMemo(
    () => strategies.find((s) => s.kind === selectedKind) ?? null,
    [strategies, selectedKind],
  );

  const status = useMemo(() => symbols.find((s) => s.symbol === current) ?? null, [symbols, current]);

  const loadStatus = () => queryClient.invalidateQueries({ queryKey: ["warehouse-status"] });
  const loadBars = (symbol: string) => queryClient.invalidateQueries({ queryKey: ["bars", symbol] });
  const loadFactors = () => queryClient.invalidateQueries({ queryKey: ["factors"] });
  const loadStrategies = () => queryClient.invalidateQueries({ queryKey: ["strategies"] });
  const loadMlModels = () => queryClient.invalidateQueries({ queryKey: ["ml-models"] });
  const loadHistory = () => queryClient.invalidateQueries({ queryKey: ["backtest-history"] });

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
      for (const s of symbols.slice(0, 30)) await refreshSymbol(s.symbol);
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
        start: backtestStart.trim() || undefined,
        end: backtestEnd.trim() || undefined,
        init_cash: Number(initCash) || 100_000,
        execution_constraints: executionConstraints,
        save: saveRun,
      });
      setResult(r);
      setParamScan(null);
      setTab("stock");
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

  const handleInspectSymbol = (symbol: string) => {
    setCurrent(symbol);
    setTab("stock");
  };

  const handleApplyPicksToPaper = async (weights: Record<string, number>) => {
    setPortfolioWeights(weights);
    setScreenerSymbols(Object.keys(weights));
    setTab("trade");
    try {
      const updated = await rebalancePaper(weights);
      queryClient.setQueryData(["paper"], updated);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const showSidebar = tab === "stock";
  const shellClass = [
    "shell",
    showSidebar ? "has-sidebar" : "",
    tab === "today" ? "is-overview" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className="app mode-simple">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">M</span>
          <div className="brand-text">
            <b>MQT</b>
            <span>A 股量化决策助手</span>
          </div>
        </div>

        <nav className="mainnav" aria-label="主导航">
          {TABS.map((t) => (
            <button
              key={t.key}
              className={`mainnav-item${tab === t.key ? " active" : ""}`}
              onClick={() => setTab(t.key)}
              aria-current={tab === t.key ? "page" : undefined}
            >
              {t.label}
            </button>
          ))}
        </nav>

        <div className="topbar-actions">
          <button className="topbar-link" onClick={() => setSystemOpen(true)}>
            数据与系统
          </button>
          <button className="topbar-link" onClick={() => setGlossaryOpen(true)}>
            白话术语表
          </button>
          <span className="topbar-meta">{symbols.length.toLocaleString()} 只股票已入库</span>
        </div>
      </header>

      <div className={shellClass}>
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

        <main className={`center${tab === "today" ? " ov-center" : ""}`}>
          {tab === "today" && (
            <Overview
              onError={setError}
              onInspectSymbol={handleInspectSymbol}
              onApplyPicksToPaper={(w) => void handleApplyPicksToPaper(w)}
            />
          )}

          {tab === "stock" && (
            <BacktestPage
              current={current}
              symbols={symbols}
              onSelectSymbol={setCurrent}
              status={status}
              bars={bars}
              mas={mas}
              onToggleMa={toggleMa}
              onRefreshCurrent={handleRefreshCurrent}
              onRefreshFundamentals={handleRefreshFundamentals}
              busyData={busy}
              fundamentalNote={fundamentalNote}
              strategies={strategies}
              userStrategies={userStrategies}
              selectedKind={selectedKind}
              selectedStrategy={selectedStrategy}
              running={running}
              params={params}
              fee={fee}
              slippage={slippage}
              useBenchmark={useBenchmark}
              result={result}
              paramScan={paramScan}
              scanning={scanning}
              history={history}
              historyTotal={historyTotal}
              onLoadMoreHistory={() => setHistoryLimit((n) => Math.min(200, n + 20))}
              onSelect={setSelectedKind}
              onParamChange={(key, value) => setParams((p) => ({ ...p, [key]: value }))}
              onFee={setFee}
              onSlippage={setSlippage}
              onBenchmark={setUseBenchmark}
              backtestStart={backtestStart}
              backtestEnd={backtestEnd}
              initCash={initCash}
              executionConstraints={executionConstraints}
              saveRun={saveRun}
              onBacktestStart={setBacktestStart}
              onBacktestEnd={setBacktestEnd}
              onInitCash={setInitCash}
              onExecutionConstraints={setExecutionConstraints}
              onSaveRun={setSaveRun}
              onRun={executeBacktest}
              onRescan={() => void executeScan()}
            />
          )}

          {tab === "trade" && (
            <TradeWorkspace
              factors={factors}
              warehouseSymbols={symbols}
              symbols={screenerSymbols}
              weights={portfolioWeights}
              onPicks={setScreenerSymbols}
              onWeights={setPortfolioWeights}
              onInspectSymbol={handleInspectSymbol}
              onError={setError}
            />
          )}

          {tab === "studio" && (
            <StrategyTab
              strategies={strategies}
              userStrategies={userStrategies}
              factors={factors}
              selectedKind={selectedKind}
              current={current}
              running={running}
              onSelect={setSelectedKind}
              onRun={(kind, params) => void executeBacktest(kind, params)}
              onReloadStrategies={loadStrategies}
              onReloadFactors={loadFactors}
              onError={setError}
            />
          )}

          {tab === "research" && (
            <ResearchTab
              current={current}
              factors={factors}
              running={running}
              models={mlModels}
              onError={setError}
              onRunMl={executeBacktest}
              onReloadFactors={loadFactors}
              onDeleteModel={async (id) => {
                await deleteMlModelApi(id);
                await loadMlModels();
              }}
            />
          )}
        </main>
      </div>

      <Glossary open={glossaryOpen} onClose={() => setGlossaryOpen(false)} />
      <SystemPanel open={systemOpen} onClose={() => setSystemOpen(false)} />

      {error && tab !== "today" && (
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
