"""AI 研究简报：把已落库的研究结果编排成结果优先的只读视图。

不触发任何重计算；只读取 mining_tasks / ml_models / learned_factors / bars，
并在存在固定样本快照时附带容量曲线。前端只负责呈现，不暴露调参入口。
"""

from __future__ import annotations

import json
import math
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.data.warehouse import get_bars
from mqt.db.models import Bar, LearnedFactor, MiningTask, MlModel

SNAPSHOT_PATH = Path(__file__).resolve().parents[3] / "docs" / "regime-snapshot-2026-10-08.json"

KIND_LABELS = {
    "cross_ic": "截面因子挖掘",
    "cross_ml": "截面机器学习",
    "combo": "ICIR 因子组合",
    "regime": "Regime 状态轮动",
    "timing": "因子级择时",
    "deep_factor": "LSTM 深度因子",
    "refine": "假因子校准 / 去重",
    "ortho": "风险正交化",
    "lhb_ic": "龙虎榜因子",
}

STRATEGY_TITLES = {
    "timing": "因子级择时",
    "regime": "Regime 三态轮动",
    "combo": "ICIR 因子组合",
}


def _f(value: Any, default: float | None = None) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _i(value: Any, default: int | None = None) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if value:
        return str(value)[:19]
    return None


def _result(task: MiningTask) -> dict[str, Any]:
    value = task.result
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return {}
    return value if isinstance(value, dict) else {}


def _downsample(points: Any, size: int = 90) -> list[dict[str, Any]]:
    """净值序列降采样，保留首尾与形状，避免把整段 JSON 塞给前端。"""
    if not isinstance(points, list):
        return []
    clean: list[dict[str, Any]] = []
    for point in points:
        if not isinstance(point, dict):
            continue
        value = _f(point.get("value"))
        if value is None:
            continue
        clean.append({"time": str(point.get("time") or ""), "value": value})
    if len(clean) <= size:
        return clean
    step = max(1, len(clean) // size)
    sampled = clean[::step]
    if sampled[-1] != clean[-1]:
        sampled.append(clean[-1])
    return sampled


def _metrics(value: Any) -> dict[str, float | None]:
    raw = value if isinstance(value, dict) else {}
    keys = (
        "annual_return",
        "benchmark_annual",
        "excess_annual",
        "cum_return",
        "max_drawdown",
        "volatility",
        "sharpe",
        "win_rate",
        "beat_ratio",
        "avg_turnover",
        "index_coverage",
        "index_annual",
        "excess_vs_index",
    )
    return {key: _f(raw.get(key)) for key in keys}


def _strategy_result_ok(task: MiningTask) -> bool:
    result = _result(task)
    view = result.get("out_of_sample") if isinstance(result.get("out_of_sample"), dict) else result
    months = _i(view.get("months") or result.get("months"))
    return months is not None and 12 <= months <= 300


def _latest_by_kind(tasks: list[MiningTask], kind: str, *, strategy: bool = False) -> MiningTask | None:
    for task in tasks:
        if task.kind == kind and task.status == "done" and _result(task):
            if strategy and not _strategy_result_ok(task):
                continue
            return task
    return None


def _strategy(task: MiningTask | None) -> response.OverviewStrategy | None:
    if task is None:
        return None
    result = _result(task)
    view = result.get("out_of_sample") if isinstance(result.get("out_of_sample"), dict) else result
    assert isinstance(view, dict)
    metrics = _metrics(view.get("metrics") or result.get("metrics"))
    months = _i(view.get("months") or result.get("months"))
    out_of_sample = bool(result.get("out_of_sample"))
    excess = metrics.get("excess_annual")
    excess_index = metrics.get("excess_vs_index")
    drawdown = metrics.get("max_drawdown")

    if months is None or months < 24:
        status, status_label = "insufficient", "样本不足"
    elif out_of_sample and (excess or 0) > 0 and (drawdown or 0) > -0.4:
        status, status_label = "validated", "样本外验证"
    elif (excess or 0) > 0:
        status, status_label = "watch", "观察中"
    else:
        status, status_label = "research", "研究态"

    note_bits = [f"{months} 期" if months else "期数未知"]
    if out_of_sample:
        note_bits.append("样本外")
    if excess is not None:
        note_bits.append(f"对池超额 {excess * 100:+.1f}%/年")
    if excess_index is not None:
        note_bits.append(f"对指数 {excess_index * 100:+.1f}%/年")

    return response.OverviewStrategy(
        key=task.kind,
        title=STRATEGY_TITLES.get(task.kind, KIND_LABELS.get(task.kind, task.kind)),
        kind=task.kind,
        status=status,
        status_label=status_label,
        run_at=_iso(task.started_at),
        task_id=task.id,
        months=months,
        out_of_sample=out_of_sample,
        metrics=response.ComboResultMetrics(**metrics),
        equity=[
            response.TimePoint(time=p["time"], value=p["value"])
            for p in _downsample(view.get("equity") or result.get("equity"))
        ],
        benchmark_equity=[
            response.TimePoint(time=p["time"], value=p["value"])
            for p in _downsample(view.get("benchmark_equity") or result.get("benchmark_equity"))
        ],
        note=" · ".join(note_bits),
    )


def _factor_rows(task: MiningTask | None) -> tuple[list[response.OverviewFactor], str | None]:
    if task is None:
        return [], None
    result = _result(task)
    ranking = result.get("ranking") if isinstance(result.get("ranking"), list) else []
    rows: list[response.OverviewFactor] = []
    seen: set[tuple[str, str]] = set()
    for item in ranking:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("factor") or "")
        if "兼容别名" in name:
            continue
        key = (str(item.get("category") or ""), name)
        if key in seen:
            continue
        ic = _f(item.get("ic_mean"))
        if ic is None:
            continue
        seen.add(key)
        rows.append(
            response.OverviewFactor(
                factor=str(item.get("factor") or ""),
                name=name,
                category=str(item.get("category") or ""),
                group=str(item.get("group") or ""),
                ic_mean=ic,
                ic_ir=_f(item.get("ic_ir"), 0.0) or 0.0,
                ic_positive_ratio=_f(item.get("ic_positive_ratio"), 0.0) or 0.0,
                recent_ic=_f(item.get("recent_ic")),
                stale=bool(item.get("stale")),
                sign_flip=bool(item.get("sign_flip")),
                recent_pass=item.get("recent_pass"),
                direction="正向" if ic >= 0 else "反向",
                strength=abs(ic),
            )
        )
    rows.sort(key=lambda row: row.strength, reverse=True)
    return rows[:12], _iso(task.started_at)


