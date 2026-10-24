import { ComboResultPanel } from "../ComboResultPanel";

import { CancelTaskButton } from "./CancelTaskButton";
import { useTiming } from "./useTiming";

export function TimingTab({ onError }: { onError: (msg: string) => void }) {
  const { maxStocks, setMaxStocks, horizon, setHorizon, start, setStart, topK, setTopK, fee, setFee, windowN, setWindowN, holdMonths, setHoldMonths, oos, setOos, threeState, setThreeState, market, setMarket, busy, timing, regime, doTiming, doRegime } = useTiming({ onError });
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
          <CancelTaskButton visible={busy !== null} onError={onError} />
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
