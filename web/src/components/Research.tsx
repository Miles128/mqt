import { useState } from "react";
import {
  comboBacktest,
  createFactor,
  crossIc,
  crossMl,
  discoverFactors,
  getMarketStatus,
  getMiningTask,
  refreshAllBoards,
  refreshUniverse,
  runFactorIc,
  sectorRotation,
  startMarketDownload,
  trainMl,
  type ComboResult,
  type CrossIcResult,
  type CrossIcRow,
  type CrossMlResult,
  type DiscoveryCandidate,
  type IcReport,
  type MarketStatus,
  type MiningTaskInfo,
  type MlReport,
  type RotationRow,
} from "../api";
import { LineChart } from "./LineChart";

/* ── 挖掘任务轮询 ── */

async function pollMiningTask(taskId: number, onError: (msg: string) => void): Promise<MiningTaskInfo> {
  const delay = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
  for (let attempt = 0; attempt < 900; attempt++) {
    await delay(2000);
    const task = await getMiningTask(taskId);
    if (task.status === "done" || task.status === "failed") return task;
  }
  onError("挖掘任务超时（30 分钟）");
  return getMiningTask(taskId);
}

/* ── 全量挖掘 ── */

export function MiningTab({ onError }: { onError: (msg: string) => void }) {
  const [status, setStatus] = useState<MarketStatus | null>(null);
  const [maxStocks, setMaxStocks] = useState("600");
  const [horizon, setHorizon] = useState("20");
  const [start, setStart] = useState("20230101");
  const [fundamentalCols, setFundamentalCols] = useState("");
  const [ranking, setRanking] = useState<CrossIcRow[]>([]);
  const [screened, setScreened] = useState(0);
  const [cacheInfo, setCacheInfo] = useState<string | null>(null);
  const [mlResult, setMlResult] = useState<CrossMlResult | null>(null);
  const [comboResult, setComboResult] = useState<ComboResult | null>(null);
  const [topNFactors, setTopNFactors] = useState("10");
  const [topK, setTopK] = useState("20");
  const [fee, setFee] = useState("0.0003");
  const [busy, setBusy] = useState<"universe" | "download" | "ic" | "ml" | "combo" | null>(null);

  const loadStatus = async () => {
    try {
      setStatus(await getMarketStatus());
    } catch (e) {
      onError((e as Error).message);
    }
  };

  const doRefreshUniverse = async () => {
    setBusy("universe");
    try {
      const r = await refreshUniverse();
      const extra = r.delisted.length > 0 ? `，疑似退市 ${r.delisted.length} 只` : "";
      onError(`股票池刷新完成：共 ${r.total} 只（新增 ${r.added}，改名 ${r.renamed}${extra}）`);
      await loadStatus();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const doDownload = async (mode: "missing" | "update" = "missing") => {
    setBusy("download");
    try {
      const r = await startMarketDownload(6, mode);
      onError(
        mode === "update"
          ? `增量更新已启动（${r.task?.total ?? "?"} 只，补最新行情）`
          : `全市场下载已启动（${r.task?.total ?? "?"} 只，约 7-10 分钟，可在本页查看进度）`,
      );
      await loadStatus();
      window.setTimeout(() => void loadStatus(), 3000);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const doMine = async (refresh = false) => {
    setBusy("ic");
    try {
      const { task_id } = await crossIc({
        max_stocks: Number(maxStocks) || 600,
        horizon: Number(horizon) || 20,
        start: start.trim() || undefined,
        refresh,
        fundamental_cols: parseCols(fundamentalCols),
      });
      const task = await pollMiningTask(task_id, onError);
      if (task.status === "failed") {
        onError(task.message || "挖掘任务失败");
        return;
      }
      const r = task.result as CrossIcResult | null;
      if (!r) {
        onError("挖掘任务无结果");
        return;
      }
      setRanking(r.ranking);
      setScreened(r.screened);
      setCacheInfo(formatCache(r.cache, r.symbols));
      const excluded = r.excluded_factors ?? [];
      onError(
        `挖掘完成：${r.symbols} 只股票 × ${r.horizon} 日预测，筛出 ${r.screened} 个有效因子` +
          (excluded.length > 0
            ? `；已排除 ${excluded.length} 个需基本面列的因子（勾选基本面列后启用）`
            : ""),
      );
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const doMl = async () => {
    if (ranking.length < 3) {
      onError("请先运行因子挖掘，用 Top 因子作为特征");
      return;
    }
    setBusy("ml");
    try {
      const features = ranking.slice(0, 8).map((r) => r.factor);
      const { task_id } = await crossMl({
        features,
        max_stocks: Number(maxStocks) || 600,
        horizon: Number(horizon) || 20,
        start: start.trim() || undefined,
        top_k: 20,
        fundamental_cols: parseCols(fundamentalCols),
      });
      const task = await pollMiningTask(task_id, onError);
      if (task.status === "failed") {
        onError(task.message || "截面 ML 失败");
        return;
      }
      const r = task.result as CrossMlResult | null;
      if (!r) {
        onError("截面 ML 无结果");
        return;
      }
      setMlResult(r);
      onError(`截面 ML 完成：样本 ${r.samples}，测试段 IC ${r.test_ic}`);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const doCombo = async () => {
    if (ranking.length < 3) {
      onError("请先运行因子挖掘");
      return;
    }
    setBusy("combo");
    try {
      const { task_id } = await comboBacktest({
        top_n_factors: Number(topNFactors) || 10,
        max_stocks: Number(maxStocks) || 600,
        horizon: Number(horizon) || 20,
        start: start.trim() || undefined,
        top_k: Number(topK) || 20,
        fee: Number(fee) || 0,
      });
      const task = await pollMiningTask(task_id, onError);
      if (task.status === "failed") {
        onError(task.message || "组合回测失败");
        return;
      }
      const r = task.result as ComboResult | null;
      if (!r) {
        onError("组合回测无结果");
        return;
      }
      setComboResult(r);
      onError(`组合回测完成：${r.months} 期月度调仓，年化 ${(r.metrics.annual_return * 100).toFixed(1)}%`);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const parseCols = (text: string) =>
    text
      .split(/[,，\s]+/)
      .map((c) => c.trim())
      .filter(Boolean);

  const formatCache = (c: { hit: number; computed: number; cached_at: string | null }, total: number) => {
    if (c.computed === 0 && c.hit === total) {
      return `缓存命中 ${c.hit}/${total} 只 · ${(c.cached_at ?? "").slice(0, 16).replace("T", " ")}`;
    }
    if (c.hit === 0 && c.computed === total) return "全新计算（未命中缓存）";
    return `缓存命中 ${c.hit} 只 · 重算 ${c.computed} 只`;
  };

  const task = status?.task;
  const taskRunning = task?.status === "running";
  const taskPct = task && task.total > 0 ? Math.round((task.done / task.total) * 100) : 0;

  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="list-head">
          <span className="muted">
            全市场：{status?.with_bars ?? 0}/{status?.total ?? 0} 只有数据
            {taskRunning && ` · 下载中 ${taskPct}%（${task.done}/${task.total}）`}
          </span>
          <div className="form-row">
            <button className="btn btn-ghost" disabled={busy !== null} onClick={() => void doRefreshUniverse()}>
              {busy === "universe" ? "刷新中…" : "刷新股票池"}
            </button>
            <button className="btn btn-ghost" disabled={busy !== null || taskRunning} onClick={() => void doDownload("update")}>
              增量更新行情
            </button>
            <button className="btn" disabled={busy !== null || taskRunning} onClick={() => void doDownload("missing")}>
              {taskRunning ? "下载中…" : "下载全市场日线"}
            </button>
          </div>
        </div>
        {taskRunning && (
          <div className="progress-track">
            <div className="progress-fill" style={{ width: `${taskPct}%` }} />
          </div>
        )}
        {task && !taskRunning && task.message && <div className="muted small">{task.message}</div>}
      </div>

      <div className="card-form form">
        <div className="muted small">
          因子挖掘：月末截面 IC（全市场因子值 vs 未来 {horizon} 日收益的秩相关），75 个因子并行扫描，
          |IC|≥0.02 且稳定（ICIR）为有效；重复参数直接命中缓存秒回
        </div>
        <div className="form-row">
          <label className="field">
            <span className="field-label">股票数上限</span>
            <input type="number" min={50} max={5000} value={maxStocks} onChange={(e) => setMaxStocks(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">预测期（日）</span>
            <input type="number" min={5} max={120} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">起始日期</span>
            <input value={start} onChange={(e) => setStart(e.target.value)} placeholder="20230101" />
          </label>
          <label className="field">
            <span className="field-label">基本面列（逗号分隔）</span>
            <input
              value={fundamentalCols}
              onChange={(e) => setFundamentalCols(e.target.value)}
              placeholder="如 total_mv,pe_ttm,eps"
            />
          </label>
          <button className="btn" disabled={busy !== null} onClick={() => void doMine(false)}>
            {busy === "ic" ? "挖掘中（约 1-2 分钟）…" : "全量因子挖掘"}
          </button>
          <button className="btn btn-ghost" disabled={busy !== null} onClick={() => void doMine(true)}>
            强制重算
          </button>
          <button className="btn" disabled={busy !== null || ranking.length < 3} onClick={() => void doMl()}>
            {busy === "ml" ? "训练中…" : "截面 ML（Top 因子）"}
          </button>
        </div>
        {cacheInfo && <div className="muted small">面板缓存：{cacheInfo}</div>}
      </div>

      {ranking.length > 0 && (
        <div className="chart-card">
          <div className="chart-card-title">有效因子排名（{screened} 个 · 按 |IC|）</div>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>因子</th>
                  <th>名称</th>
                  <th>类别</th>
                  <th className="num">IC 均值</th>
                  <th className="num">ICIR</th>
                  <th className="num">正占比</th>
                  <th className="num">期数</th>
                </tr>
              </thead>
              <tbody>
                {ranking.map((r, i) => (
                  <tr key={r.factor} className={i < 5 ? "row-highlight" : undefined}>
                    <td>{i + 1}</td>
                    <td>{r.factor}</td>
                    <td>{r.name}</td>
                    <td>{r.category}/{r.group}</td>
                    <td className={`num ${r.ic_mean >= 0 ? "up" : "down"}`}>{r.ic_mean.toFixed(4)}</td>
                    <td className="num">{r.ic_ir.toFixed(2)}</td>
                    <td className="num">{(r.ic_positive_ratio * 100).toFixed(0)}%</td>
                    <td className="num">{r.samples}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {ranking.length > 0 && (
        <div className="card-form form">
          <div className="muted small">
            组合回测：ICIR 加权打分（负 ICIR 自动反向）→ 每月末选 Top{topK} 等权持有 → 含换手双边成本（手续费+滑点）
          </div>
          <div className="form-row">
            <label className="field">
              <span className="field-label">Top 因子数</span>
              <input type="number" min={3} max={30} value={topNFactors} onChange={(e) => setTopNFactors(e.target.value)} />
            </label>
            <label className="field">
              <span className="field-label">持股数</span>
              <input type="number" min={5} max={100} value={topK} onChange={(e) => setTopK(e.target.value)} />
            </label>
            <label className="field">
              <span className="field-label">手续费（双边×2）</span>
              <input type="number" step="0.0001" min={0} max={0.01} value={fee} onChange={(e) => setFee(e.target.value)} />
            </label>
            <button className="btn" disabled={busy !== null} onClick={() => void doCombo()}>
              {busy === "combo" ? "回测中…" : "ICIR 加权组合回测"}
            </button>
          </div>
        </div>
      )}

      {comboResult && (
        <>
          <div className="metric-strip">
            <div className="metric">
              <div className="metric-label">组合年化</div>
              <div className={`metric-value ${comboResult.metrics.annual_return >= 0 ? "up" : "down"}`}>
                {(comboResult.metrics.annual_return * 100).toFixed(1)}%
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">超额年化</div>
              <div className={`metric-value ${comboResult.metrics.excess_annual >= 0 ? "up" : "down"}`}>
                {(comboResult.metrics.excess_annual * 100).toFixed(1)}%
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">最大回撤</div>
              <div className={`metric-value ${comboResult.metrics.max_drawdown <= 0 ? "down" : ""}`}>
                {(comboResult.metrics.max_drawdown * 100).toFixed(1)}%
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">夏普（月频）</div>
              <div className="metric-value">{comboResult.metrics.sharpe.toFixed(2)}</div>
            </div>
            <div className="metric">
              <div className="metric-label">月胜率 / 跑赢基准</div>
              <div className="metric-value">
                {(comboResult.metrics.win_rate * 100).toFixed(0)}% /{" "}
                {(comboResult.metrics.beat_ratio * 100).toFixed(0)}%
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">平均月换手</div>
              <div className="metric-value">{(comboResult.metrics.avg_turnover * 100).toFixed(0)}%</div>
            </div>
          </div>
          <LineChart
            title={`月度调仓组合净值（Top${comboResult.top_k} · ${comboResult.months} 期）`}
            series={[
              { name: "组合", data: comboResult.equity, color: "#3b9eff" },
              { name: "全市场等权", data: comboResult.benchmark_equity, color: "#c9a227" },
            ]}
          />
          <div className="chart-card">
            <div className="chart-card-title">ICIR 权重（负值 = 反向因子）</div>
            <div className="quantile-bars">
              {Object.entries(comboResult.weights)
                .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
                .map(([key, weight]) => (
                  <div key={key} className="quantile-row">
                    <span className="quantile-label">{key}</span>
                    <div className="quantile-track">
                      <div
                        className={`quantile-fill${weight >= 0 ? " up-bg" : " down-bg"}`}
                        style={{ width: `${Math.min(Math.abs(weight) * 300, 100)}%` }}
                      />
                    </div>
                    <span className={`num ${weight >= 0 ? "up" : "down"}`}>{weight.toFixed(3)}</span>
                  </div>
                ))}
            </div>
          </div>
          <div className="chart-card">
            <div className="chart-card-title">月度明细（Top 持仓）</div>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>月份</th>
                    <th className="num">组合收益</th>
                    <th className="num">基准</th>
                    <th className="num">换手</th>
                    <th>Top 持仓</th>
                  </tr>
                </thead>
                <tbody>
                  {comboResult.monthly.map((m) => (
                    <tr key={m.date}>
                      <td>{m.date}</td>
                      <td className={`num ${m.combo >= 0 ? "up" : "down"}`}>{(m.combo * 100).toFixed(2)}%</td>
                      <td className={`num ${m.benchmark >= 0 ? "up" : "down"}`}>{(m.benchmark * 100).toFixed(2)}%</td>
                      <td className="num">{(m.turnover * 100).toFixed(0)}%</td>
                      <td className="expr-line">{m.top.join(" · ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}

      {mlResult && (
        <>
          <div className="metric-strip">
            <div className="metric">
              <div className="metric-label">测试段 IC</div>
              <div className={`metric-value ${mlResult.test_ic >= 0.03 ? "up" : mlResult.test_ic <= -0.03 ? "down" : ""}`}>
                {mlResult.test_ic.toFixed(4)}
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">Top{mlResult.top_k} 未来收益</div>
              <div className={`metric-value ${mlResult.top_avg_forward >= 0 ? "up" : "down"}`}>
                {(mlResult.top_avg_forward * 100).toFixed(2)}%
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">Bottom{mlResult.top_k}</div>
              <div className={`metric-value ${mlResult.bottom_avg_forward >= 0 ? "up" : "down"}`}>
                {(mlResult.bottom_avg_forward * 100).toFixed(2)}%
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">多空价差</div>
              <div className={`metric-value ${mlResult.spread >= 0 ? "up" : "down"}`}>
                {(mlResult.spread * 100).toFixed(2)}%
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">样本</div>
              <div className="metric-value">{mlResult.samples.toLocaleString()}</div>
            </div>
          </div>
          <div className="chart-card">
            <div className="chart-card-title">特征重要性（跨股票 GBM）</div>
            <div className="quantile-bars">
              {mlResult.importance.map((i) => (
                <div key={i.feature} className="quantile-row">
                  <span className="quantile-label">{i.feature}</span>
                  <div className="quantile-track">
                    <div
                      className="quantile-fill accent-bg"
                      style={{ width: `${(i.importance / (mlResult.importance[0]?.importance || 1)) * 100}%` }}
                    />
                  </div>
                  <span className="num">{i.importance.toFixed(3)}</span>
                </div>
              ))}
            </div>
          </div>
        </>
      )}
    </div>
  );
}

/* ── 行业轮动 ── */

export function RotationTab({ onError }: { onError: (msg: string) => void }) {
  const [horizon, setHorizon] = useState("20");
  const [rows, setRows] = useState<RotationRow[]>([]);
  const [asOf, setAsOf] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (h?: number) => {
    setBusy(true);
    try {
      const r = await sectorRotation(h ?? (Number(horizon) || 20));
      setRows(r.ranking);
      setAsOf(r.as_of);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const refreshData = async () => {
    setBusy(true);
    try {
      const r = await refreshAllBoards();
      onError(`已刷新 ${r.refreshed}/${r.boards} 个行业板块`);
      await run();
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
          东财一级行业板块 · 动量 = N 日涨幅排名（做多 Top、回避 Bottom）；相对强度 = 板块涨幅 − 沪深300 涨幅
        </div>
        <div className="form-row">
          <label className="field">
            <span className="field-label">动量回看期（日）</span>
            <input type="number" min={5} max={120} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
          </label>
          <button className="btn" disabled={busy} onClick={() => void run()}>
            {busy ? "计算中…" : "行业轮动排名"}
          </button>
          <button className="btn btn-ghost" disabled={busy} onClick={() => void refreshData()}>
            刷新板块数据（约 30s）
          </button>
        </div>
      </div>
      {rows.length > 0 && (
        <div className="chart-card">
          <div className="chart-card-title">
            行业动量排名（{rows.length} 板块 · {asOf ?? ""}）
          </div>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>板块</th>
                  <th className="num">动量</th>
                  <th className="num">相对强度</th>
                  <th className="num">反转</th>
                  <th className="num">收盘</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={r.board} className={i < 5 ? "row-highlight" : undefined}>
                    <td>{i + 1}</td>
                    <td>{r.board}</td>
                    <td className={`num ${r.momentum >= 0 ? "up" : "down"}`}>
                      {(r.momentum * 100).toFixed(1)}%
                    </td>
                    <td className={`num ${r.rel_strength >= 0 ? "up" : "down"}`}>
                      {(r.rel_strength * 100).toFixed(1)}%
                    </td>
                    <td className={`num ${r.reversal >= 0 ? "up" : "down"}`}>
                      {(r.reversal * 100).toFixed(1)}%
                    </td>
                    <td className="num">{r.close.toFixed(2)}</td>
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

/* ── 因子 IC ── */

export function FactorIcTab({
  current,
  onError,
}: {
  current: string;
  onError: (msg: string) => void;
}) {
  const [expr, setExpr] = useState("mom20");
  const [horizon, setHorizon] = useState("5");
  const [report, setReport] = useState<IcReport | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    setBusy(true);
    try {
      const r = await runFactorIc(current, expr, Number(horizon) || 5);
      setReport(r);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const qColors = (v: number | null) => {
    if (v === null) return "#64748b";
    return v >= 0 ? "var(--up)" : "var(--down)";
  };

  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <label className="field">
          <span className="field-label">因子表达式（可用指标函数与因子名）</span>
          <input value={expr} onChange={(e) => setExpr(e.target.value)} placeholder="mom20 / rsi(close,14) / vol20" />
        </label>
        <div className="form-row">
          <label className="field">
            <span className="field-label">预测期（日）</span>
            <input type="number" min={1} max={120} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
          </label>
          <button className="btn" disabled={busy || !expr.trim()} onClick={() => void run()}>
            {busy ? "计算中…" : "运行 IC 分析"}
          </button>
        </div>
      </div>
      {report && (
        <>
          <div className="metric-strip">
            <div className="metric">
              <div className="metric-label">IC 均值</div>
              <div className={`metric-value ${report.ic_mean >= 0.03 ? "up" : report.ic_mean <= -0.03 ? "down" : ""}`}>
                {report.ic_mean.toFixed(4)}
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">ICIR</div>
              <div className="metric-value">{report.ic_ir.toFixed(2)}</div>
            </div>
            <div className="metric">
              <div className="metric-label">IC&gt;0 占比</div>
              <div className="metric-value">{(report.ic_positive_ratio * 100).toFixed(0)}%</div>
            </div>
            <div className="metric">
              <div className="metric-label">多空价差</div>
              <div className={`metric-value ${report.spread_return >= 0 ? "up" : "down"}`}>
                {(report.spread_return * 100).toFixed(2)}%
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">分层单调</div>
              <div className="metric-value">{report.monotonic ? "是" : "否"}</div>
            </div>
            <div className="metric">
              <div className="metric-label">|IC|&gt;0.03</div>
              <div className={`metric-value ${Math.abs(report.ic_mean) > 0.03 ? "up" : "down"}`}>
                {Math.abs(report.ic_mean) > 0.03 ? "达标" : "未达"}
              </div>
            </div>
          </div>
          <LineChart title={`IC 滚动曲线（窗口 20）· ${current}`} series={[{ name: "IC", data: report.ic_series, color: "#3b9eff" }]} />
          <div className="chart-card">
            <div className="chart-card-title">分层收益（Q0 最低 → Q4 最高）</div>
            <div className="quantile-bars">
              {report.quantile_returns.map((q) => (
                <div key={q.quantile} className="quantile-row">
                  <span className="quantile-label">Q{q.quantile}</span>
                  <div className="quantile-track">
                    <div
                      className={`quantile-fill${(q.return ?? 0) >= 0 ? " up-bg" : " down-bg"}`}
                      style={{ width: `${Math.min(Math.abs((q.return ?? 0) * 100) * 10, 100)}%` }}
                    />
                  </div>
                  <span className="num" style={{ color: qColors(q.return) }}>
                    {q.return === null ? "--" : `${(q.return * 100).toFixed(2)}%`}
                    <span className="muted">（{q.count}）</span>
                  </span>
                </div>
              ))}
            </div>
          </div>
        </>
      )}
    </div>
  );
}

/* ── 因子发现 ── */

export function DiscoveryTab({
  current,
  factors,
  onError,
  onFactorAdded,
}: {
  current: string;
  factors: { key: string }[];
  onError: (msg: string) => void;
  onFactorAdded: () => Promise<void>;
}) {
  const [horizon, setHorizon] = useState("5");
  const [candidates, setCandidates] = useState<DiscoveryCandidate[]>([]);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    setBusy(true);
    try {
      const r = await discoverFactors(current, Number(horizon) || 5);
      setCandidates(r.candidates);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const saveAsFactor = async (c: DiscoveryCandidate) => {
    const key = c.label.replace(/[^a-zA-Z0-9_]/g, "_");
    if (factors.some((f) => f.key === key)) {
      onError(`因子名 ${key} 已存在`);
      return;
    }
    try {
      await createFactor({
        key,
        name: c.label,
        expression: c.expression,
        description: `因子发现于 ${current}（${c.template} 模板）`,
      });
      await onFactorAdded();
    } catch (e) {
      onError((e as Error).message);
    }
  };

  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          参数模板扫描（动量/反转/波动/RSI/布林/流动性/振幅），按 |IC| 排名，|IC|&gt;0.03 起算
        </div>
        <div className="form-row">
          <label className="field">
            <span className="field-label">预测期（日）</span>
            <input type="number" min={1} max={120} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
          </label>
          <button className="btn" disabled={busy} onClick={() => void run()}>
            {busy ? "扫描中…" : "扫描因子"}
          </button>
        </div>
      </div>
      {candidates.length > 0 && (
        <div className="chart-card">
          <div className="chart-card-title">
            候选因子（{candidates.length}）· 按 |IC| 排序
          </div>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>因子</th>
                  <th>表达式</th>
                  <th className="num">IC</th>
                  <th className="num">ICIR</th>
                  <th className="num">多空价差</th>
                  <th>单调</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {candidates.map((c) => (
                  <tr key={c.label}>
                    <td>{c.label}</td>
                    <td className="expr-line">{c.expression}</td>
                    <td className={`num ${c.ic_mean >= 0 ? "up" : "down"}`}>{c.ic_mean.toFixed(4)}</td>
                    <td className="num">{c.ic_ir.toFixed(2)}</td>
                    <td className={`num ${c.spread_return >= 0 ? "up" : "down"}`}>
                      {(c.spread_return * 100).toFixed(2)}%
                    </td>
                    <td>{c.monotonic ? "✓" : "—"}</td>
                    <td>
                      <button className="btn btn-ghost" onClick={() => void saveAsFactor(c)}>
                        存为因子
                      </button>
                    </td>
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

/* ── 简易 ML ── */

export function MlTab({
  current,
  running,
  onError,
  onTrain,
}: {
  current: string;
  running: boolean;
  onError: (msg: string) => void;
  onTrain: (modelId: number) => void;
}) {
  const [name, setName] = useState("");
  const [horizon, setHorizon] = useState("5");
  const [report, setReport] = useState<MlReport | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    setBusy(true);
    try {
      const r = await trainMl(current, name.trim() || `${current} ML`, Number(horizon) || 5);
      setReport(r);
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const maxImportance = Math.max(...(report?.importance.map((i) => i.importance) ?? [1]));

  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          特征 = 8 个默认量价因子（shift 1 防前视）；目标 = 未来 {horizon} 日收益；walk-forward 滚动训练（初始 2 年，每 3 月重训）；
          GBM 主模型 + Lasso 线性基准对照
        </div>
        <div className="form-row">
          <label className="field">
            <span className="field-label">模型名</span>
            <input value={name} placeholder={`${current} ML`} onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">预测期（日）</span>
            <input type="number" min={1} max={60} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
          </label>
          <button className="btn" disabled={busy} onClick={() => void run()}>
            {busy ? "训练中（约 1-2 分钟）…" : "训练模型"}
          </button>
        </div>
      </div>
      {report && (
        <>
          <div className="metric-strip">
            <div className="metric">
              <div className="metric-label">GBM 测试 IC</div>
              <div className={`metric-value ${report.test_ic >= 0.03 ? "up" : report.test_ic <= -0.03 ? "down" : ""}`}>
                {report.test_ic.toFixed(4)}
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">Lasso 基准 IC</div>
              <div className="metric-value">{report.lasso_test_ic.toFixed(4)}</div>
            </div>
            <div className="metric">
              <div className="metric-label">ICIR（月度）</div>
              <div className="metric-value">{report.test_ic_ir.toFixed(2)}</div>
            </div>
            <div className="metric">
              <div className="metric-label">超越线性基准</div>
              <div className={`metric-value ${report.beats_baseline ? "up" : "down"}`}>
                {report.beats_baseline ? "是" : "否"}
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">多空价差</div>
              <div className={`metric-value ${report.quantile_spread >= 0 ? "up" : "down"}`}>
                {(report.quantile_spread * 100).toFixed(2)}%
              </div>
            </div>
          </div>
          <div className="chart-card">
            <div className="chart-card-title">特征重要性（随机森林）</div>
            <div className="quantile-bars">
              {report.importance.map((i) => (
                <div key={i.feature} className="quantile-row">
                  <span className="quantile-label">{i.feature}</span>
                  <div className="quantile-track">
                    <div
                      className="quantile-fill accent-bg"
                      style={{ width: `${(i.importance / maxImportance) * 100}%` }}
                    />
                  </div>
                  <span className="num">{i.importance.toFixed(3)}</span>
                </div>
              ))}
            </div>
          </div>
          <LineChart
            title={`预测 vs 实际未来${report.horizon}日收益（测试段）`}
            series={[
              { name: "预测", data: report.predictions, color: "#3b9eff" },
              { name: "实际", data: report.actuals, color: "#c9a227" },
            ]}
          />
          <div className="result-head">
            <span className="muted">model #{report.model_id}</span>
            <button
              className="btn"
              disabled={running || report.model_id === undefined}
              onClick={() => report.model_id !== undefined && onTrain(report.model_id)}
            >
              用此模型回测（60% / 40% 分位）
            </button>
          </div>
        </>
      )}
    </div>
  );
}