def _regime(db: Session) -> response.OverviewRegime:
    for symbol, adjust in (("H00300", "none"), ("000300", "none"), ("000300", "qfq")):
        rows = get_bars(db, symbol, limit=320, adjust=adjust)
        if len(rows) < 20:
            continue
        frame = pd.DataFrame(rows)
        close = pd.to_numeric(frame["close"], errors="coerce").dropna()
        if close.empty:
            continue
        window = min(200, len(close))
        ma = float(close.rolling(window).mean().iloc[-1])
        last = float(close.iloc[-1])
        distance = last / ma - 1 if ma else None
        if distance is None:
            label, label_cn = "unknown", "数据不足"
        elif distance > 0.02:
            label, label_cn = "bull", "牛市"
        elif distance < -0.02:
            label, label_cn = "bear", "熊市"
        else:
            label, label_cn = "chop", "震荡"
        tail = close.tail(120)
        spark = [
            response.TimePoint(time=str(frame["date"].iloc[-len(tail) + i]), value=float(v))
            for i, v in enumerate(tail.tolist())
        ]
        return response.OverviewRegime(
            label=label,
            label_cn=label_cn,
            close=last,
            ma200=ma,
            distance=_f(distance),
            as_of=str(frame["date"].iloc[-1])[:10],
            spark=spark,
        )
    return response.OverviewRegime(
        label="unknown", label_cn="暂无指数数据", spark=[]
    )


def _data(db: Session) -> response.OverviewData:
    symbols, bars, first_date, last_date = db.execute(
        select(
            func.count(func.distinct(Bar.symbol)),
            func.count(Bar.date),
            func.min(Bar.date),
            func.max(Bar.date),
        )
    ).one()
    bench_rows = db.execute(
        select(Bar.symbol, func.max(Bar.date))
        .where(Bar.symbol.in_(("H00300", "000300")))
        .group_by(Bar.symbol)
    ).all()
    benchmark = sorted(bench_rows, key=lambda row: row[1] or date.min, reverse=True)
    return response.OverviewData(
        symbols=int(symbols or 0),
        bars=int(bars or 0),
        first_date=_iso(first_date),
        last_date=_iso(last_date),
        benchmark_symbol=benchmark[0][0] if benchmark else None,
        benchmark_last_date=_iso(benchmark[0][1]) if benchmark else None,
    )


