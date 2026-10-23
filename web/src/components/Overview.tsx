import { type CSSProperties, useCallback, useEffect, useState } from "react";
import { getResearchOverview, type ResearchOverview } from "../api";
import { Sparkline } from "./Sparkline";

const pct = (value: number | null | undefined, digits = 1, signed = true) => {
  if (value == null) return "—";
  const sign = signed && value > 0 ? "+" : "";
  return `${sign}${(value * 100).toFixed(digits)}%`;
};

const num = (value: number | null | undefined, digits = 2) =>
  value == null ? "—" : value.toFixed(digits);

const when = (value: string | null | undefined) =>
  value ? value.replace("T", " ").slice(0, 16) : "—";

const toneClass = (tone: string) => `tone-${tone}`;

function Skeleton() {
  return (
    <div className="ov-loading" aria-label="正在加载 AI 研究结果">
      <div className="ov-skel ov-skel-hero" />
      <div className="ov-skel-row">
        {Array.from({ length: 4 }, (_, i) => (
          <div className="ov-skel ov-skel-metric" key={i} />
        ))}
      </div>
      <div className="ov-skel-row">
        <div className="ov-skel ov-skel-panel" />
        <div className="ov-skel ov-skel-panel" />
      </div>
    </div>
  );
}

export function Overview({ onError }: { onError: (msg: string) => void }) {
  const [data, setData] = useState<ResearchOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [failure, setFailure] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setFailure(null);
    try {
      setData(await getResearchOverview());
    } catch (error) {
      const message = (error as Error).message;
      setFailure(message);
      onError(message);
    } finally {
      setLoading(false);
    }
  }, [onError]);

  useEffect(() => {
    void load();
  }, [load]);

  if (loading && !data) return <Skeleton />;
  if (!data) {
    return (
      <div className="ov-error">
        <div className="eyebrow">RESEARCH FEED OFFLINE</div>
        <h2>研究结果暂不可读</h2>
        <p>{failure ?? "API 未返回研究简报。"}</p>
        <button className="btn btn-solid" onClick={() => void load()}>
          重新读取
        </button>
      </div>
    );
  }

  const topFactors = data.factors.slice(0, 7);
  const maxStrength = topFactors[0]?.strength ?? 1;
  const strategies = data.strategies.slice(0, 3);
  const primary = strategies[0];
  const capacityMax = Math.max(
    0.01,
    ...data.capacity.map((row) => Math.abs(row.excess_annual ?? 0)),
  );
  const modelMax = Math.max(
    0.01,
    ...data.models.map((row) => Math.max(Math.abs(row.test_ic ?? 0), Math.abs(row.baseline_ic ?? 0))),
  );
  const ringPercent =
    data.regime.distance == null
      ? 50
      : Math.max(6, Math.min(94, 50 + data.regime.distance * 360));

  return (
    <div className="ov">
      <div className="ov-topline">
        <div className="eyebrow">
          AI RESEARCH BRIEF · {data.snapshot_label ?? "实时研究结果"}
        </div>
        <div className="ov-topline-meta">
          <span className={`dot ${data.verdict.tone}`} />
          <span>研究引擎已更新</span>
          <span className="sep">/</span>
          <span>{when(data.generated_at)}</span>
        </div>
      </div>

      <section className="ov-hero">
        <div className="ov-hero-main">
          <div className={`verdict-flag ${toneClass(data.verdict.tone)}`}>
            <span>{data.verdict.label}</span>
            <b>{data.verdict.score}</b>
          </div>
          <h1>{data.verdict.headline}</h1>
          <p className="ov-lede">{data.verdict.subline}</p>
          <div className="ov-hero-foot">
            <div>
              <span>最近因子运行</span>
              <b>{when(data.latest_factor_task_at)}</b>
            </div>
            <div>
              <span>数据覆盖</span>
              <b>
                {data.data.symbols.toLocaleString()} 标的 · {data.data.bars.toLocaleString()} 根
              </b>
            </div>
            <div>
              <span>指数截止</span>
              <b>{data.data.benchmark_last_date ?? "—"}</b>
            </div>
          </div>
        </div>

        <aside className={`regime-card ${data.regime.label}`}>
          <div className="eyebrow">MARKET REGIME</div>
          <div
            className="regime-ring"
            style={{ "--regime-p": `${ringPercent}%` } as CSSProperties}
          >
            <div className="regime-ring-inner">
              <strong>{data.regime.label_cn}</strong>
              <span>{pct(data.regime.distance)} vs MA200</span>
            </div>
          </div>
          <Sparkline
            values={data.regime.spark.map((point) => point.value)}
            color="var(--text-2)"
            height={58}
          />
          <dl className="regime-facts">
            <div>
              <dt>全收益指数</dt>
              <dd>{num(data.regime.close, 0)}</dd>
            </div>
            <div>
              <dt>MA200</dt>
              <dd>{num(data.regime.ma200, 0)}</dd>
            </div>
            <div>
              <dt>截至</dt>
              <dd>{data.regime.as_of ?? "—"}</dd>
            </div>
          </dl>
        </aside>
      </section>

      <section className="ov-metrics" aria-label="核心研究指标">
        <Metric
          label="组合年化"
          value={pct(data.headline_metrics.annual_return)}
          foot={primary?.note ?? "最近一次组合读数"}
          tone={(data.headline_metrics.annual_return ?? 0) >= 0 ? "good" : "bad"}
        />
        <Metric
          label="对池超额"
          value={pct(data.headline_metrics.excess_annual)}
          foot="相对研究池等权，年化"
          tone={(data.headline_metrics.excess_annual ?? 0) > 0.02 ? "good" : "warn"}
        />
        <Metric
          label="对指数超额"
          value={pct(data.headline_metrics.excess_vs_index)}
          foot="沪深300 全收益"
          tone={(data.headline_metrics.excess_vs_index ?? 0) > 0 ? "good" : "warn"}
        />
        <Metric
          label="最大回撤"
          value={pct(data.headline_metrics.max_drawdown)}
          foot="同一月度网格"
          tone={(data.headline_metrics.max_drawdown ?? 0) < -0.4 ? "bad" : "warn"}
        />
        <Metric
          label="1 亿容量"
          value={pct(data.headline_metrics.capacity_excess)}
          foot="含印花税 + 冲击成本"
          tone={(data.headline_metrics.capacity_excess ?? 0) < 0 ? "bad" : "good"}
        />
      </section>

      <section className="ov-grid">
        <article className="panel signal-panel">
          <header className="panel-head">
            <div>
              <div className="eyebrow">SIGNAL LEADERBOARD</div>
              <h2>信噪比最高的截面信号</h2>
            </div>
            <span className="panel-note">按 |IC| 排序 · 近 12 期复核</span>
          </header>

          <div className="signal-scale">
            <span>0</span>
            <span>|IC|</span>
            <span>{num(maxStrength, 2)}</span>
          </div>
          <div className="signal-list">
            {topFactors.length === 0 && (
              <div className="panel-empty">尚无因子结果。运行一次挖掘后会自动出现在这里。</div>
            )}
            {topFactors.map((factor, index) => (
              <div className="signal-row" key={`${factor.factor}-${index}`}>
                <span className="signal-rank">{String(index + 1).padStart(2, "0")}</span>
                <div className="signal-main">
                  <div className="signal-title">
                    <b>{factor.name}</b>
                    <span className={`signal-tag ${factor.direction === "正向" ? "pos" : "neg"}`}>
                      {factor.direction}
                    </span>
                    <span className="signal-cat">{factor.group}</span>
                    {factor.stale && <span className="signal-tag stale">近期失效</span>}
                  </div>
                  <div className="signal-track">
                    <i
                      style={{ width: `${Math.max(4, (factor.strength / maxStrength) * 100)}%` }}
                    />
                  </div>
                </div>
                <div className="signal-values">
                  <b>{num(factor.ic_mean, 4)}</b>
                  <span>
                    近 {num(factor.recent_ic, 4)} · ICIR {num(factor.ic_ir, 2)}
                  </span>
                </div>
              </div>
            ))}
          </div>
          <footer className="panel-foot">
            <span>方向为「反向」表示因子值越低越好</span>
            <span>噪声阈值 0.037</span>
          </footer>
        </article>

        <article className="panel strategy-panel">
          <header className="panel-head">
            <div>
              <div className="eyebrow">STRATEGY HEALTH</div>
              <h2>组合层体检</h2>
            </div>
            <span className="panel-note">AI 自动选择 · 无需手调</span>
          </header>

          <div className="strategy-list">
            {strategies.map((strategy) => (
              <div className="strategy-card" key={strategy.key}>
                <div className="strategy-head">
                  <div>
                    <h3>{strategy.title}</h3>
                    <p>{strategy.note}</p>
                  </div>
                  <span className={`status-pill ${strategy.status}`}>{strategy.status_label}</span>
                </div>
                <div className="strategy-body">
                  <div className="strategy-chart">
                    {strategy.equity.length > 1 ? (
                      <Sparkline
                        values={strategy.equity.map((point) => point.value)}
                        color="var(--good)"
                        height={52}
                      />
                    ) : (
                      <div className="strategy-chart-placeholder">
                        <span>固定样本</span>
                        <b>{pct(strategy.metrics?.excess_annual)}</b>
                      </div>
                    )}
                  </div>
                  <div className="strategy-stats">
                    <span>
                      年化 <b>{pct(strategy.metrics?.annual_return)}</b>
                    </span>
                    <span>
                      超额 <b>{pct(strategy.metrics?.excess_annual)}</b>
                    </span>
                    <span>
                      回撤 <b>{pct(strategy.metrics?.max_drawdown)}</b>
                    </span>
                  </div>
                </div>
              </div>
            ))}
            {strategies.length === 0 && (
              <div className="panel-empty">尚无组合回测结果。研究引擎会在后台补齐。</div>
            )}
          </div>
        </article>
      </section>

      <section className="ov-grid ov-grid-wide">
        <article className="panel capacity-panel">
          <header className="panel-head">
            <div>
              <div className="eyebrow">CAPACITY CURVE</div>
              <h2>规模一大，超额就没了</h2>
            </div>
            <span className="panel-note">同时改变成本，不改变选股</span>
          </header>
          <div className="capacity-rows">
            {data.capacity.map((row) => {
              const width = Math.max(3, (Math.abs(row.excess_annual ?? 0) / capacityMax) * 100);
              const negative = (row.excess_annual ?? 0) < 0;
              return (
                <div className="capacity-row" key={row.key}>
                  <span className="capacity-label">{row.label}</span>
                  <div className="capacity-track">
                    <i
                      className={negative ? "neg" : "pos"}
                      style={{ width: `${width}%` }}
                    />
                  </div>
                  <div className="capacity-value">
                    <b className={negative ? "down" : "up"}>{pct(row.excess_annual)}</b>
                    <span>
                      年化 {pct(row.annual_return)} · 回撤 {pct(row.max_drawdown)}
                    </span>
                  </div>
                </div>
              );
            })}
            {data.capacity.length === 0 && (
              <div className="panel-empty">缺少固定样本容量快照，暂不展示规模曲线。</div>
            )}
          </div>
          <div className="capacity-scale">
            <span>负超额</span>
            <span>0</span>
            <span>正超额</span>
          </div>
        </article>

        <article className="panel insight-panel">
          <header className="panel-head">
            <div>
              <div className="eyebrow">WHAT THE AI SEES</div>
              <h2>四条结论</h2>
            </div>
            <span className="panel-note">结果优先 · 不暴露参数</span>
          </header>
          <div className="insight-list">
            {data.insights.map((insight, index) => (
              <div className={`insight ${toneClass(insight.tone)}`} key={insight.key}>
                <span className="insight-index">{String(index + 1).padStart(2, "0")}</span>
                <div>
                  <h3>{insight.title}</h3>
                  <p>{insight.body}</p>
                </div>
              </div>
            ))}
          </div>
        </article>
      </section>

      <section className="panel pipeline-panel">
        <header className="panel-head">
          <div>
            <div className="eyebrow">PIPELINE</div>
            <h2>研究流水线</h2>
          </div>
          <span className="panel-note">每一步都可复核，但不需要人调</span>
        </header>
        <div className="pipeline">
          {data.pipeline.map((step) => (
            <div className={`pipeline-step ${step.status}`} key={step.key}>
              <span className="pipeline-dot" />
              <div>
                <b>{step.label}</b>
                <span>{step.detail}</span>
              </div>
            </div>
          ))}
        </div>
      </section>

      <section className="ov-grid">
        <article className="panel model-panel">
          <header className="panel-head">
            <div>
              <div className="eyebrow">MODEL ENSEMBLE</div>
              <h2>模型对照，不迷信单一模型</h2>
            </div>
            <span className="panel-note">非线性必须跑赢线性基准</span>
          </header>
          <div className="model-list">
            {data.models.map((model) => {
              const test = Math.abs(model.test_ic ?? 0);
              const base = Math.abs(model.baseline_ic ?? 0);
              return (
                <div className="model-row" key={model.key}>
                  <div className="model-name">
                    <b>{model.name}</b>
                    <span>{model.note}</span>
                  </div>
                  <div className="model-bars">
                    <div>
                      <span>模型</span>
                      <div className="model-track">
                        <i style={{ width: `${(test / modelMax) * 100}%` }} />
                      </div>
                      <b>{num(model.test_ic, 4)}</b>
                    </div>
                    <div>
                      <span>基准</span>
                      <div className="model-track muted">
                        <i style={{ width: `${(base / modelMax) * 100}%` }} />
                      </div>
                      <b>{num(model.baseline_ic, 4)}</b>
                    </div>
                  </div>
                  <span className={`model-verdict ${model.beats_baseline ? "good" : "warn"}`}>
                    {model.beats_baseline == null ? "待对照" : model.beats_baseline ? "跑赢" : "未跑赢"}
                  </span>
                </div>
              );
            })}
            {data.models.length === 0 && <div className="panel-empty">尚无已保存模型。</div>}
          </div>
        </article>

        <article className="panel log-panel">
          <header className="panel-head">
            <div>
              <div className="eyebrow">DECISION LOG</div>
              <h2>最近研究动作</h2>
            </div>
            <span className="panel-note">AI 运行记录</span>
          </header>
          <div className="log-list">
            {data.logs.map((log) => (
              <div className="log-row" key={log.id}>
                <span className={`log-dot ${log.status}`} />
                <div className="log-main">
                  <b>{log.kind_label}</b>
                  <span>{log.summary}</span>
                </div>
                <time>{when(log.started_at)}</time>
              </div>
            ))}
            {data.logs.length === 0 && <div className="panel-empty">暂无研究任务记录。</div>}
          </div>
        </article>
      </section>

      <section className="ov-risks">
        <div className="eyebrow">KNOWN LIMITS</div>
        <div className="risk-grid">
          {data.risks.map((risk) => (
            <div className={`risk-card ${risk.level}`} key={risk.key}>
              <span className="risk-level">{risk.level === "high" ? "高" : risk.level === "medium" ? "中" : "低"}</span>
              <h3>{risk.title}</h3>
              <p>{risk.detail}</p>
            </div>
          ))}
        </div>
      </section>

      <footer className="ov-footer">
        <span>MQT · QuantTrade Research System</span>
        <span>
          {data.data.first_date ?? "—"} — {data.data.last_date ?? "—"} · 研究态，不构成投资建议
        </span>
      </footer>
    </div>
  );
}

function Metric({
  label,
  value,
  foot,
  tone,
}: {
  label: string;
  value: string;
  foot: string;
  tone: "good" | "warn" | "bad" | "neutral";
}) {
  return (
    <div className={`ov-metric ${toneClass(tone)}`}>
      <span className="ov-metric-label">{label}</span>
      <b className="ov-metric-value">{value}</b>
      <span className="ov-metric-foot">{foot}</span>
    </div>
  );
}
