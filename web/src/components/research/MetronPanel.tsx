import { useState } from "react";

import { runMetron, type MetronResult } from "../../api";
import { runMiningJob } from "../../researchTask";

import { CancelTaskButton } from "./CancelTaskButton";

export function MetronPanel({ onError }: { onError: (msg: string) => void }) {
  const [factorsText, setFactorsText] = useState("mom, reversal");
  const [expressionsText, setExpressionsText] = useState("");
  const [name, setName] = useState("mqt_metron");
  const [maxStocks, setMaxStocks] = useState("300");
  const [start, setStart] = useState("20220101");
  const [horizon, setHorizon] = useState("20");
  const [maxTrials, setMaxTrials] = useState("20");
  const [trainMin, setTrainMin] = useState("18");
  const [valSize, setValSize] = useState("6");
  const [testSize, setTestSize] = useState("6");
  const [closedLoop, setClosedLoop] = useState(false);
  const [allowGated, setAllowGated] = useState(false);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState("");
  const [result, setResult] = useState<MetronResult | null>(null);

  const run = async () => {
    const factors = factorsText
      .split(/[,，\n]/)
      .map((x) => x.trim())
      .filter(Boolean);
    if (factors.length === 0) {
      onError("请至少填写一个因子");
      return;
    }
    const expressions = expressionsText
      .split("\n")
      .map((x) => x.trim())
      .filter(Boolean);
    setBusy(true);
    setProgress("提交任务…");
    setResult(null);
    const r = await runMiningJob<MetronResult>(
      () =>
        runMetron({
          factors,
          expressions,
          name,
          max_stocks: Number(maxStocks) || 300,
          start: start.trim() || "20220101",
          horizon: Number(horizon) || 20,
          freq: "M",
          max_trials: Number(maxTrials) || 20,
          train_min: Number(trainMin) || 18,
          val_size: Number(valSize) || 6,
          test_size: Number(testSize) || 6,
          closed_loop: closedLoop,
          allow_gated: allowGated,
        }),
      onError,
      undefined,
      (task) => setProgress(task.message || "运行中…"),
    );
    if (r) {
      setResult(r);
      onError(`Metron 完成：${r.status || r.loop_status || "未知状态"} · ${r.family || "—"}`);
    }
    setBusy(false);
    setProgress("");
  };

  const guard = result?.guard ?? {};
  const blocked = Boolean(guard.gate_blocked);
  const gateReasons: string[] = Array.isArray(guard.gate_reasons) ? guard.gate_reasons.map((x) => String(x)) : [];
  const feedbackMetrics =
    result?.feedback && typeof result.feedback === "object"
      ? (result.feedback.metrics as Record<string, unknown> | undefined) ?? null
      : null;

  return (
    <div className="subtab-scroll">
      <div className="card-form form">
        <div className="muted small">
          调用本地 Metron 对候选因子做受约束的模型选择（外部验证，防止搜索过拟合）。
          需要本机已配置 Metron 环境（默认 ~/Documents/My Projects/Metron，可用 METRON_ROOT / METRON_PYTHON 覆盖）。
        </div>
        <div className="form-row">
          <label className="field">
            <span className="field-label">因子列表（逗号分隔）</span>
            <input
              value={factorsText}
              onChange={(e) => setFactorsText(e.target.value)}
              placeholder="mom, reversal"
            />
          </label>
          <label className="field">
            <span className="field-label">任务名</span>
            <input value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <button className="btn btn-solid" disabled={busy} onClick={() => void run()}>
            {busy ? "Metron 运行中…" : "运行 Metron 模型选择"}
          </button>
          <CancelTaskButton visible={busy} onError={onError} />
        </div>

        <details className="advanced-block">
          <summary>高级参数与闭环验证</summary>
          <div className="form-row">
            <label className="field">
              <span className="field-label">股票数上限</span>
              <input type="number" min={50} max={5000} value={maxStocks} onChange={(e) => setMaxStocks(e.target.value)} />
            </label>
            <label className="field">
              <span className="field-label">起始日期（YYYYMMDD）</span>
              <input value={start} onChange={(e) => setStart(e.target.value)} />
            </label>
            <label className="field">
              <span className="field-label">预测期（日）</span>
              <input type="number" min={1} max={120} value={horizon} onChange={(e) => setHorizon(e.target.value)} />
            </label>
            <label className="field">
              <span className="field-label">最大试验次数</span>
              <input type="number" min={1} max={200} value={maxTrials} onChange={(e) => setMaxTrials(e.target.value)} />
            </label>
            <label className="field">
              <span className="field-label">训练最少截面</span>
              <input type="number" min={6} max={120} value={trainMin} onChange={(e) => setTrainMin(e.target.value)} />
            </label>
            <label className="field">
              <span className="field-label">验证 / 测试截面</span>
              <input type="number" min={1} max={60} value={valSize} onChange={(e) => setValSize(e.target.value)} />
            </label>
            <label className="field">
              <span className="field-label">测试截面</span>
              <input type="number" min={1} max={60} value={testSize} onChange={(e) => setTestSize(e.target.value)} />
            </label>
          </div>
          <label className="field">
            <span className="field-label">额外表达式特征（每行一个，可选；必须引用已有因子列）</span>
            <textarea
              rows={2}
              value={expressionsText}
              onChange={(e) => setExpressionsText(e.target.value)}
              placeholder="例如：mom * reversal"
            />
          </label>
          <div className="form-row">
            <label className="field checkbox-field">
              <input
                type="checkbox"
                checked={closedLoop}
                onChange={(e) => setClosedLoop(e.target.checked)}
              />
              <span>启用 L4 闭环（Metron 门禁 → MQT walk-forward → 反馈）</span>
            </label>
            <label className="field checkbox-field">
              <input
                type="checkbox"
                checked={allowGated}
                disabled={!closedLoop}
                onChange={(e) => setAllowGated(e.target.checked)}
              />
              <span>门禁触发时仍做探索性回测（仅研究，不构成结论）</span>
            </label>
          </div>
        </details>

        {progress && <div className="muted small">{progress}</div>}
      </div>

      {result && (
        <>
          <div className="metric-strip">
            <div className="metric">
              <div className="metric-label">状态</div>
              <div className="metric-value">{result.status || result.loop_status || "—"}</div>
            </div>
            <div className="metric">
              <div className="metric-label">选中模型族</div>
              <div className="metric-value">{result.family || "—"}</div>
            </div>
            <div className="metric">
              <div className="metric-label">测试 RMSE</div>
              <div className="metric-value">{result.rmse != null ? result.rmse.toFixed(6) : "—"}</div>
            </div>
            <div className="metric">
              <div className="metric-label">基线 RMSE</div>
              <div className="metric-value">{result.baseline_rmse != null ? result.baseline_rmse.toFixed(6) : "—"}</div>
            </div>
            <div className="metric">
              <div className="metric-label">跑赢基线</div>
              <div className={`metric-value ${result.beats_baseline ? "up" : result.beats_baseline === false ? "down" : ""}`}>
                {result.beats_baseline == null ? "—" : result.beats_baseline ? "是" : "否"}
              </div>
            </div>
            <div className="metric">
              <div className="metric-label">样本规模</div>
              <div className="metric-value">{result.symbols != null ? `${result.symbols} 只` : "—"}</div>
            </div>
          </div>

          {result.closed_loop && (
            <div className="chart-card">
              <div className="chart-card-title">
                闭环验证状态：{result.loop_status || "—"}
                {blocked ? " · 门禁已阻断" : ""}
              </div>
              {result.loop_reason && <div className="muted small">{result.loop_reason}</div>}
              {gateReasons.length > 0 && (
                <ul className="metron-reasons">
                  {gateReasons.map((reason) => (
                    <li key={reason}>{reason}</li>
                  ))}
                </ul>
              )}
              {feedbackMetrics && (
                <div className="table-scroll">
                  <table className="data-table">
                    <thead><tr><th>反馈指标</th><th className="num">值</th></tr></thead>
                    <tbody>
                      {Object.entries(feedbackMetrics).map(([k, v]) => (
                        <tr key={k}>
                          <td>{k}</td>
                          <td className="num">{v == null ? "—" : typeof v === "number" ? v.toFixed(4) : String(v)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          {(result.params && Object.keys(result.params).length > 0) && (
            <div className="muted small">模型参数：{JSON.stringify(result.params)}</div>
          )}

          {result.report_md && (
            <details className="advanced-block">
              <summary>查看完整 Metron 报告（Markdown）</summary>
              <pre className="metron-report">{result.report_md}</pre>
            </details>
          )}
        </>
      )}
    </div>
  );
}