def _snapshot() -> tuple[list[response.OverviewCapacity], str | None, dict[str, Any]]:
    if not SNAPSHOT_PATH.exists():
        return [], None, {}
    try:
        data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [], None, {}
    scenarios = (
        data.get("results", {}).get("fresh64", {}).get("scenarios", {})
        if isinstance(data, dict)
        else {}
    )
    if not isinstance(scenarios, dict):
        return [], None, {}
    labels = {"0": "关闭冲击", "1000000": "100 万", "100000000": "1 亿"}
    rows: list[response.OverviewCapacity] = []
    for key in ("0", "1000000", "100000000"):
        item = scenarios.get(key)
        if not isinstance(item, dict):
            continue
        metrics = item.get("metrics") if isinstance(item.get("metrics"), dict) else {}
        account = _f(item.get("cost_model", {}).get("account_size")) if isinstance(item.get("cost_model"), dict) else None
        rows.append(
            response.OverviewCapacity(
                key=key,
                label=labels.get(key, key),
                account_size=account,
                annual_return=_f(metrics.get("annual_return")),
                excess_annual=_f(metrics.get("excess_annual")),
                excess_vs_index=_f(metrics.get("excess_vs_index")),
                max_drawdown=_f(metrics.get("max_drawdown")),
                sharpe=_f(metrics.get("sharpe")),
            )
        )
    match = re.search(r"(\d{4}-\d{2}-\d{2})", SNAPSHOT_PATH.stem)
    stamp = match.group(1) if match else datetime.fromtimestamp(
        SNAPSHOT_PATH.stat().st_mtime, tz=UTC
    ).strftime("%Y-%m-%d")
    return rows, f"固定样本复算 · {stamp}", data


def _models(db: Session, tasks: list[MiningTask]) -> list[response.OverviewModel]:
    rows: list[response.OverviewModel] = []
    deep = _latest_by_kind(tasks, "deep_factor")
    if deep is not None:
        result = _result(deep)
        rows.append(
            response.OverviewModel(
                key="deep_lstm",
                name="LSTM 深度因子",
                kind="deep",
                test_ic=_f(result.get("test_ic")),
                baseline_ic=_f(result.get("gbm_ic")),
                icir=_f(result.get("test_icir")),
                beats_baseline=bool(result.get("beats_gbm")),
                n_stocks=_i(result.get("n_stocks")),
                train_months=_i(result.get("train_months")),
                test_months=_i(result.get("test_months")),
                note="60 日量价窗口 · 与同特征 GBM 对照",
                run_at=_iso(deep.started_at),
            )
        )
    model = db.scalars(select(MlModel).order_by(MlModel.created_at.desc()).limit(1)).first()
    if model is not None:
        metrics = model.metrics if isinstance(model.metrics, dict) else {}
        rows.append(
            response.OverviewModel(
                key=f"ml_{model.id}",
                name=model.name,
                kind="ml",
                test_ic=_f(metrics.get("test_ic")),
                baseline_ic=_f(metrics.get("lasso_test_ic")),
                icir=_f(metrics.get("test_ic_ir")),
                beats_baseline=bool(metrics.get("beats_baseline")),
                note=f"{model.symbol} · 未来 {model.horizon} 日 · GBM / Lasso 对照",
                run_at=_iso(model.created_at),
            )
        )
    learned = db.scalars(
        select(LearnedFactor).order_by(LearnedFactor.created_at.desc()).limit(3)
    ).all()
    known = {row.key for row in rows}
    for factor in learned:
        metrics = factor.metrics if isinstance(factor.metrics, dict) else {}
        key = f"learned_{factor.id}"
        if key in known or factor.key in known:
            continue
        rows.append(
            response.OverviewModel(
                key=key,
                name=factor.name,
                kind=factor.kind,
                test_ic=_f(metrics.get("test_ic")),
                baseline_ic=_f(metrics.get("test_ic_vw")),
                icir=_f(metrics.get("test_icir")),
                beats_baseline=None,
                note=f"已入库学习因子 · {factor.key}",
                run_at=_iso(factor.created_at),
            )
        )
    return rows


