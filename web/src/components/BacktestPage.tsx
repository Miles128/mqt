import {
  type BacktestResult,
  type Bar,
  type ParamScanResult,
  type RunInfo,
  type SavedStrategyInfo,
  type StrategyInfo,
  type SymbolStatus,
} from "../api";
import { KLineChart } from "./KLineChart";
import { LineChart } from "./LineChart";
import { MetricsStrip, MonthlyHeatmap, ParamHeatmap, TradesTable } from "./Results";
import { StrategyParamsForm } from "./StrategyParamsForm";

const pct = (value: number | null | undefined, digits = 1) =>
  value == null ? "—" : `${value >= 0 ? "+" : ""}${(value * 100).toFixed(digits)}%`;

function verdict(result: BacktestResult) {
  const annual = result.metrics.annual_return ?? 0;
  const drawdown = result.metrics.max_drawdown ?? 0;
  const sharpe = result.metrics.sharpe ?? 0;
  if (annual > 0.1 && drawdown > -0.25 && sharpe > 1) {
    return {
      tone: "good",
      title: `历史回测表现稳健（年化 ${pct(annual)}，最大回撤 ${pct(drawdown)}）`,
      body: "该策略在这只股票的历史走势中风险收益比良好。实盘或模拟盘跟踪时仍建议分批建仓。",
    };
  }
  if (annual > 0) {
    return {
      tone: "warn",
      title: `历史上有正收益（年化 ${pct(annual)}），但中途最大回撤达 ${pct(drawdown)}`,
      body: "虽然长期能赚钱，但遇到弱势行情回撤较大。建议结合主页「大盘判断」在指数站上年线时使用，或降低单票仓位。",
    };
  }
  return {
    tone: "bad",
    title: `该策略在这只股票上历史表现为亏损（年化 ${pct(annual)}）`,
    body: "说明这只股票的波动特征不适合当前策略（例如震荡股用了趋势策略），建议换上方其他策略再试。",
  };
}

