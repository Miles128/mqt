import { ComboResultPanel } from "../ComboResultPanel";

import { CancelTaskButton } from "./CancelTaskButton";
import { useMining } from "./useMining";

export function MiningTab({ onError }: { onError: (msg: string) => void }) {
  const { status, maxStocks, setMaxStocks, freq, setFreq, horizon, setHorizon, start, setStart, fundamentalCols, setFundamentalCols, ranking, screened, staleCount, cacheInfo, mlResult, comboResult, topNFactors, setTopNFactors, topK, setTopK, fee, setFee, market, setMarket, busy, doRefreshUniverse, doDownload, doCancelDownload, doMine, doMl, doCombo, task, taskRunning, taskPct } = useMining({ onError });
  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="list-head">
          <span className="muted small">
            A 股已入库 {status?.with_bars ?? 0}/{status?.total ?? 0}
            {` · 港股 ${status?.hk_with_bars ?? 0}/${status?.hk_total ?? 0}`}
            {task && taskRunning && ` · 下载中 ${taskPct}%（${task.done}/${task.total}）`}
            {status?.auto_sync?.enabled && !task && taskRunning && " · 自动同步开"}
          </span>
        </div>
        {task && taskRunning && (
          <div className="progress-track">
            <div className="progress-fill" style={{ width: `${taskPct}%` }} />
          </div>
        )}
        <details className="advanced-block">
          <summary>数据维护：刷新股票池 / 下载或更新行情</summary>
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
        </details>
        {task && !taskRunning && task.message && <div className="muted small">{task.message}</div>}
      </div>

      <div className="card-form form">
        <div className="muted small">
          全市场扫描：把 75 个常用指标在全市场排一遍，看哪些指标和未来 {horizon} 个交易日涨跌最相关。
          默认周频（每周末截面、预测 5 日），也可切日频（每日截面、预测 1 日）；
          预测力 |IC| ≥ 0.02 且稳定（ICIR）才算有效，重复参数直接用缓存。
        </div>
        <div className="form-row">
          <label className="field">
            <span className="field-label">截面频率</span>
            <select value={freq} onChange={(e) => setFreq(e.target.value as "D" | "W" | "M")}>
              <option value="W">周频（周末截面）</option>
              <option value="D">日频（每日截面）</option>
              <option value="M">月频（月末截面）</option>
            </select>
          </label>
          <label className="field advanced-field">
            <span className="field-label">股票数上限</span>
            <input type="number" min={50} max={5000} value={maxStocks} onChange={(e) => setMaxStocks(e.target.value)} />
          </label>
          <label className="field advanced-field">
            <span className="field-label">预测期（交易日）</span>
            <input type="number" min={5} max={120} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
          </label>
          <label className="field advanced-field">
            <span className="field-label">起始日期</span>
            <input value={start} onChange={(e) => setStart(e.target.value)} placeholder="20230101" />
          </label>
          <label className="field advanced-field">
            <span className="field-label">基本面列（逗号分隔）</span>
            <input
              value={fundamentalCols}
              onChange={(e) => setFundamentalCols(e.target.value)}
              placeholder="如 total_mv,pe_ttm,eps"
            />
          </label>
          <button className="btn btn-solid" disabled={busy !== null} onClick={() => void doMine(false)}>
            {busy === "ic" ? "扫描中（约 1-2 分钟）…" : "开始全市场扫描"}
          </button>
          <button className="btn btn-ghost advanced-field" disabled={busy !== null} onClick={() => void doMine(true)}>
            强制重算
          </button>
          <button className="btn advanced-field" disabled={busy !== null || ranking.length < 3} onClick={() => void doMl()}>
            {busy === "ml" ? "训练中…" : "用 Top 指标训练模型"}
          </button>
          <CancelTaskButton visible={busy === "ic" || busy === "ml" || busy === "combo"} onError={onError} />
        </div>
        {freq === "D" && (
          <div className="muted small">
            日频截面约为周频的 5 倍计算量，首次跑建议股票数 300–600，跑通后再加。
          </div>
        )}
        {cacheInfo && <div className="muted small">面板缓存：{cacheInfo}</div>}
      </div>

      {ranking.length > 0 && (
        <div className="chart-card">
          <div className="chart-card-title">
            有效指标排名（{screened} 个 · 按预测力
            {staleCount > 0 ? ` · ${staleCount} 个近 12 期失效` : ""}）
          </div>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>指标</th>
                  <th>名称</th>
                  <th>类别</th>
                  <th className="num">长期预测力</th>
                  <th className="num">近 12 期</th>
                  <th className="num">稳定性</th>
                  <th className="num">上涨占比</th>
                  <th>状态</th>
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
            组合回测：把有效指标合成一个分数，每期选分数最高的 {topK} 只股票等权持有（频率跟随上方：周频=每周调仓），并扣除交易成本。
            近期已经失效的指标会自动剔除。高换手组合不适合大资金。
          </div>
          <div className="form-row">
            <label className="field advanced-field">
              <span className="field-label">使用指标数</span>
              <input type="number" min={3} max={30} value={topNFactors} onChange={(e) => setTopNFactors(e.target.value)} />
            </label>
            <label className="field advanced-field">
              <span className="field-label">持股数</span>
              <input type="number" min={5} max={100} value={topK} onChange={(e) => setTopK(e.target.value)} />
            </label>
            <label className="field advanced-field">
              <span className="field-label">手续费（双边×2）</span>
              <input type="number" step="0.0001" min={0} max={0.01} value={fee} onChange={(e) => setFee(e.target.value)} />
            </label>
            <button className="btn" disabled={busy !== null} onClick={() => void doCombo()}>
              {busy === "combo" ? "回测中…" : `用有效指标做${freq === "D" ? "日频" : freq === "W" ? "周频" : "月频"}组合回测`}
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