def _logs(tasks: list[MiningTask]) -> list[response.OverviewLog]:
    rows: list[response.OverviewLog] = []
    for task in tasks[:8]:
        result = _result(task)
        summary = task.message or ""
        if not summary:
            kind = task.kind
            if kind == "cross_ic":
                summary = f"{_i(result.get('screened'), 0)} 个因子过线 · {_i(result.get('rows'), 0):,} 行面板"
            elif kind in {"timing", "regime", "combo"}:
                view = result.get("out_of_sample") or result
                metrics = view.get("metrics", {}) if isinstance(view, dict) else {}
                excess = _f(metrics.get("excess_annual"))
                summary = f"{_i(view.get('months'), 0)} 期" + (
                    f" · 超额 {excess * 100:+.1f}%/年" if excess is not None else ""
                )
            elif kind == "deep_factor":
                summary = f"测试 IC {_f(result.get('test_ic'), 0.0):.4f} · 对照 GBM {_f(result.get('gbm_ic'), 0.0):.4f}"
            elif kind == "refine":
                summary = f"噪声阈值 {result.get('calibrated_threshold', '—')} · 独立因子 {result.get('independent_count', '—')}"
            else:
                summary = KIND_LABELS.get(kind, kind)
        rows.append(
            response.OverviewLog(
                id=task.id,
                kind=task.kind,
                kind_label=KIND_LABELS.get(task.kind, task.kind),
                status=task.status,
                started_at=_iso(task.started_at),
                summary=str(summary)[:160],
            )
        )
    return rows


def _pipeline(
    factors: list[response.OverviewFactor],
    strategies: list[response.OverviewStrategy],
    capacity: list[response.OverviewCapacity],
    data: response.OverviewData,
    latest_at: str | None,
) -> list[response.OverviewPipelineStep]:
    overline = [s for s in strategies if s.out_of_sample]
    cap = next((row for row in capacity if row.key == "100000000"), None)
    conclusion_status = "warn"
    conclusion_detail = "研究态，不投入实盘"
    if cap is not None and (cap.excess_annual or 0) < 0:
        conclusion_detail = "1 亿规模对池超额转负，容量受限"
    elif cap is not None and (cap.excess_annual or 0) > 0:
        conclusion_status = "done"
        conclusion_detail = "规模曲线仍为正，但回撤未达实盘门槛"
    return [
        response.OverviewPipelineStep(
            key="data",
            label="数据对齐",
            detail=f"{data.symbols} 标的 · {data.last_date or '—'} 截止",
            status="done" if data.bars else "pending",
        ),
        response.OverviewPipelineStep(
            key="factors",
            label="因子挖掘",
            detail=f"{len(factors)} 个有效信号" if factors else "等待首次挖掘",
            status="done" if factors else "pending",
        ),
        response.OverviewPipelineStep(
            key="purge",
            label="去伪 / 去重",
            detail="假因子校准 + 相关聚类 + 风险正交",
            status="done",
        ),
        response.OverviewPipelineStep(
            key="oos",
            label="样本外",
            detail="label_end < 决策日" if overline else "尚未形成样本外读数",
            status="done" if overline else "warn",
        ),
        response.OverviewPipelineStep(
            key="cost",
            label="成本 / 容量",
            detail="印花税 + 开根号冲击 + 规模曲线",
            status="done" if capacity else "pending",
        ),
        response.OverviewPipelineStep(
            key="verdict",
            label="结论",
            detail=conclusion_detail,
            status=conclusion_status,
        ),
    ]