export function BacktestPage({
  current,
  symbols,
  onSelectSymbol,
  status,
  bars,
  mas,
  onToggleMa,
  onRefreshCurrent,
  onRefreshFundamentals,
  busyData,
  fundamentalNote,
  strategies,
  userStrategies,
  selectedKind,
  selectedStrategy,
  running,
  params,
  fee,
  slippage,
  useBenchmark,
  result,
  paramScan,
  scanning,
  history,
  historyTotal,
  onLoadMoreHistory,
  backtestStart,
  backtestEnd,
  initCash,
  executionConstraints,
  saveRun,
  onBacktestStart,
  onBacktestEnd,
  onInitCash,
  onExecutionConstraints,
  onSaveRun,
  onSelect,
  onParamChange,
  onFee,
  onSlippage,
  onBenchmark,
  onRun,
  onRescan,
}: {
  current: string;
  symbols?: SymbolStatus[];
  onSelectSymbol?: (symbol: string) => void;
  status: SymbolStatus | null;
  bars: Bar[];
  mas: number[];
  onToggleMa: (period: number) => void;
  onRefreshCurrent: () => Promise<void>;
  onRefreshFundamentals: () => Promise<void>;
  busyData: boolean;
  fundamentalNote: string | null;
  strategies: StrategyInfo[];
  userStrategies: SavedStrategyInfo[];
  selectedKind: string | null;
  selectedStrategy: StrategyInfo | null;
  running: boolean;
  params: Record<string, number | boolean | string>;
  fee: string;
  slippage: string;
  useBenchmark: boolean;
  result: BacktestResult | null;
  paramScan: ParamScanResult | null;
  scanning: boolean;
  history: RunInfo[];
  historyTotal: number;
  onLoadMoreHistory: () => void;
  backtestStart: string;
  backtestEnd: string;
  initCash: string;
  executionConstraints: boolean;
  saveRun: boolean;
  onBacktestStart: (value: string) => void;
  onBacktestEnd: (value: string) => void;
  onInitCash: (value: string) => void;
  onExecutionConstraints: (value: boolean) => void;
  onSaveRun: (value: boolean) => void;
  onSelect: (kind: string) => void;
  onParamChange: (key: string, value: number | boolean | string) => void;
  onFee: (value: string) => void;
  onSlippage: (value: string) => void;
  onBenchmark: (value: boolean) => void;
  onRun: (kind: string, params: Record<string, number | boolean | string>) => void;
  onRescan: () => void;
}) {
  const last = bars.length > 0 ? bars[bars.length - 1] : null;
  const prev = bars.length > 1 ? bars[bars.length - 2] : null;
  const changePct =
    last && prev && prev.close > 0 ? ((last.close - prev.close) / prev.close) * 100 : null;
  const stockTitle = status?.name ? `${status.name} (${current})` : current;
  const judged = result ? verdict(result) : null;

  return (
    <div className="stock-workbench">
      {/* ── 顶部：当前股票行情概览 + 均线开关 + 补数操作 ── */}
      <header className="stock-topbar">
        <div className="stock-identity">
          <h2>{stockTitle}</h2>
          {last && (
            <div className="quote-inline">
              <span className={`quote-price ${changePct !== null && changePct >= 0 ? "up" : "down"}`}>
                ¥{last.close.toFixed(2)}
              </span>
              <span className={`quote-chg ${changePct !== null && changePct >= 0 ? "up" : "down"}`}>
                {changePct !== null ? `${changePct >= 0 ? "+" : ""}${changePct.toFixed(2)}%` : "--"}
              </span>
              <span className="muted small">
                {status ? `${status.first_date} ~ ${status.last_date}（${status.bar_count} 日）` : ""}
              </span>
            </div>
          )}
        </div>

        <label className="stock-picker-mobile">
          <span className="sr-only">切换股票</span>
          <select
            aria-label="切换股票"
            value={current}
            onChange={(e) => onSelectSymbol?.(e.target.value)}
          >
            {!symbols?.some((s) => s.symbol === current) && (
              <option value={current}>{stockTitle}</option>
            )}
            {symbols?.map((s) => (
              <option key={s.symbol} value={s.symbol}>
                {s.name ? `${s.name} · ${s.symbol}` : s.symbol}
              </option>
            ))}
          </select>
        </label>

        <div className="stock-toolbar">
          <div className="ma-inline-group" aria-label="均线开关">
            <span className="muted small">均线：</span>
            {[5, 10, 20, 60].map((p) => (
              <label key={p} className="ma-chip">
                <input type="checkbox" checked={mas.includes(p)} onChange={() => onToggleMa(p)} />
                <span>MA{p}</span>
              </label>
            ))}
          </div>
          <button className="btn btn-ghost" disabled={busyData} onClick={() => void onRefreshCurrent()}>
            {busyData ? "更新中…" : "更新行情"}
          </button>
          <button
            className="btn btn-ghost"
            disabled={busyData}
            onClick={() => void onRefreshFundamentals()}
            title="更新市盈率、市净率与财报数据"
          >
            更新估值
          </button>
          {fundamentalNote && <span className="muted small">{fundamentalNote}</span>}
        </div>
      </header>

      {/* ── 上半区：日 K 线走势图 ── */}
      <section className="kline-card">
        <KLineChart bars={bars} symbol={current} mas={mas} />
      </section>

      {/* ── 下半区：买卖策略回测 ── */}
      <section className="strategy-workbench">
        <div className="strategy-bar-card">
          <div className="strategy-bar-top">
            <div>
              <div className="eyebrow">策略验证</div>
              <h3>在这只股票上测试买卖规则：过去这么做能赚钱吗？</h3>
            </div>
            <div className="strategy-run-actions">
              <button
                className="btn btn-solid"
                disabled={running || !selectedStrategy}
                onClick={() => void onRun(selectedKind ?? "", params)}
              >
                {running ? "正在回测…" : `立即回测 · ${selectedStrategy?.name ?? ""}`}
              </button>
            </div>
          </div>

          <div className="strategy-pills" role="tablist" aria-label="选择回测策略">
            {strategies.map((s) => (
              <button
                key={s.kind}
                role="tab"
                aria-selected={s.kind === selectedKind}
                className={`strategy-pill${s.kind === selectedKind ? " active" : ""}`}
                onClick={() => onSelect(s.kind)}
              >
                <b>{s.name}</b>
                <span>{s.description}</span>
              </button>
            ))}
          </div>

          {userStrategies.length > 0 && (
            <div className="user-strategy-row">
              <span className="muted small">我的自定义策略：</span>
              {userStrategies.map((u) => (
                <button
                  key={u.id}
                  className="btn btn-ghost"
                  disabled={running}
                  onClick={() =>
                    onRun("rule", { entry_expr: u.entry_expr, exit_expr: u.exit_expr })
                  }
                >
                  回测「{u.name}」
                </button>
              ))}
            </div>
          )}

          <div className="strategy-drawers">
            <details className="advanced-block">
              <summary>微调策略参数与手续费（默认已配好，新手可跳过）</summary>
              <div className="drawer-grid">
                <div>
                  <StrategyParamsForm
                    strategy={selectedStrategy}
                    params={params}
                    onChange={onParamChange}
                  />
                </div>
                <div className="form">
                  <label className="field">
                    <span className="field-label">单向手续费率</span>
                    <input
                      type="number"
                      step="0.0001"
                      min="0"
                      value={fee}
                      onChange={(e) => onFee(e.target.value)}
                    />
                  </label>
                  <label className="field">
                    <span className="field-label">滑点</span>
                    <input
                      type="number"
                      step="0.0001"
                      min="0"
                      value={slippage}
                      onChange={(e) => onSlippage(e.target.value)}
                    />
                  </label>
                  <label className="field checkbox-field">
                    <input
                      type="checkbox"
                      checked={useBenchmark}
                      onChange={(e) => onBenchmark(e.target.checked)}
                    />
                    <span>与沪深 300 指数对比</span>
                  </label>
                </div>
              </div>
              <div className="backtest-options form">
                <div className="form-row">
                  <label className="field">
                    <span className="field-label">回测起始日（可选）</span>
                    <input
                      type="date"
                      value={backtestStart}
                      onChange={(e) => onBacktestStart(e.target.value)}
                    />
                  </label>
                  <label className="field">
                    <span className="field-label">回测结束日（可选）</span>
                    <input
                      type="date"
                      value={backtestEnd}
                      onChange={(e) => onBacktestEnd(e.target.value)}
                    />
                  </label>
                  <label className="field">
                    <span className="field-label">初始资金</span>
                    <input
                      type="number"
                      min={1000}
                      step={10000}
                      value={initCash}
                      onChange={(e) => onInitCash(e.target.value)}
                    />
                  </label>
                </div>
                <div className="form-row">
                  <label className="field checkbox-field">
                    <input
                      type="checkbox"
                      checked={executionConstraints}
                      onChange={(e) => onExecutionConstraints(e.target.checked)}
                    />
                    <span>启用执行约束（涨跌停 / 停牌 / 整手）</span>
                  </label>
                  <label className="field checkbox-field">
                    <input
                      type="checkbox"
                      checked={saveRun}
                      onChange={(e) => onSaveRun(e.target.checked)}
                    />
                    <span>保存到运行历史</span>
                  </label>
                </div>
              </div>
            </details>

            {history.length > 0 && (
              <details className="advanced-block">
                <summary>最近回测记录（{history.length}/{historyTotal} 条）</summary>
                <div className="history-compact-list">
                  {history.slice(0, 8).map((item) => (
                    <div key={item.id} className="history-item">
                      <div>
                        <span className="history-main">
                          {item.strategy_name} · {item.symbol}
                        </span>
                        <span className="history-meta">
                          年化 {pct(item.metrics.annual_return)} · 回撤{" "}
                          {pct(item.metrics.max_drawdown)}
                        </span>
                      </div>
                      <button
                        className="btn btn-ghost"
                        disabled={running}
                        onClick={() => onRun(item.kind, item.params)}
                      >
                        重跑
                      </button>
                    </div>
                  ))}
                </div>
                {history.length < historyTotal && (
                  <button className="btn btn-ghost" onClick={onLoadMoreHistory}>
                    加载更多回测记录
                  </button>
                )}
              </details>
            )}
          </div>
        </div>

        {/* ── 回测结果展示区 ── */}
        {!result && (
          <div className="backtest-empty-hint">
            <span>点选上方任意策略（如「双均线」），点击右侧「立即回测」，即可查看在 {stockTitle} 上的历史盈亏与净值曲线。</span>
          </div>
        )}

        {result && judged && (
          <div className="backtest-result-stack">
            <div className={`plain-verdict ${judged.tone}`}>
              <div className="verdict-row">
                <div>
                  <b>{judged.title}</b>
                  <span>
                    {result.strategy_name} · 标的 {result.symbol} · 区间 {result.start} ~ {result.end}
                    {" · "}执行约束 {result.execution_constraints ? "开启" : "关闭"}
                  </span>
                </div>
                <button
                  className="btn btn-ghost"
                  disabled={scanning || result.kind === "ml"}
                  onClick={onRescan}
                  title="自动测试多组邻近参数，检验策略是否只是碰巧某组参数赚钱"
                >
                  {scanning ? "扫描中…" : "检验参数稳定性"}
                </button>
              </div>
              <span>{judged.body}</span>
            </div>

            <MetricsStrip result={result} compact />
            {paramScan && <ParamHeatmap scan={paramScan} />}

            <div className="result-charts-grid">
              <LineChart
                title="净值曲线：1 元本金按该策略买卖最终变成多少"
                series={[
                  { name: "策略净值", data: result.equity, color: "var(--accent)" },
                  ...(result.benchmark_equity.length > 0
                    ? [
                        {
                          name: `沪深300基准`,
                          data: result.benchmark_equity,
                          color: "var(--muted)",
                        },
                      ]
                    : []),
                ]}
              />
              <LineChart
                title="水下回撤：任意时刻从最高点跌了多少"
                area={{ name: "回撤", data: result.drawdown, color: "var(--bad)" }}
                series={[]}
              />
            </div>

            <MonthlyHeatmap monthly={result.monthly} />
            <details className="advanced-block">
              <summary>展开历史每笔买卖明细（共 {result.trades.length} 笔交易）</summary>
              <TradesTable trades={result.trades} />
            </details>
          </div>
        )}
      </section>
    </div>
  );
}
