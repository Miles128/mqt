import { useEffect, useState } from "react";
import {
  deepFactor,
  factorOrtho,
  factorRefine,
  getMarketStatus,
  lhbIc,
  regimeCombo,
  startLhbDownload,
  timingCombo,
  type ComboResult,
  type DeepFactorResult,
  type MarketStatus,
  type OrthoResult,
  type RefineResult,
} from "../api";
import { runMiningJob } from "../researchTask";
import { ComboResultPanel } from "./ComboResultPanel";

function parseKeys(text: string): string[] {
  return text
    .split(/[,，\s]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function RefineTab({ onError }: { onError: (msg: string) => void }) {
  const [maxStocks, setMaxStocks] = useState("600");
  const [horizon, setHorizon] = useState("20");
  const [start, setStart] = useState("20230101");
  const [corr, setCorr] = useState("0.7");
  const [riskKeys, setRiskKeys] = useState("vol20");
  const [requireRecent, setRequireRecent] = useState(true);
  const [busy, setBusy] = useState<"refine" | "ortho" | null>(null);
  const [refine, setRefine] = useState<RefineResult | null>(null);
  const [ortho, setOrtho] = useState<OrthoResult | null>(null);

  const panel = {
    max_stocks: Number(maxStocks) || 600,
    horizon: Number(horizon) || 20,
    start: start.trim() || undefined,
  };

  const doRefine = async () => {
    setBusy("refine");
    const r = await runMiningJob<RefineResult>(
      () => factorRefine({ ...panel, corr_threshold: Number(corr) || 0.7, require_recent: requireRecent }),
      onError,
    );
    if (r) {
      setRefine(r);
      onError(
        `精炼完成：噪声阈值 ${r.calibrated_threshold}，通过 ${r.passed_count}，近期有效 ${r.live_count ?? r.passed_count}，独立 ${r.independent_count}` +
          ((r.stale_count ?? 0) > 0 ? `，剔除陈旧 ${r.stale_count}` : ""),
      );
    }
    setBusy(null);
  };

  const doOrtho = async () => {
    const keys = refine?.clusters.map((c) => c.factor) ?? [];
    if (keys.length < 1) {
      onError("请先运行因子精炼，用独立代表做正交");
      return;
    }
    setBusy("ortho");
    const r = await runMiningJob<OrthoResult>(
      () =>
        factorOrtho({
          ...panel,
          factor_keys: keys,
          risk_keys: parseKeys(riskKeys).length > 0 ? parseKeys(riskKeys) : ["vol20"],
        }),
      onError,
    );
    if (r) {
      setOrtho(r);
      onError(`正交完成：${r.report.length} 个因子 vs ${r.risk_keys.join("/") || "无风险列"}`);
    }
    setBusy(null);
  };

  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          假因子校准：随机因子噪声 IC 的 95 分位作动态阈值；再按 IC 序列相关聚类，每簇只留 |ICIR|
          最高代表。近期门禁：近 12 期 |IC| 仍须过同一阈值，否则标为陈旧（风格切换后已失效）。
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
            <input value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">相关阈值</span>
            <input type="number" step="0.05" min={0.3} max={0.95} value={corr} onChange={(e) => setCorr(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">剔除近期失效</span>
            <input type="checkbox" checked={requireRecent} onChange={(e) => setRequireRecent(e.target.checked)} />
          </label>
          <button className="btn" disabled={busy !== null} onClick={() => void doRefine()}>
            {busy === "refine" ? "精炼中…" : "假因子校准 + 去重"}
          </button>
        </div>
      </div>

      {refine && (
        <>
          <div className="metric-strip">
            <div className="metric">
              <div className="metric-label">校准阈值</div>
              <div className="metric-value">{refine.calibrated_threshold.toFixed(3)}</div>
            </div>
            <div className="metric">
              <div className="metric-label">噪声 95 分位</div>
              <div className="metric-value">{refine.raw_noise_threshold.toFixed(3)}</div>
            </div>
            <div className="metric">
              <div className="metric-label">通过 / 近期有效 / 独立</div>
              <div className="metric-value">
                {refine.passed_count} / {refine.live_count ?? refine.passed_count} / {refine.independent_count}
              </div>
            </div>
            {(refine.stale_count ?? 0) > 0 && (
              <div className="metric">
                <div className="metric-label">近期失效</div>
                <div className="metric-value down">{refine.stale_count}</div>
              </div>
            )}
          </div>
          <div className="chart-card">
            <div className="chart-card-title">独立因子（簇代表）</div>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>代表</th>
                    <th className="num">ICIR</th>
                    <th>簇成员</th>
                  </tr>
                </thead>
                <tbody>
                  {refine.clusters.map((c, i) => (
                    <tr key={c.factor} className={i < 5 ? "row-highlight" : undefined}>
                      <td>{i + 1}</td>
                      <td>{c.factor}</td>
                      <td className={`num ${c.icir >= 0 ? "up" : "down"}`}>{c.icir.toFixed(2)}</td>
                      <td className="expr-line">{c.members.join(" · ")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          {(refine.stale ?? []).length > 0 && (
            <div className="chart-card">
              <div className="chart-card-title">近期失效（全样本过线、近 12 期回到噪声）</div>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>因子</th>
                      <th className="num">全样本 IC</th>
                      <th className="num">近 12 期 IC</th>
                      <th className="num">近端 ICIR</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(refine.stale ?? []).map((r) => (
                      <tr key={r.factor} className="row-warn">
                        <td>{r.factor}</td>
                        <td className={`num ${r.ic_mean >= 0 ? "up" : "down"}`}>{r.ic_mean.toFixed(4)}</td>
                        <td className="num">{r.recent_ic != null ? r.recent_ic.toFixed(4) : "—"}</td>
                        <td className="num">{r.recent_icir != null ? r.recent_icir.toFixed(2) : "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
          <div className="card-form form">
            <div className="muted small">
              正交：对风险因子（默认 vol20）截面回归取残差，看扣除波动暴露后 IC 是否留存。
            </div>
            <div className="form-row">
              <label className="field">
                <span className="field-label">风险因子</span>
                <input value={riskKeys} onChange={(e) => setRiskKeys(e.target.value)} placeholder="vol20" />
              </label>
              <button className="btn" disabled={busy !== null} onClick={() => void doOrtho()}>
                {busy === "ortho" ? "正交中…" : "对独立因子正交"}
              </button>
            </div>
          </div>
        </>
      )}

      {ortho && <OrthoTable result={ortho} />}
    </div>
  );
}

function OrthoTable({ result }: { result: OrthoResult }) {
  return (
    <div className="chart-card">
      <div className="chart-card-title">
        正交对照{result.lhb_rows != null ? ` · 龙虎榜 ${result.lhb_rows} 行` : ""}
        {result.missing_risk_keys.length > 0 ? ` · 缺风险列 ${result.missing_risk_keys.join(",")}` : ""}
      </div>
      <div className="table-scroll">
        <table className="data-table">
          <thead>
            <tr>
              <th>因子</th>
              <th className="num">IC</th>
              <th className="num">ICIR</th>
              <th className="num">正交 IC</th>
              <th className="num">正交 ICIR</th>
              <th className="num">ΔIC</th>
            </tr>
          </thead>
          <tbody>
            {result.report.map((r) => (
              <tr key={r.factor}>
                <td>{r.factor}</td>
                <td className={`num ${r.ic_mean >= 0 ? "up" : "down"}`}>{r.ic_mean.toFixed(4)}</td>
                <td className="num">{r.ic_ir.toFixed(2)}</td>
                <td className="num">{r.ortho_ic_mean?.toFixed(4) ?? "—"}</td>
                <td className="num">{r.ortho_ic_ir?.toFixed(2) ?? "—"}</td>
                <td className={`num ${(r.ic_delta ?? 0) >= 0 ? "up" : "down"}`}>
                  {r.ic_delta != null ? r.ic_delta.toFixed(4) : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function TimingTab({ onError }: { onError: (msg: string) => void }) {
  const [maxStocks, setMaxStocks] = useState("5000");
  const [horizon, setHorizon] = useState("60");
  const [start, setStart] = useState("20080101");
  const [topK, setTopK] = useState("50");
  const [fee, setFee] = useState("0.0003");
  const [windowN, setWindowN] = useState("12");
  const [holdMonths, setHoldMonths] = useState("3");
  const [oos, setOos] = useState(true);
  const [threeState, setThreeState] = useState(true);
  const [market, setMarket] = useState<"A" | "HK">("A");
  const [busy, setBusy] = useState<"timing" | "regime" | null>(null);
  const [timing, setTiming] = useState<ComboResult | null>(null);
  const [regime, setRegime] = useState<ComboResult | null>(null);

  const panel = {
    max_stocks: Number(maxStocks) || 5000,
    horizon: Number(horizon) || 60,
    start: start.trim() || undefined,
    top_k: Number(topK) || 50,
    fee: Number(fee) || 0,
    train_frac: oos ? 0.6 : null,
    market,
  };

  const doTiming = async () => {
    setBusy("timing");
    const r = await runMiningJob<ComboResult>(
      () =>
        timingCombo({
          ...panel,
          window: Number(windowN) || 12,
          mode: "ic",
          hold_months: Number(holdMonths) || 3,
        }),
      onError,
    );
    if (r) {
      setTiming(r);
      const view = r.out_of_sample ?? r;
      onError(`因子择时完成：${view.months} 期，超额 ${(view.metrics.excess_annual * 100).toFixed(1)}%`);
    }
    setBusy(null);
  };

  const doRegime = async () => {
    setBusy("regime");
    const r = await runMiningJob<ComboResult>(
      () => regimeCombo({ ...panel, three_state: threeState }),
      onError,
    );
    if (r) {
      setRegime(r);
      const view = r.out_of_sample ?? r;
      onError(`Regime 完成：${view.months} 期，超额 ${(view.metrics.excess_annual * 100).toFixed(1)}%`);
    }
    setBusy(null);
  };

  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          实盘档默认：季频调仓 / Top50 / 60 个交易日标签 / 样本外 60/40。打分对市值与波动中性化，并丢掉流动性最低
          20%。超额同时对照研究池等权和沪深300。IC 仍按月计算；加密调仓不会更准。
          已保存的 ml_gbm / deep_lstm 会自动并入。需日线 + 估值（PB/市值）+ 龙虎榜。
        </div>
        <div className="form-row">
          <label className="field">
            <span className="field-label">市场</span>
            <select value={market} onChange={(e) => setMarket(e.target.value as "A" | "HK")}>
              <option value="A">A 股</option>
              <option value="HK">港股</option>
            </select>
          </label>
          <label className="field">
            <span className="field-label">股票数上限</span>
            <input type="number" min={50} max={5000} value={maxStocks} onChange={(e) => setMaxStocks(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">起始日期</span>
            <input value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">预测期（日）</span>
            <input type="number" min={5} max={120} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">持股数</span>
            <input type="number" min={5} max={100} value={topK} onChange={(e) => setTopK(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">手续费</span>
            <input type="number" step="0.0001" min={0} value={fee} onChange={(e) => setFee(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">择时窗口（月）</span>
            <input type="number" min={6} max={24} value={windowN} onChange={(e) => setWindowN(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">持有期（月）</span>
            <input type="number" min={1} max={6} value={holdMonths} onChange={(e) => setHoldMonths(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">样本外 60/40</span>
            <input type="checkbox" checked={oos} onChange={(e) => setOos(e.target.checked)} />
          </label>
          <label className="field">
            <span className="field-label">三态 Regime</span>
            <input type="checkbox" checked={threeState} onChange={(e) => setThreeState(e.target.checked)} />
          </label>
          <button className="btn" disabled={busy !== null} onClick={() => void doTiming()}>
            {busy === "timing" ? "择时中…" : "因子级择时"}
          </button>
          <button className="btn btn-ghost" disabled={busy !== null} onClick={() => void doRegime()}>
            {busy === "regime" ? "Regime 中…" : "Regime 轮动"}
          </button>
        </div>
      </div>
      {timing && (
        <ComboResultPanel
          result={timing}
          title="因子级择时净值"
          extra={
            <>
              {(timing.out_of_sample?.inactive_months ?? timing.inactive_months) != null ? (
                <div className="muted small">
                  无信号月份 {timing.out_of_sample?.inactive_months ?? timing.inactive_months}
                  {(timing.learned_keys?.length ?? 0) > 0
                    ? ` · 已并入学习因子 ${timing.learned_keys?.join("、")}`
                    : ""}
                  {(timing.hold_months ?? timing.out_of_sample?.hold_months) != null &&
                  (timing.hold_months ?? timing.out_of_sample?.hold_months) !== 1
                    ? ` · 持有 ${timing.hold_months ?? timing.out_of_sample?.hold_months} 个月调仓`
                    : ""}
                </div>
              ) : null}
            </>
          }
        />
      )}
      {regime && (
        <ComboResultPanel
          result={regime}
          title="Regime 轮动净值"
          extra={
            regime.regime_counts ? (
              <div className="muted small">
                状态计数：
                {Object.entries(regime.out_of_sample?.regime_counts ?? regime.regime_counts)
                  .map(([k, v]) => `${k} ${v}`)
                  .join(" · ")}
              </div>
            ) : null
          }
        />
      )}
    </div>
  );
}

export function DeepTab({ onError }: { onError: (msg: string) => void }) {
  const [maxStocks, setMaxStocks] = useState("800");
  const [start, setStart] = useState("20180101");
  const [seqLen, setSeqLen] = useState("60");
  const [epochs, setEpochs] = useState("15");
  const [capWeight, setCapWeight] = useState(true);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<DeepFactorResult | null>(null);

  const run = async () => {
    setBusy(true);
    const r = await runMiningJob<DeepFactorResult>(
      () =>
        deepFactor({
          max_stocks: Number(maxStocks) || 800,
          start: start.trim() || undefined,
          seq_len: Number(seqLen) || 60,
          epochs: Number(epochs) || 15,
          cap_weight: capWeight,
        }),
      onError,
    );
    if (r) {
      setResult(r);
      const saved = r.saved ? ` · 已保存 ${r.saved.key}（${r.saved.n_values} 条）` : "";
      onError(
        `LSTM 完成：测试 IC ${r.test_ic} vs GBM ${r.gbm_ic}（${r.beats_gbm ? "超过" : "未超过"}树模型）· ${r.device}${saved}`,
      );
    }
    setBusy(false);
  };

  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          跨股票 LSTM：过去 {seqLen} 日量价窗口预测未来 20 日收益，walk-forward 无前视。
          市值加权用 sqrt(总市值) 放大沪深 300 一类大票的梯度，避免全市场等权被小票带偏。
          必须显著超过同特征 GBM 才可信。
        </div>
        <div className="form-row">
          <label className="field">
            <span className="field-label">股票数</span>
            <input type="number" min={100} max={5000} value={maxStocks} onChange={(e) => setMaxStocks(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">起始日期</span>
            <input value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">序列长度</span>
            <input type="number" min={20} max={120} value={seqLen} onChange={(e) => setSeqLen(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">epochs</span>
            <input type="number" min={3} max={50} value={epochs} onChange={(e) => setEpochs(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">市值加权</span>
            <input type="checkbox" checked={capWeight} onChange={(e) => setCapWeight(e.target.checked)} />
          </label>
          <button className="btn" disabled={busy} onClick={() => void run()}>
            {busy ? "训练中（数分钟）…" : "训练 LSTM 深度因子"}
          </button>
        </div>
      </div>
      {result && (
        <div className="metric-strip">
          <div className="metric">
            <div className="metric-label">测试 IC</div>
            <div className={`metric-value ${result.test_ic >= 0.03 ? "up" : ""}`}>{result.test_ic.toFixed(4)}</div>
          </div>
          {result.test_ic_vw != null && (
            <div className="metric">
              <div className="metric-label">市值加权 IC</div>
              <div className={`metric-value ${result.test_ic_vw >= 0.03 ? "up" : ""}`}>
                {result.test_ic_vw.toFixed(4)}
              </div>
            </div>
          )}
          <div className="metric">
            <div className="metric-label">测试 ICIR</div>
            <div className="metric-value">{result.test_icir.toFixed(2)}</div>
          </div>
          <div className="metric">
            <div className="metric-label">GBM IC</div>
            <div className="metric-value">{result.gbm_ic.toFixed(4)}</div>
          </div>
          <div className="metric">
            <div className="metric-label">超过 GBM</div>
            <div className={`metric-value ${result.beats_gbm ? "up" : "down"}`}>{result.beats_gbm ? "是" : "否"}</div>
          </div>
          <div className="metric">
            <div className="metric-label">股票 / 窗口</div>
            <div className="metric-value">
              {result.n_stocks} / {result.n_windows}
            </div>
          </div>
          <div className="metric">
            <div className="metric-label">训练 / 测试月</div>
            <div className="metric-value">
              {result.train_months} / {result.test_months}
            </div>
          </div>
          <div className="metric">
            <div className="metric-label">设备</div>
            <div className="metric-value">{result.device}</div>
          </div>
        </div>
      )}
    </div>
  );
}

export function LhbTab({ onError }: { onError: (msg: string) => void }) {
  const [status, setStatus] = useState<MarketStatus | null>(null);
  const [maxStocks, setMaxStocks] = useState("5000");
  const [start, setStart] = useState("20210701");
  const [busy, setBusy] = useState<"download" | "ic" | null>(null);
  const [result, setResult] = useState<OrthoResult | null>(null);

  useEffect(() => {
    void loadStatus();
  }, []);

  const loadStatus = async () => {
    try {
      setStatus(await getMarketStatus());
    } catch (e) {
      onError((e as Error).message);
    }
  };

  const doDownload = async () => {
    setBusy("download");
    try {
      const r = await startLhbDownload(2, start.trim() || "20210101");
      onError(`龙虎榜下载已启动（${r.task?.total ?? "?"} 个交易日）`);
      await loadStatus();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const doIc = async () => {
    setBusy("ic");
    const r = await runMiningJob<OrthoResult>(
      () => lhbIc({ max_stocks: Number(maxStocks) || 5000, start: start.trim() || undefined }),
      onError,
    );
    if (r) {
      setResult(r);
      onError(`龙虎榜 IC 完成：${r.report.map((row) => `${row.factor} ${row.ic_mean}`).join(" · ")}`);
    }
    setBusy(null);
  };

  const task = status?.task;
  const taskRunning = task?.status === "running";
  const taskPct = task && task.total > 0 ? Math.round((task.done / task.total) * 100) : 0;

  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          东财龙虎榜月度因子：上榜次数、净买入 log。截面 IC
          验证事件因子；经验上净买入多为反向（散户接盘）。先下载明细再跑 IC。
        </div>
        <div className="list-head">
          <span className="muted">
            {taskRunning && task.kind === "lhb"
              ? `下载中 ${taskPct}%（${task.done}/${task.total}）`
              : "龙虎榜明细入库后可计算月末截面 IC"}
          </span>
          <div className="form-row">
            <button className="btn btn-ghost" disabled={busy !== null} onClick={() => void loadStatus()}>
              刷新任务
            </button>
            <button className="btn btn-ghost" disabled={busy !== null || taskRunning} onClick={() => void doDownload()}>
              {busy === "download" ? "启动中…" : "下载龙虎榜"}
            </button>
          </div>
        </div>
        {taskRunning && (
          <div className="progress-track">
            <div className="progress-fill" style={{ width: `${taskPct}%` }} />
          </div>
        )}
        {task && !taskRunning && task.message && <div className="muted small">{task.message}</div>}
        <div className="form-row">
          <label className="field">
            <span className="field-label">股票数上限</span>
            <input type="number" min={50} max={5000} value={maxStocks} onChange={(e) => setMaxStocks(e.target.value)} />
          </label>
          <label className="field">
            <span className="field-label">起始日期</span>
            <input value={start} onChange={(e) => setStart(e.target.value)} />
          </label>
          <button className="btn" disabled={busy !== null} onClick={() => void doIc()}>
            {busy === "ic" ? "计算中…" : "龙虎榜截面 IC"}
          </button>
        </div>
      </div>
      {result && <OrthoTable result={result} />}
    </div>
  );
}