def _insights(
    factors: list[response.OverviewFactor],
    strategies: list[response.OverviewStrategy],
    models: list[response.OverviewModel],
    capacity: list[response.OverviewCapacity],
    regime: response.OverviewRegime,
) -> list[response.OverviewInsight]:
    rows: list[response.OverviewInsight] = []
    if factors:
        top = factors[:3]
        names = "、".join(item.name for item in top)
        rows.append(
            response.OverviewInsight(
                key="signals",
                title="信号层仍然稳定",
                body=f"{names} 位居截面 IC 前列；低流动性 / 低波动 / 短期反转方向未随窗口漂移。",
                tone="good",
            )
        )
    best = max(
        (s for s in strategies if s.metrics and s.metrics.excess_annual is not None),
        key=lambda s: s.metrics.excess_annual or -9,
        default=None,
    )
    if best is not None and best.metrics is not None:
        rows.append(
            response.OverviewInsight(
                key="strategy",
                title=f"{best.title} 是当前最强候选",
                body=f"{best.note}；最大回撤 {(best.metrics.max_drawdown or 0) * 100:.1f}%。超额来自组合层，仍不是实盘结论。",
                tone="good" if (best.metrics.excess_annual or 0) > 0.02 else "warn",
            )
        )
    cap = next((row for row in capacity if row.key == "100000000"), None)
    if cap is not None:
        rows.append(
            response.OverviewInsight(
                key="capacity",
                title="容量墙已经出现",
                body=f"1 亿规模对池超额 {(cap.excess_annual or 0) * 100:+.1f}%/年，最大回撤 {(cap.max_drawdown or 0) * 100:.1f}%。冲击成本已计入回测，容量约束（单票≤日均成交额比例）可显式启用；历史读数默认未开启。",
                tone="bad" if (cap.excess_annual or 0) < 0 else "warn",
            )
        )
    deep = next((row for row in models if row.kind == "deep"), None)
    if deep is not None and deep.test_ic is not None:
        rows.append(
            response.OverviewInsight(
                key="model",
                title="深度因子需要对照着读",
                body=f"LSTM 测试 IC {deep.test_ic:.4f}，GBM 对照 {(deep.baseline_ic or 0):.4f}；{'跑赢' if deep.beats_baseline else '未跑赢'}基准模型。单期领先不等于稳定 alpha。",
                tone="neutral",
            )
        )
    rows.append(
        response.OverviewInsight(
            key="regime",
            title=f"当前市场状态：{regime.label_cn}",
            body=(
                f"沪深300 全收益指数相对 MA200 {(regime.distance or 0) * 100:+.1f}%，"
                f"截至 {regime.as_of or '—'}。状态只决定因子集，不构成择时建议。"
            ),
            tone="neutral",
        )
    )
    return rows[:4]


def _risks(
    strategies: list[response.OverviewStrategy],
    capacity: list[response.OverviewCapacity],
    constituents: list[dict[str, Any]] | None = None,
) -> list[response.OverviewRisk]:
    cap = next((row for row in capacity if row.key == "100000000"), None)
    worst = min(
        (s.metrics.max_drawdown for s in strategies if s.metrics and s.metrics.max_drawdown is not None),
        default=None,
    )
    rows = [
        response.OverviewRisk(
            key="capacity",
            title="容量",
            detail=(
                f"1 亿规模对池超额 {(cap.excess_annual or 0) * 100:+.1f}%/年；容量约束可显式启用，历史曲线仍是下界。"
                if cap
                else "尚无规模曲线，不能把等权回测当成可容纳资金。"
            ),
            level="high" if cap and (cap.excess_annual or 0) < 0 else "medium",
        ),
        response.OverviewRisk(
            key="drawdown",
            title="回撤",
            detail=(
                f"当前最强策略最大回撤 {(worst or 0) * 100:.1f}%，高于多数实盘风控线。"
                if worst is not None
                else "缺少组合回撤读数。"
            ),
            level="high" if worst is not None and worst < -0.4 else "medium",
        ),
        response.OverviewRisk(
            key="universe",
            title="历史成分股",
            detail=(
                f"已积累 {len(constituents)} 个指数、"
                f"{sum(int(row['snapshots']) for row in constituents)} 份成分股快照"
                f"（最新 {max((row['last_as_of'] or '') for row in constituents)}）；"
                "历史回测仍用当前名单，退市与借壳会带来幸存者偏差。"
                if constituents
                else "股票池使用当前名单，不是历史成分股重建；退市与借壳会带来幸存者偏差。"
            ),
            level="medium",
        ),
        response.OverviewRisk(
            key="multiplicity",
            title="多重检验",
            detail="因子、参数与策略组合搜索量很大；已提供 PBO / Deflated Sharpe 工具，但批量试验尚未统一折算。",
            level="medium",
        ),
        response.OverviewRisk(
            key="impact",
            title="冲击反馈",
            detail="冲击成本已计入回测；容量约束（单票目标≤日均成交额比例）可显式启用，但默认关闭，高换手策略容量仍会偏低。",
            level="medium",
        ),
    ]
    return rows


