import { type CSSProperties, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { getResearchOverview, type ResearchOverview } from "../api";
import { QuickActions } from "./QuickActions";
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

function buildFallbackJudgment(
  data: ResearchOverview,
): NonNullable<ResearchOverview["market_judgment"]> {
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
  onOpenResearch,
}: {
  onError: (msg: string) => void;
  onInspectSymbol?: (symbol: string) => void;
  onApplyPicksToPaper?: (weights: Record<string, number>) => void;
  onOpenResearch?: () => void;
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

  const picks = advice.picks ?? [];

  const handleApplyPaper = () => {
    if (!onApplyPicksToPaper || picks.length === 0) return;
    const weights: Record<string, number> = {};
    for (const p of picks) {
      weights[p.symbol] = p.weight;
    }
    onApplyPicksToPaper(weights);
  };

  const stateLabels: Record<string, string> = { bull: "牛市", chop: "震荡", bear: "熊市" };
  const stateKey = judgment.state_key ?? data.regime.label;
  const stateLabel = stateLabels[stateKey] ?? data.regime.label_cn;
  const activeFactors = judgment.active_factors ?? [];
  const maxWeight = Math.max(0.01, ...activeFactors.map((f) => Math.abs(f.weight)));
  const algorithm = data.algorithm ?? null;
  const stateChanged =
    advice.state_key != null && judgment.state_key != null && advice.state_key !== judgment.state_key;

  return (
    <div className="ov ov-compact">
      <div className="ov-topline">
        <div className="eyebrow">今日决策 · 三态轮动</div>
        <div className="ov-topline-right">
          <div className="ov-topline-meta">
            <span className={`dot ${data.verdict.tone}`} />
            <span>数据截至 {data.regime.as_of ?? data.data.last_date ?? "—"}</span>
            <span className="sep">·</span>
            <span>覆盖 {data.data.symbols.toLocaleString()} 只股票</span>
          </div>
          <QuickActions onError={onError} />
        </div>
      </div>

      {/* ── 一、算法当前状态 ── */}
      <section className="market-judgment-grid" aria-label="算法当前状态">
        <article className="panel judgment-main">
          <div className="judgment-top">
            <div className={`verdict-flag ${toneClass(stanceTone)}`}>
              <span>当前状态 · {stateLabel}</span>
              <b>{judgment.stance_label}</b>
            </div>
            <div className="position-box">
              <span>持仓</span>
              <strong>{judgment.position_range}</strong>
            </div>
          </div>

          <h1>{judgment.headline}</h1>
          {judgment.summary && <p className="judgment-summary">{judgment.summary}</p>}

          <div className="judgment-kpis">
            <div className="judgment-kpi">
              <span>沪深 300 指数</span>
              <b>{num(data.regime.close, 0)}</b>
              <small>200 日年线 {num(data.regime.ma200, 0)}</small>
            </div>
            <div className="judgment-kpi">
              <span>上轨 / 下轨（年线 ±2%）</span>
              <b>
                <span className="up">{num(judgment.flip_up, 0)}</span>
                <span className="muted"> / </span>
                <span className="down">{num(judgment.flip_down, 0)}</span>
              </b>
              <small>上轨切牛市 / 下轨切熊市</small>
            </div>
            <div className="judgment-kpi">
              <span>该状态样本外期数</span>
              <b>{judgment.state_months != null ? `${judgment.state_months} 期` : "—"}</b>
              <small>样本外月数</small>
            </div>
            <div className="judgment-kpi">
              <span>该状态平均超额</span>
              <b className={(judgment.state_excess ?? 0) >= 0 ? "up" : "down"}>
                {pct(judgment.state_excess)}
              </b>
              <small>胜率 {pct(judgment.state_win_rate, 0, false)}</small>
            </div>
          </div>

          {((judgment.top_sectors?.length ?? 0) > 0 || (judgment.weak_sectors?.length ?? 0) > 0) && (
            <div className="judgment-sectors">
              {(judgment.top_sectors?.length ?? 0) > 0 && (
                <div className="sector-group">
                  <span className="sector-group-label">强势行业</span>
                  {(judgment.top_sectors ?? []).map((sector) => (
                    <span className="sector-chip up" key={sector.board}>
                      {sector.board} <b>{pct(sector.momentum_20d)}</b>
                    </span>
                  ))}
                </div>
              )}
              {(judgment.weak_sectors?.length ?? 0) > 0 && (
                <div className="sector-group">
                  <span className="sector-group-label weak">弱势行业</span>
                  {(judgment.weak_sectors ?? []).map((sector) => (
                    <span className="sector-chip down" key={sector.board}>
                      {sector.board} <b>{pct(sector.momentum_20d)}</b>
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}

          <div className="judgment-links">
            <span className="muted small">
              持仓 {advice.as_of ?? "—"}
              {advice.state_label ? ` · ${advice.state_label}因子集` : ""}
              {stateChanged ? ` · 当前${stateLabel}` : ""}
            </span>
            <a className="judgment-jump" href="#advice-picks">
              看算法持仓 ↓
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

        <aside className="panel algo-factor-panel">
          <header className="panel-head">
            <div>
              <h2>当前启用的因子</h2>
            </div>
            <span className="panel-note">{stateLabel}因子集 · {activeFactors.length} 个</span>
          </header>
          {activeFactors.length > 0 ? (
            <div className="active-factor-list">
              {activeFactors.map((f) => (
                <div className="active-factor-row" key={f.factor}>
                  <div className="active-factor-title">
                    <b>{f.name}</b>
                    <span className={f.weight >= 0 ? "up" : "down"}>
                      {f.weight >= 0 ? "+" : ""}
                      {f.weight.toFixed(3)}
                    </span>
                  </div>
                  <div className="active-factor-track">
                    <i
                      className={f.weight >= 0 ? "pos" : "neg"}
                      style={{ width: `${(Math.abs(f.weight) / maxWeight) * 100}%` }}
                    />
                  </div>
                  <small className="muted">
                    {f.direction}
                    {f.recent_ic != null ? ` · 近 12 期 IC ${f.recent_ic.toFixed(3)}` : ""}
                    {f.stale ? " · 近期失效" : ""}
                  </small>
                </div>
              ))}
            </div>
          ) : (
            <div className="panel-empty">当前状态没有可展示的因子权重，请先运行一次三态 Regime。</div>
          )}
        </aside>
      </section>

      {/* ── 二、算法构成 ── */}
      {algorithm && (
        <section className="panel algo-panel" aria-label="算法构成">
          <header className="panel-head">
            <div>
              <div className="eyebrow">二、算法构成</div>
              <h2>{algorithm.name}</h2>
              <p className="muted small">{algorithm.version}</p>
            </div>
            <span className="panel-note">状态 · 因子 · 权重</span>
          </header>

          <div className="algo-facts">
            <span><b>标的</b>{algorithm.universe}</span>
            <span><b>频率</b>{algorithm.frequency}</span>
            <span><b>持仓</b>Top {algorithm.top_k} 等权</span>
            <span><b>成本</b>{algorithm.cost}</span>
            <span><b>定权</b>{algorithm.train_note}</span>
          </div>

          <div className="algo-states">
            {(algorithm.states ?? []).map((state) => (
              <article
                className={`algo-state${state.key === stateKey ? " active" : ""}`}
                key={state.key}
              >
                <div className="algo-state-head">
                  <h3>{state.label}</h3>
                  {state.key === stateKey && <span className="algo-current">当前</span>}
                </div>
                <p className="muted small">{state.rule}</p>
                <div className="algo-factor-chips">
                  {(state.factors ?? []).map((f) => (
                    <span className="algo-chip" key={f.factor}>
                      {f.name}
                      <b className={f.weight >= 0 ? "up" : "down"}>
                        {f.weight >= 0 ? "+" : ""}
                        {f.weight.toFixed(2)}
                      </b>
                    </span>
                  ))}
                </div>
                <div className="algo-state-stats">
                  样本外 {state.months ?? 0} 期 · 平均超额 {pct(state.excess_annual)} · 胜率{" "}
                  {pct(state.win_rate, 0, false)}
                </div>
              </article>
            ))}
          </div>

          <div className="algo-oos">
            <div><span>样本外</span><b>{algorithm.oos_months ?? "—"} 期</b></div>
            <div><span>年化</span><b>{pct(algorithm.oos_annual)}</b></div>
            <div><span>基准</span><b>{pct(algorithm.oos_benchmark)}</b></div>
            <div><span>净超额</span><b className={(algorithm.oos_excess ?? 0) >= 0 ? "up" : "down"}>{pct(algorithm.oos_excess)}</b></div>
            <div><span>最大回撤</span><b className="down">{pct(algorithm.oos_drawdown)}</b></div>
            <div><span>Sharpe</span><b>{num(algorithm.oos_sharpe, 2)}</b></div>
            <div><span>换手</span><b>{pct(algorithm.avg_turnover, 0, false)}</b></div>
          </div>

          {(algorithm.caveats?.length ?? 0) > 0 && (
            <details className="algo-caveats">
              <summary>算法局限与口径说明</summary>
              <ul>
                {(algorithm.caveats ?? []).map((note) => (
                  <li key={note}>{note}</li>
                ))}
              </ul>
            </details>
          )}
        </section>
      )}

      {/* ── 三、算法给出的个股 ── */}
      <section className="panel advice-panel" aria-label="算法持仓">
        <header className="panel-head advice-head">
          <div>
            <div className="eyebrow">三、持仓</div>
            <h2>{advice.style_headline}</h2>
            <p className="muted small">
              {advice.as_of ?? "—"} · {advice.state_label ?? "—"}因子集
              {stateChanged ? ` · 当前${stateLabel}` : ""}
            </p>
            {advice.style_summary && <p className="advice-sub">{advice.style_summary}</p>}
          </div>
          {onApplyPicksToPaper && picks.length > 0 && (
            <button className="btn btn-solid" onClick={handleApplyPaper}>
              一键将这批持仓放入模拟盘 →
            </button>
          )}
        </header>

        <div className="picks-header" id="advice-picks">
          <div>
            <h3>算法持仓（Top {picks.length}，等权）</h3>
            <span className="muted small">算法分 = Σ(因子分位 × ICIR 权重) × 100</span>
          </div>
        </div>

        {picks.length > 0 ? (
          <div className="picks-grid">
            {picks.map((pick) => {
              const ordered = [...(pick.breakdown ?? [])].sort(
                (a, b) => Math.abs(b.contribution) - Math.abs(a.contribution),
              );
              return (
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

                  {ordered.length > 0 && (
                    <div className="pick-contrib">
                      {ordered.slice(0, 3).map((item) => (
                        <span key={item.factor}>
                          {item.name}
                          <b className={item.contribution >= 0 ? "up" : "down"}>
                            {item.contribution >= 0 ? "+" : ""}
                            {item.contribution.toFixed(1)}
                          </b>
                        </span>
                      ))}
                    </div>
                  )}

                  {(pick.breakdown ?? []).length > 0 ? (
                    <details className="pick-breakdown">
                      <summary>全部 {(pick.breakdown ?? []).length} 个因子的贡献</summary>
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
              );
            })}
          </div>
        ) : (
          <div className="panel-empty">
            暂无持仓记录。可前往「因子实验室」运行一次三态 Regime。
          </div>
        )}

        {(advice.principles?.length ?? 0) > 0 && (
          <details className="principles-fold">
            <summary>选股原则与因子解释（{advice.principles?.length ?? 0} 条）</summary>
            <div className="principles-grid">
              {(advice.principles ?? []).map((item, index) => (
                <div className="principle-card" key={item.title}>
                  <div className="principle-top">
                    <span className="principle-no">{String(index + 1).padStart(2, "0")}</span>
                    <span className="principle-badge">{item.direction}</span>
                  </div>
                  <h3>{item.title}</h3>
                  <p>{item.detail}</p>
                  <span className="muted small">对应因子：{item.factor_name}</span>
                </div>
              ))}
            </div>
          </details>
        )}
      </section>

      {/* ── 第四部分（折叠）：专业量化研究底稿（保留完整 DOM 数据供复核与测试） ── */}
      <details className="ov-more">
        <summary>
          <span>展开专业量化研究底稿（只读摘要）</span>
          <small>研究结论 ({data.verdict.headline}) · 因子 IC 原表 · 资金容量边界 · 模型对比 · 风险提示</small>
        </summary>
        <div className="ov-more-body">
          {onOpenResearch && (
            <div className="ov-more-links">
              <button className="btn" onClick={onOpenResearch}>
                去因子实验室重跑或调参 →
              </button>
            </div>
          )}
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

          {(data.strategies?.length ?? 0) > 0 && (
            <section className="panel">
              <header className="panel-head">
                <div>
                  <h2>策略验证记录</h2>
                </div>
                <span className="panel-note">仅研究态 · 非实盘</span>
              </header>
              <div className="ov-strategy-list">
                {data.strategies.map((item) => (
                  <div className="ov-strategy-item" key={item.key}>
                    <div className="ov-strategy-head">
                      <b>{item.title}</b>
                      <span className={`status-pill ${item.status}`}>{item.status_label}</span>
                    </div>
                    <div className="muted small">
                      {item.note}
                      {item.run_at ? ` · ${when(item.run_at)}` : ""}
                    </div>
                    {item.metrics && (
                      <div className="ov-strategy-metrics">
                        <span>年化 <b className={(item.metrics.annual_return ?? 0) >= 0 ? "up" : "down"}>{pct(item.metrics.annual_return)}</b></span>
                        <span>超额 <b className={(item.metrics.excess_annual ?? 0) >= 0 ? "up" : "down"}>{pct(item.metrics.excess_annual)}</b></span>
                        <span>回撤 <b className="down">{pct(item.metrics.max_drawdown, 1, false)}</b></span>
                        {item.months != null && <span>期数 <b>{item.months}</b></span>}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}

          {(data.pipeline?.length ?? 0) > 0 && (
            <section className="panel">
              <header className="panel-head">
                <div><h2>数据管道状态</h2></div>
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
          )}

          {(data.logs?.length ?? 0) > 0 && (
            <section className="panel">
              <header className="panel-head">
                <div><h2>最近研究任务日志</h2></div>
                <span className="panel-note">{data.logs.length} 条</span>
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
              </div>
            </section>
          )}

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
            <div>
              <span>组合年化</span>
              <b>{pct(data.headline_metrics.annual_return)}</b>
            </div>
            <div>
              <span>相对沪深 300 超额</span>
              <b>{pct(data.headline_metrics.excess_vs_index)}</b>
            </div>
            <div>
              <span>最大回撤</span>
              <b className="down">{pct(data.headline_metrics.max_drawdown, 1, false)}</b>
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
