import { type CSSProperties, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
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
    <div className="ov-loading" aria-label="正在加载今日大盘判断与因子投资建议">
      <div className="ov-skel ov-skel-hero" />
      <div className="ov-skel-row">
        {Array.from({ length: 3 }, (_, i) => (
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

function buildFallbackJudgment(data: ResearchOverview) {
  const dist = data.regime.distance ?? 0;
  const distPct = dist * 100;
  if (data.regime.label === "bull") {
    return {
      stance: "attack" as const,
      stance_label: "顺势进攻",
      position_range: "70% – 90%",
      target_position: 0.8,
      headline: `大盘处于上升趋势（高于年线 ${distPct >= 0 ? "+" : ""}${distPct.toFixed(1)}%），建议积极持仓`,
      summary: "沪深300稳居 200 日均线（年线）上方，市场整体风险偏好回升，可顺势配置强势行业与因子精选标的。",
      ret_20d: null,
      ret_60d: null,
      sectors_as_of: data.regime.as_of ?? null,
      top_sectors: [],
      weak_sectors: [],
    };
  }
  if (data.regime.label === "chop") {
    return {
      stance: "balance" as const,
      stance_label: "均衡配置",
      position_range: "40% – 60%",
      target_position: 0.5,
      headline: `大盘围绕年线震荡（偏离 ${distPct >= 0 ? "+" : ""}${distPct.toFixed(1)}%），建议半仓均衡`,
      summary: "指数在 200 日年线附近拉锯，建议保留一半现金，逢低分批配置低波动、筹码稳定的高分标的。",
      ret_20d: null,
      ret_60d: null,
      sectors_as_of: data.regime.as_of ?? null,
      top_sectors: [],
      weak_sectors: [],
    };
  }
  return {
    stance: "defend" as const,
    stance_label: "防守控仓",
    position_range: "10% – 30%",
    target_position: 0.2,
    headline: `大盘位于年线下方弱势区（低于年线 ${Math.abs(distPct).toFixed(1)}%），建议防守控仓`,
    summary: "沪深300处于 200 日年线下方，首要任务是控制回撤、保住本金：建议保留 70% 以上现金，仅小仓位参与低换手、低波动的抗跌标的。",
    ret_20d: null,
    ret_60d: null,
    sectors_as_of: data.regime.as_of ?? null,
    top_sectors: [],
    weak_sectors: [],
  };
}

export function Overview({
  onError,
  onInspectSymbol,
  onApplyPicksToPaper,
}: {
  onError: (msg: string) => void;
  onInspectSymbol?: (symbol: string) => void;
  onApplyPicksToPaper?: (weights: Record<string, number>) => void;
}) {
  const query = useQuery({ queryKey: ["research-overview"], queryFn: getResearchOverview });
  const data = query.data ?? null;
  const [failure, setFailure] = useState<string | null>(null);

  useEffect(() => {
    if (!query.error) return;
    const message = (query.error as Error).message;
    setFailure(message);
    onError(message);
  }, [query.error, onError]);

  const load = () => {
    setFailure(null);
    void query.refetch();
  };

  if (query.isPending && !data) return <Skeleton />;
  if (!data) {
    return (
      <div className="ov-error">
        <h2>研究结果暂不可读</h2>
        <p>{failure ?? "API 未返回研究简报。"}</p>
        <button className="btn btn-solid" onClick={() => void load()}>
          重新读取
        </button>
      </div>
    );
  }

  const judgment = data.market_judgment ?? buildFallbackJudgment(data);
  const advice = data.advice ?? {
    as_of: data.regime.as_of ?? null,
    source_label: "多因子综合打分",
    score_method: "算法分 = Σ(因子截面百分位 × ICIR 归一化权重) × 100（逐因子明细随量化研究结果生成）",
    style_headline: "当前算法偏好：低换手筹码沉淀 + 低波动抗跌 + 缩量回调蓄势",
    style_summary: "追高放量热门股胜率偏低；综合低换手、低波动与短期回调企稳的多因子打分更具持续超额。",
    principles: [
      {
        title: "避开放量爆炒，优选筹码沉淀",
        detail: "成交额与换手率越温和，主力筹码越稳定，未来跑赢概率更高。",
        factor_name: data.factors[0]?.name ?? "成交额均值",
        direction: "越低越好",
      },
      {
        title: "优选走势平稳，拒绝大起大落",
        detail: "日内振幅与波动率越小的股票，弱势行情中抗跌性越强。",
        factor_name: data.factors[1]?.name ?? "波动率",
        direction: "越低越好",
      },
      {
        title: "买在回调蓄势，不追连续急涨",
        detail: "短期冲高后容易回落，缩量回调企稳的标的性价比更高。",
        factor_name: data.factors[2]?.name ?? "短期反转",
        direction: "越低越好",
      },
    ],
    picks: [],
  };

  const topFactors = data.factors.slice(0, 5);
  const maxStrength = topFactors[0]?.strength ?? 1;
  const strategies = data.strategies.slice(0, 3);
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

  const stanceTone =
    judgment.stance === "attack"
      ? "good"
      : judgment.stance === "balance"
        ? "warn"
        : "bad";

  const topSectors = judgment.top_sectors ?? [];
  const weakSectors = judgment.weak_sectors ?? [];
  const principles = advice.principles ?? [];
  const picks = advice.picks ?? [];

  const handleApplyPaper = () => {
    if (!onApplyPicksToPaper || picks.length === 0) return;
    const weights: Record<string, number> = {};
    for (const p of picks) {
      weights[p.symbol] = p.weight;
    }
    onApplyPicksToPaper(weights);
  };

  return (
    <div className="ov ov-compact">
      <div className="ov-topline">
        <div className="eyebrow">
          今日投资决策台 · 大盘分析与量化投资建议
        </div>
        <div className="ov-topline-meta">
          <span className={`dot ${data.verdict.tone}`} />
          <span>数据截至 {data.regime.as_of ?? data.data.last_date ?? "—"}</span>
          <span className="sep">·</span>
          <span>覆盖 {data.data.symbols.toLocaleString()} 只股票</span>
        </div>
      </div>

      {/* ── 第一部分：大盘判断与行业风向 ── */}
      <section className="market-judgment-grid" aria-label="今日大盘判断">
        <article className="panel judgment-main">
          <div className="judgment-top">
            <div className={`verdict-flag ${toneClass(stanceTone)}`}>
              <span>一、大盘分析与仓位建议 · {data.regime.label_cn}</span>
              <b>{judgment.stance_label}</b>
            </div>
            <div className="position-box">
              <span>算法建议总仓位</span>
              <strong>{judgment.position_range}</strong>
            </div>
          </div>

          <h1>{judgment.headline}</h1>
          <p className="ov-lede">{judgment.summary}</p>

          <div className="judgment-kpis">
            <div className="judgment-kpi">
              <span>沪深 300 指数</span>
              <b>{num(data.regime.close, 0)}</b>
              <small>200 日年线 {num(data.regime.ma200, 0)}</small>
            </div>
            <div className="judgment-kpi">
              <span>距 200 日年线</span>
              <b className={(data.regime.distance ?? 0) >= 0 ? "up" : "down"}>
                {pct(data.regime.distance)}
              </b>
              <small>{(data.regime.distance ?? 0) >= 0 ? "站上年线（偏强）" : "跌破年线（偏弱）"}</small>
            </div>
            <div className="judgment-kpi">
              <span>大盘近 20 日涨跌</span>
              <b className={(judgment.ret_20d ?? 0) >= 0 ? "up" : "down"}>
                {pct(judgment.ret_20d)}
              </b>
              <small>短期市场温度</small>
            </div>
            <div className="judgment-kpi">
              <span>大盘近 60 日涨跌</span>
              <b className={(judgment.ret_60d ?? 0) >= 0 ? "up" : "down"}>
                {pct(judgment.ret_60d)}
              </b>
              <small>中期市场趋势</small>
            </div>
          </div>

          <div className="judgment-links">
            <span className="muted small">
              算法已按上述风格选出 {picks.length} 只候选 · 依据 {advice.source_label}
            </span>
            <a className="judgment-jump" href="#advice-picks">
              看今日精选 ↓
            </a>
          </div>

          <div className="judgment-spark">
            <div
              className="regime-meter"
              style={{ "--regime-p": `${ringPercent}%` } as CSSProperties}
              aria-hidden="true"
            >
              <i />
            </div>
            <Sparkline
              values={data.regime.spark.map((point) => point.value)}
              color="var(--accent)"
              height={46}
            />
          </div>
        </article>

        <aside className="panel sector-wind-panel">
          <header className="panel-head">
            <div>
              <h2>行业冷热风向（近 20 日）</h2>
            </div>
            <span className="panel-note">资金正在流向哪里</span>
          </header>

          {topSectors.length > 0 ? (
            <>
              <div className="sector-group-label">强势领涨行业（顺势关注）</div>
              <div className="sector-list">
                {topSectors.map((sec, idx) => (
                  <div className="sector-row" key={sec.board}>
                    <span className="sector-rank">{idx + 1}</span>
                    <b className="sector-name">{sec.board}</b>
                    <span className={`sector-mom ${sec.momentum_20d >= 0 ? "up" : "down"}`}>
                      {pct(sec.momentum_20d)}
                    </span>
                    <small className="muted">
                      相对大盘 {pct(sec.rel_strength_20d)}
                    </small>
                  </div>
                ))}
              </div>
              {weakSectors.length > 0 && (
                <>
                  <div className="sector-group-label weak-label">近期走弱行业（谨慎抄底）</div>
                  <div className="sector-weak-pills">
                    {weakSectors.map((sec) => (
                      <span className="weak-pill" key={sec.board}>
                        {sec.board} <b>{pct(sec.momentum_20d)}</b>
                      </span>
                    ))}
                  </div>
                </>
              )}
            </>
          ) : (
            <div className="panel-empty">暂无板块行情数据。</div>
          )}
        </aside>
      </section>

      {/* ── 第二部分：算法历史成绩单（精简 3 项指标，先给信任锚点） ── */}
      <section className="ov-metrics" aria-label="核心研究指标">
        <Metric
          plain="这套算法历史每年赚多少"
          label="组合年化收益"
          value={pct(data.headline_metrics.annual_return)}
          foot={strategies[0]?.note ?? "最近一次多因子组合验证"}
          tone={(data.headline_metrics.annual_return ?? 0) >= 0 ? "good" : "bad"}
        />
        <Metric
          plain="每年比沪深 300 多赚多少"
          label="对指数年化超额"
          value={pct(data.headline_metrics.excess_vs_index)}
          foot="对比沪深 300 全收益指数"
          tone={(data.headline_metrics.excess_vs_index ?? 0) > 0 ? "good" : "warn"}
        />
        <Metric
          plain="历史上最差时亏过多少"
          label="历史最大回撤"
          value={pct(data.headline_metrics.max_drawdown)}
          foot="为什么熊市必须控仓的原因"
          tone={(data.headline_metrics.max_drawdown ?? 0) < -0.4 ? "bad" : "warn"}
        />
      </section>

      {/* ── 第三部分：因子算法给出的投资建议 ── */}
      <section className="panel advice-panel" aria-label="因子算法投资建议">
        <header className="panel-head advice-head">
          <div>
            <div className="eyebrow">三、量化模型投资建议</div>
            <h2>{advice.style_headline}</h2>
            <p className="advice-sub">{advice.style_summary}</p>
          </div>
          {onApplyPicksToPaper && picks.length > 0 && (
            <button className="btn btn-solid" onClick={handleApplyPaper}>
              一键将今日精选股放入模拟盘 →
            </button>
          )}
        </header>

        <details className="principles-fold">
          <summary>
            为什么选这些股：{principles.length} 条选股原则
            <span className="muted small">（点开看每条依据的指标）</span>
          </summary>
          <div className="principles-grid">
            {principles.map((p, idx) => (
              <div className="principle-card" key={p.title}>
                <div className="principle-top">
                  <span className="principle-no">原则 0{idx + 1}</span>
                  <span className="principle-badge">
                    依据指标：{p.factor_name}（{p.direction}）
                  </span>
                </div>
                <h3>{p.title}</h3>
                <p>{p.detail}</p>
              </div>
            ))}
          </div>
        </details>

        <div className="picks-header" id="advice-picks">
          <div>
            <h3>
              因子算法精选候选股（Top {picks.length}）
            </h3>
            <span className="muted small">
              综合有效因子打分并剔除 ST 与高风险波动股 · 选股截面 {advice.as_of ?? "最新"} · 建议单票等权分散，结合上方大盘建议总仓位（{judgment.position_range}）执行
            </span>
            {advice.score_method && (
              <span className="muted small score-method">{advice.score_method}</span>
            )}
          </div>
        </div>

        {picks.length > 0 ? (
          <div className="picks-grid">
            {picks.map((pick) => (
              <div className="pick-card" key={pick.symbol}>
                <div className="pick-card-top">
                  <div className="pick-identity">
                    <span className="pick-rank">#{pick.rank}</span>
                    <div>
                      <b className="pick-name">{pick.name}</b>
                      <span className="pick-code">{pick.symbol}</span>
                    </div>
                  </div>
                  <div className="pick-score" title="多因子截面百分制综合评分">
                    <b>{pick.score != null ? pick.score.toFixed(1) : "—"}</b>
                    <small>算法分</small>
                  </div>
                </div>

                <div className="pick-metrics">
                  <div>
                    <span>最新收盘</span>
                    <b>{pick.close != null ? `¥${pick.close.toFixed(2)}` : "—"}</b>
                  </div>
                  <div>
                    <span>近 20 日涨跌</span>
                    <b className={(pick.ret_20d ?? 0) >= 0 ? "up" : "down"}>
                      {pct(pick.ret_20d)}
                    </b>
                  </div>
                  <div>
                    <span>建议占组合</span>
                    <b>{pct(pick.weight, 1, false)}</b>
                  </div>
                </div>

                <div className="pick-tags">
                  {(pick.tags ?? []).map((tag) => (
                    <span className="pick-tag" key={tag}>
                      {tag}
                    </span>
                  ))}
                </div>

                {(pick.breakdown ?? []).length > 0 ? (
                  <details className="pick-breakdown">
                    <summary>算法分怎么算（逐因子贡献）</summary>
                    <table>
                      <thead>
                        <tr>
                          <th>因子</th>
                          <th>权重</th>
                          <th>截面分位</th>
                          <th>贡献</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(pick.breakdown ?? []).map((item) => (
                          <tr key={item.factor}>
                            <td title={item.factor}>{item.name}</td>
                            <td>{pct(item.weight, 1, false)}</td>
                            <td>{pct(item.rank, 0, false)}</td>
                            <td className={item.contribution >= 0 ? "up" : "down"}>
                              {item.contribution >= 0 ? "+" : ""}
                              {item.contribution.toFixed(1)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                      <tfoot>
                        <tr>
                          <td colSpan={3}>算法分（各因子贡献合计）</td>
                          <td>{pick.score != null ? pick.score.toFixed(1) : "—"}</td>
                        </tr>
                      </tfoot>
                    </table>
                  </details>
                ) : (
                  <p className="pick-note muted small">{pick.reason}</p>
                )}

                {onInspectSymbol && (
                  <div className="pick-actions">
                    <button
                      className="btn btn-ghost full"
                      onClick={() => onInspectSymbol(pick.symbol)}
                    >
                      看 K 线走势与回测 →
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        ) : (
          <div className="panel-empty">
            暂无候选股记录。可前往「因子实验室」运行一次全市场因子扫描。
          </div>
        )}
      </section>

      {/* ── 第四部分（折叠）：专业量化研究底稿（保留完整 DOM 数据供复核与测试） ── */}
      <details className="ov-more">
        <summary>
          <span>展开专业量化研究底稿</span>
          <small>研究结论 ({data.verdict.headline}) · 因子 IC 原表 · 资金容量边界 · 模型对比 · 风险提示</small>
        </summary>
        <div className="ov-more-body">
          <section className="ov-grid today-grid">
            <article className="panel signal-panel">
              <header className="panel-head">
                <div>
                  <h2>底层有效因子排行榜</h2>
                </div>
                <span className="panel-note">按预测力 |IC| 排序 · 近 12 期复核</span>
              </header>
              <div className="signal-list">
                {topFactors.map((factor, index) => (
                  <div className="signal-row" key={`${factor.factor}-${index}`}>
                    <span className="signal-rank">{String(index + 1).padStart(2, "0")}</span>
                    <div className="signal-main">
                      <div className="signal-title">
                        <b>{factor.name}</b>
                        <span className={`signal-tag ${factor.direction === "正向" ? "pos" : "neg"}`}>
                          {factor.direction === "正向" ? "越高越好" : "越低越好"}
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
                        近 12 期 {num(factor.recent_ic, 4)} · 稳定性 {num(factor.ic_ir, 2)}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </article>

            <article className="panel insight-panel">
              <header className="panel-head">
                <div>
                  <h2>{data.verdict.headline}</h2>
                </div>
                <span className="panel-note">{data.verdict.label}</span>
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

          <section className="ov-grid">
            <article className="panel capacity-panel">
              <header className="panel-head">
                <div>
                  <h2>资金规模边界</h2>
                </div>
                <span className="panel-note">含印花税与交易冲击成本</span>
              </header>
              <div className="capacity-rows">
                {data.capacity.map((row) => {
                  const width = Math.max(3, (Math.abs(row.excess_annual ?? 0) / capacityMax) * 100);
                  const negative = (row.excess_annual ?? 0) < 0;
                  return (
                    <div className="capacity-row" key={row.key}>
                      <span className="capacity-label">{row.label}</span>
                      <div className="capacity-track">
                        <i className={negative ? "neg" : "pos"} style={{ width: `${width}%` }} />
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
              </div>
            </article>

            <article className="panel model-panel">
              <header className="panel-head">
                <div>
                  <h2>AI 模型与线性基准对照</h2>
                </div>
                <span className="panel-note">非线性模型必须跑赢简单基准</span>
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
              </div>
            </article>
          </section>

          <section className="ov-risks">
            <div className="risk-grid">
              {data.risks.map((risk) => (
                <div className={`risk-card ${risk.level}`} key={risk.key}>
                  <span className="risk-level">
                    {risk.level === "high" ? "高" : risk.level === "medium" ? "中" : "低"}
                  </span>
                  <h3>{risk.title}</h3>
                  <p>{risk.detail}</p>
                </div>
              ))}
            </div>
          </section>

          <div className="extra-facts">
            <div>
              <span>最近因子运行</span>
              <b>{when(data.latest_factor_task_at)}</b>
            </div>
            <div>
              <span>对池超额（相对研究池等权，年化）</span>
              <b>{pct(data.headline_metrics.excess_annual)}</b>
            </div>
            <div>
              <span>1 亿容量（含印花税 + 冲击成本）</span>
              <b>{pct(data.headline_metrics.capacity_excess)}</b>
            </div>
          </div>
        </div>
      </details>

      <footer className="ov-footer">
        <span>MQT · 量化投研决策辅助系统</span>
        <span>
          {data.data.first_date ?? "—"} — {data.data.last_date ?? "—"} · 历史统计与算法评分仅供研究参考，不构成投资建议
        </span>
      </footer>
    </div>
  );
}

function Metric({
  plain,
  label,
  value,
  foot,
  tone,
}: {
  plain: string;
  label: string;
  value: string;
  foot: string;
  tone: "good" | "warn" | "bad" | "neutral";
}) {
  return (
    <div className={`ov-metric ${toneClass(tone)}`}>
      <span className="ov-metric-label">{plain}</span>
      <b className="ov-metric-value">{value}</b>
      <span className="ov-metric-foot">
        {label} · {foot}
      </span>
    </div>
  );
}