def build_overview(db: Session) -> response.ResearchOverview:
    tasks = list(
        db.scalars(select(MiningTask).order_by(MiningTask.id.desc()).limit(120)).all()
    )
    factor_task = next(
        (
            task
            for task in tasks
            if task.kind == "cross_ic"
            and task.status == "done"
            and isinstance(_result(task).get("ranking"), list)
            and _result(task).get("ranking")
        ),
        None,
    )
    factors, factor_at = _factor_rows(factor_task)
    strategies = [
        strategy
        for kind in ("regime", "timing", "combo")
        if (strategy := _strategy(_latest_by_kind(tasks, kind, strategy=True))) is not None
    ]
    strategies.sort(
        key=lambda row: (
            row.metrics.excess_annual if row.metrics and row.metrics.excess_annual is not None else -9
        ),
        reverse=True,
    )
    models = _models(db, tasks)
    capacity, snapshot_label, snapshot_data = _snapshot()
    if snapshot_label and capacity:
        scenario = next((row for row in capacity if row.key == "1000000"), None)
        window = (
            snapshot_data.get("results", {})
            .get("fresh64", {})
            .get("scenarios", {})
            .get("1000000", {})
            .get("window")
        )
        period = f" · {window[0]} → {window[1]}" if isinstance(window, list) and len(window) == 2 else ""
        strategies.insert(
            0,
            response.OverviewStrategy(
                key="snapshot_v7",
                title="v7 固定样本复算",
                kind="snapshot",
                status="validated",
                status_label="可复现",
                run_at=snapshot_label,
                task_id=None,
                months=72,
                out_of_sample=True,
                metrics=response.ComboResultMetrics(
                    annual_return=scenario.annual_return if scenario else None,
                    benchmark_annual=0.1564,
                    excess_annual=scenario.excess_annual if scenario else None,
                    max_drawdown=scenario.max_drawdown if scenario else None,
                    sharpe=scenario.sharpe if scenario else None,
                    index_annual=0.026,
                    excess_vs_index=scenario.excess_vs_index if scenario else None,
                    index_coverage=1.0,
                    avg_turnover=0.9769,
                ),
                equity=[],
                benchmark_equity=[],
                note=f"固定 5000 只 · 100 万规模{period}",
            ),
        )

    data = _data(db)
    regime = _regime(db)

    best = strategies[0] if strategies else None
    cap = next((row for row in capacity if row.key == "100000000"), None)
    cap_negative = cap is not None and (cap.excess_annual or 0) < 0
    if cap_negative:
        verdict = response.OverviewVerdict(
            label="研究态 · 暂不具备实盘条件",
            tone="warn",
            headline="信号有效，但容量与回撤不允许实盘",
            subline="因子层保持稳定；组合层在 1 亿规模出现负超额，且回撤超过 40%。继续研究，不投入真实资金。",
            score=58,
        )
    elif best is not None and (best.metrics.excess_annual or 0) > 0:
        verdict = response.OverviewVerdict(
            label="观察态 · 小规模验证",
            tone="warn",
            headline="先看样本外，再谈实盘",
            subline="组合层有正超额读数，但容量、回撤与多重检验仍未过关。只能作为小规模前向验证。",
            score=68,
        )
    else:
        verdict = response.OverviewVerdict(
            label="研究态 · 无稳定超额",
            tone="bad",
            headline="当前没有可实盘的组合",
            subline="信号层有信息，但组合层未把信息转化为稳定超额。保持研究态。",
            score=42,
        )

    headline_metrics = {
        "annual_return": best.metrics.annual_return if best and best.metrics else None,
        "excess_annual": best.metrics.excess_annual if best and best.metrics else None,
        "max_drawdown": best.metrics.max_drawdown if best and best.metrics else None,
        "excess_vs_index": best.metrics.excess_vs_index if best and best.metrics else None,
        "capacity_excess": cap.excess_annual if cap else None,
        "months": float(best.months) if best and best.months else None,
    }

    from mqt.data.constituents import constituent_status

    return response.ResearchOverview(
        generated_at=datetime.now(UTC).isoformat(timespec="seconds"),
        snapshot_label=snapshot_label,
        latest_factor_task_at=factor_at,
        data=data,
        regime=regime,
        verdict=verdict,
        headline_metrics=headline_metrics,
        factors=factors,
        strategies=strategies,
        models=models,
        capacity=capacity,
        insights=_insights(factors, strategies, models, capacity, regime),
        pipeline=_pipeline(factors, strategies, capacity, data, factor_at),
        logs=_logs(tasks),
        risks=_risks(strategies, capacity, constituent_status(db)),
    )
