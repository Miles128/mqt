import { ComboResultPanel } from "../ComboResultPanel";

import { CancelTaskButton } from "./CancelTaskButton";
import { useMining } from "./useMining";

export function MiningTab({ onError }: { onError: (msg: string) => void }) {
  const { status, maxStocks, setMaxStocks, horizon, setHorizon, start, setStart, fundamentalCols, setFundamentalCols, ranking, screened, staleCount, cacheInfo, mlResult, comboResult, topNFactors, setTopNFactors, topK, setTopK, fee, setFee, market, setMarket, busy, doRefreshUniverse, doDownload, doCancelDownload, doMine, doMl, doCombo, task, taskRunning, taskPct } = useMining({ onError });
  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="list-head">
          <span className="muted">
            A 股：{status?.with_bars ?? 0}/{status?.total ?? 0}
            {` · 港股：${status?.hk_with_bars ?? 0}/${status?.hk_total ?? 0}`}
            {task && taskRunning && ` · 下载中 ${taskPct}%（${task.done}/${task.total}）`}
            {status?.auto_sync?.enabled && !task && taskRunning && " · 自动同步开"}
          </span>
          <div className="form-row">
            <label className="field">
              <span className="field-label">市场</span>
              <select value={market} onChange={(e) => setMarket(e.target.value as "A" | "HK")}>
                <option value="A">A 股</option>
                <option value="HK">港股</option>
              </select>
            </label>
            <button className="btn btn-ghost" disabled={busy !== null} onClick={() => void doRefreshUniverse()}>
              {busy === "universe" ? "刷新中…" : market === "HK" ? "刷新港股池" : "刷新股票池"}
            </button>
            <button className="btn btn-ghost" disabled={busy !== null || taskRunning} onClick={() => void doDownload("update")}>
              增量更新行情
            </button>
            <button className="btn" disabled={busy !== null || taskRunning} onClick={() => void doDownload("missing")}>
              {taskRunning ? "下载中…" : market === "HK" ? "下载港股日线" : "下载全市场日线"}
            </button>
            {taskRunning && (
              <button className="btn btn-ghost" onClick={() => void doCancelDownload()}>
                取消下载
              </button>
            )}
          </div>
        </div>
        {task && taskRunning && (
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
          <CancelTaskButton visible={busy === "ic" || busy === "ml" || busy === "combo"} onError={onError} />
        </div>
        {cacheInfo && <div className="muted small">面板缓存：{cacheInfo}</div>}
      </div>

      {ranking.length > 0 && (
        <div className="chart-card">
          <div className="chart-card-title">
            有效因子排名（{screened} 个 · 按 |IC|
            {staleCount > 0 ? ` · ${staleCount} 个近 12 期失效` : ""}）
          </div>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>因子</th>
                  <th>名称</th>
                  <th>类别</th>
                  <th className="num">全样本 IC</th>
                  <th className="num">近 12 期 IC</th>
                  <th className="num">ICIR</th>
                  <th className="num">正占比</th>
                  <th>近期</th>
                </tr>
              </thead>
              <tbody>
                {ranking.map((r, i) => (
                  <tr key={r.factor} className={r.stale ? "row-warn" : i < 5 ? "row-highlight" : undefined}>
                    <td>{i + 1}</td>
                    <td>{r.factor}</td>
                    <td>{r.name}</td>
                    <td>{r.category}/{r.group}</td>
                    <td className={`num ${r.ic_mean >= 0 ? "up" : "down"}`}>{r.ic_mean.toFixed(4)}</td>
                    <td className={`num ${(r.recent_ic ?? 0) >= 0 ? "up" : "down"}`}>
                      {r.recent_ic != null ? r.recent_ic.toFixed(4) : "—"}
                    </td>
                    <td className="num">{r.ic_ir.toFixed(2)}</td>
                    <td className="num">{(r.ic_positive_ratio * 100).toFixed(0)}%</td>
                    <td className={r.stale || r.sign_flip ? "down" : ""}>
                      {r.stale ? "失效" : r.sign_flip ? "翻转" : r.recent_pass === false ? "未过线" : "有效"}
                    </td>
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
            组合回测：ICIR 加权打分（负 ICIR 自动反向）→ 每月末选 Top{topK} 等权持有 → 含换手双边成本。
            默认丢掉近 12 期 |IC| 已回到噪声阈值以下的因子，避免全样本均值掩盖风格切换。
            已保存的 ml_gbm / deep_lstm 会自动并入因子列。高换手 Top-K 不是默认推荐产品。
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

      {comboResult && <ComboResultPanel result={comboResult} title="月度调仓组合净值" />}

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
