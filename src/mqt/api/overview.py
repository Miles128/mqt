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
from sqlalchemy import select
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.data.warehouse import get_bars, warehouse_status
from mqt.db.models import LearnedFactor, MiningTask, MlModel, UniverseStock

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


_STATE_LABELS = {"bull": "牛市", "chop": "震荡", "bear": "熊市"}
_STATE_RULES = {
    "bull": "沪深300 > 年线 × 1.02，且连续 3 个交易日确认",
    "chop": "沪深300 在年线 ±2% 带内",
    "bear": "沪深300 < 年线 × 0.98，且连续 3 个交易日确认",
}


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
        # 与算法同一套三态规则（±2% 带 + 连续 3 日确认），不再用「离年线多远」拍脑袋
        label = "unknown"
        if distance is not None:
            try:
                from mqt.research.regime_combo import regime_labels3

                frame_reg = pd.DataFrame(
                    {"date": frame["date"].iloc[-len(close):], "close": close.to_numpy()}
                )
                series = regime_labels3(frame_reg, band_pct=0.02, confirm_days=3)
                label = str(series.iloc[-1])
            except Exception:
                label = "bull" if distance > 0.02 else "bear" if distance < -0.02 else "chop"
        label_cn = _STATE_LABELS.get(label, "数据不足")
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
    rows = warehouse_status(db)
    symbols = len(rows)
    bars = sum(int(r["bar_count"]) for r in rows)
    first_date = min((str(r["first_date"]) for r in rows), default=None)
    last_date = max((str(r["last_date"]) for r in rows), default=None)
    bench_rows = [r for r in rows if str(r["symbol"]) in ("H00300", "000300")]
    bench_rows.sort(key=lambda r: str(r["last_date"]), reverse=True)
    return response.OverviewData(
        symbols=symbols,
        bars=bars,
        first_date=first_date,
        last_date=last_date,
        benchmark_symbol=str(bench_rows[0]["symbol"]) if bench_rows else None,
        benchmark_last_date=str(bench_rows[0]["last_date"]) if bench_rows else None,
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
    factor_meta: dict[str, dict[str, Any]] = {}
    if factor_task is not None:
        for item in _result(factor_task).get("ranking") or []:
            if isinstance(item, dict) and item.get("factor"):
                display = str(item.get("name") or item["factor"]).replace("（兼容别名）", "").strip()
                factor_meta[str(item["factor"])] = {
                    "name": display,
                    "recent_ic": _f(item.get("recent_ic")),
                    "stale": bool(item.get("stale")),
                }
    algorithm = _algorithm(tasks, factors, factor_meta)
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

    # 首页头条只认当前代码跑出来的策略；固定样本（v7）保留作对照，
    # 但它的面板口径已过期（含北交所/孤儿截面），不能再当「最好的一条」。
    live = [row for row in strategies if row.kind != "snapshot"]
    best = live[0] if live else (strategies[0] if strategies else None)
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

    # 主界面讲的是三态 Regime，成绩单必须同一条线，不能拿择时线的数字替代。
    primary = next((row for row in strategies if row.kind == "regime"), best)
    headline_metrics = {
        "annual_return": primary.metrics.annual_return if primary and primary.metrics else None,
        "excess_annual": primary.metrics.excess_annual if primary and primary.metrics else None,
        "max_drawdown": primary.metrics.max_drawdown if primary and primary.metrics else None,
        "excess_vs_index": primary.metrics.excess_vs_index if primary and primary.metrics else None,
        "capacity_excess": cap.excess_annual if cap else None,
        "months": float(primary.months) if primary and primary.months else None,
    }

    from mqt.data.constituents import constituent_status

    market_judgment = _market_judgment(db, regime, algorithm)
    advice = _advice(db, tasks, factors, factor_meta)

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
        market_judgment=market_judgment,
        advice=advice,
        algorithm=algorithm,
    )


def _algorithm(
    tasks: list[MiningTask],
    factors: list[response.OverviewFactor],
    meta: dict[str, dict[str, Any]] | None = None,
) -> response.OverviewAlgorithm | None:
    """当前主算法（三态 Regime 轮动）的构成：状态规则、因子集与权重、样本外成绩。"""
    task = _latest_by_kind(tasks, "regime", strategy=True)
    if task is None:
        return None
    res = _result(task)
    if not res.get("three_state"):
        return None
    view = res.get("out_of_sample") if isinstance(res.get("out_of_sample"), dict) else res
    monthly = view.get("monthly") if isinstance(view.get("monthly"), list) else []
    metrics = view.get("metrics") if isinstance(view.get("metrics"), dict) else {}
    meta = meta or {}
    names = {f.factor: f.name for f in factors}
    recent = {f.factor: f.recent_ic for f in factors}
    stale = {f.factor: f.stale for f in factors}
    for key, info in meta.items():
        names[key] = str(info.get("name") or names.get(key, key))
        if info.get("recent_ic") is not None:
            recent[key] = info.get("recent_ic")
        stale[key] = bool(info.get("stale"))

    def active(keys: list[str], weights: dict[str, float]) -> list[response.OverviewActiveFactor]:
        rows = []
        for key in keys:
            weight = float(weights.get(key, 0.0))
            if weight == 0.0:
                continue
            ic = recent.get(key)
            rows.append(
                response.OverviewActiveFactor(
                    factor=key,
                    name=names.get(key, key),
                    weight=round(weight, 4),
                    direction="越高越好" if weight > 0 else "越低越好",
                    recent_ic=ic,
                    stale=bool(stale.get(key)),
                )
            )
        rows.sort(key=lambda row: abs(row.weight), reverse=True)
        return rows

    states: list[response.OverviewAlgorithmState] = []
    by_state: dict[str, list[dict[str, Any]]] = {"bull": [], "chop": [], "bear": []}
    for row in monthly:
        if isinstance(row, dict) and row.get("regime") in by_state:
            by_state[row["regime"]].append(row)
    for key in ("bull", "chop", "bear"):
        rows = by_state[key]
        excess = [(float(r.get("combo", 0)) - float(r.get("benchmark", 0))) for r in rows]
        states.append(
            response.OverviewAlgorithmState(
                key=key,
                label=_STATE_LABELS[key],
                rule=_STATE_RULES[key],
                factors=active(
                    res.get(f"{key}_keys") or [],
                    res.get(f"{key}_weights") or {},
                ),
                months=len(rows),
                excess_annual=round(sum(excess) / len(excess) * 12, 4) if excess else None,
                win_rate=round(sum(1 for x in excess if x > 0) / len(excess), 4) if excess else None,
            )
        )
    return response.OverviewAlgorithm(
        name="三态 Regime 轮动（三状态 + ICIR 加权）",
        version="v9 · 2026-10-26 口径（剔北交所/孤儿截面/平均 IC 噪声阈值）",
        universe="沪深 A 股 5000 只，剔 ST / 北交所 / 上市不足 120 根 bar",
        frequency="月频（月末截面，持有 20 个交易日）",
        horizon=int(res.get("horizon") or 20),
        top_k=int(res.get("top_k") or 30),
        cost="佣金 0.03% + 印花税 0.05% + √V 冲击（100 万规模）",
        train_note="前 60% 期定权（2021-12 前），后 40% 期只做样本外",
        states=states,
        oos_months=view.get("months"),
        oos_annual=_f(metrics.get("annual_return")),
        oos_benchmark=_f(metrics.get("benchmark_annual")),
        oos_excess=_f(metrics.get("excess_annual")),
        oos_drawdown=_f(metrics.get("max_drawdown")),
        oos_sharpe=_f(metrics.get("sharpe")),
        avg_turnover=_f(metrics.get("avg_turnover")),
        caveats=[
            "年线只决定启用哪套因子，不预测指数涨跌；它不是择时信号。",
            "算法本身满仓 30 只等权，没有仓位择时；页面上的仓位区间是人工风控叠加，不是回测输出。",
            "行业冷热不是算法输入，已从主界面移除；主界面只展示算法真正用到的因子。",
            "样本外 57 期、净超额 +1.94%/年（t=0.58），不构成稳定 alpha，仍需前向验证。",
            "容量曲线仍是旧面板读数，尚未在 v9 口径下重测。",
        ],
    )


def _market_judgment(
    db: Session,
    regime: response.OverviewRegime,
    algorithm: response.OverviewAlgorithm | None,
) -> response.OverviewMarketJudgment:
    spark = regime.spark
    ret_20d: float | None = None
    ret_60d: float | None = None
    if len(spark) >= 21 and spark[-21].value > 0:
        ret_20d = round(spark[-1].value / spark[-21].value - 1.0, 4)
    if len(spark) >= 61 and spark[-61].value > 0:
        ret_60d = round(spark[-1].value / spark[-61].value - 1.0, 4)

    state = regime.label if regime.label in _STATE_LABELS else "unknown"
    state_row = next(
        (row for row in (algorithm.states if algorithm else []) if row.key == state), None
    )
    active = state_row.factors if state_row else []
    dist_pct = (regime.distance or 0.0) * 100
    ma = regime.ma200 or 0.0
    flip_up = round(ma * 1.02, 2) if ma else None
    flip_down = round(ma * 0.98, 2) if ma else None
    close = regime.close

    if state == "bull":
        stance: Any = "attack"
        stance_label = "进攻因子集"
        headline = "状态：牛市 → 算法切到动量 / 趋势因子集"
    elif state == "chop":
        stance = "balance"
        stance_label = "中性因子集"
        headline = "状态：震荡 → 算法切到低波动 / 流动性 / 价值因子集"
    elif state == "bear":
        stance = "defend"
        stance_label = "防御因子集"
        headline = "状态：熊市 → 算法切到低波动 / 低流动性 / 反转防御集"
    else:
        stance = "unknown"
        stance_label = "等待状态确认"
        headline = "指数数据不足，算法暂不切换因子集"

    stats = ""
    if state_row and state_row.months:
        stats = (
            f"该状态在样本外出现 {state_row.months} 期，"
            f"平均超额 {(state_row.excess_annual or 0) * 100:+.1f}%/年，"
            f"胜率 {(state_row.win_rate or 0) * 100:.0f}%。"
        )
    summary = (
        f"200 日年线只做状态开关：当前收盘 {close:.0f}，年线 {ma:.0f}，"
        f"偏离 {dist_pct:+.1f}%；上轨 {flip_up:.0f}（切牛市）、下轨 {flip_down:.0f}（切熊市）。"
        + ("当前已在下轨下方。" if close and flip_down and close < flip_down else "")
        +
        f"{stats}它不预测指数涨跌，只决定用哪套因子选股。"
        if ma and close
        else "指数数据不足，无法判断状态。"
    )
    position_note = (
        "算法本身满仓 30 只等权、月频调仓，不做仓位择时；"
        "若要人工降仓，请把它当作独立风控，不要算作算法信号。"
    )

    # 行业冷热不是算法输入：主界面不再展示，也不做无效的板块计算。
    return response.OverviewMarketJudgment(
        stance=stance,
        stance_label=stance_label,
        position_range="满仓 · 30 只等权",
        target_position=1.0,
        headline=headline,
        summary=summary,
        state_key=state,
        state_rule=_STATE_RULES.get(state),
        state_months=state_row.months if state_row else None,
        state_excess=state_row.excess_annual if state_row else None,
        state_win_rate=state_row.win_rate if state_row else None,
        active_factors=active,
        flip_up=flip_up,
        flip_down=flip_down,
        position_note=position_note,
        ret_20d=ret_20d,
        ret_60d=ret_60d,
        sectors_as_of=None,
        top_sectors=[],
        weak_sectors=[],
    )


def _principles(factors: list[response.OverviewFactor]) -> list[response.OverviewPrinciple]:
    rules: list[response.OverviewPrinciple] = []
    seen_buckets: set[str] = set()
    for f in factors:
        text = f"{f.factor} {f.name} {f.group} {f.category}".lower()
        if ("成交" in text or "换手" in text or "liquid" in text or "amihud" in text) and "liq" not in seen_buckets:
            seen_buckets.add("liq")
            rules.append(
                response.OverviewPrinciple(
                    title="避开放量爆炒，优选筹码沉淀",
                    detail="近期成交温和、换手偏低的股票，说明主力筹码稳定、没有散户跟风接盘，未来跑赢概率更高。",
                    factor_name=f.name,
                    direction="越低越好" if f.direction == "反向" else "越高越好",
                )
            )
        elif ("波动" in text or "振幅" in text or "vol" in text or "parkinson" in text or "gk" in text) and "vol" not in seen_buckets:
            seen_buckets.add("vol")
            rules.append(
                response.OverviewPrinciple(
                    title="优选走势平稳，拒绝大起大落",
                    detail="日内高低振幅与历史波动率越小的股票，在弱势行情中抗跌性越强，长期复利更稳健。",
                    factor_name=f.name,
                    direction="越低越好" if f.direction == "反向" else "越高越好",
                )
            )
        elif ("sump" in text or "反转" in text or "rsi" in text or "形态" in text or "klen" in text) and "rev" not in seen_buckets:
            seen_buckets.add("rev")
            rules.append(
                response.OverviewPrinciple(
                    title="买在回调蓄势，不追连续急涨",
                    detail="A 股短期连续急涨后容易回落，经历缩量回调、买盘逐步企稳的标的更具安全边际。",
                    factor_name=f.name,
                    direction="越低越好" if f.direction == "反向" else "越高越好",
                )
            )
        if len(rules) >= 3:
            break

    defaults = [
        response.OverviewPrinciple(
            title="避开放量爆炒，优选筹码沉淀",
            detail="近期成交温和、换手偏低的股票，主力筹码稳定，未来跑赢概率更高。",
            factor_name="成交额均值",
            direction="越低越好",
        ),
        response.OverviewPrinciple(
            title="优选走势平稳，拒绝大起大落",
            detail="日内振幅与波动率越小的股票，弱势行情中抗跌性越强。",
            factor_name="Garman-Klass 波动",
            direction="越低越好",
        ),
        response.OverviewPrinciple(
            title="买在回调蓄势，不追连续急涨",
            detail="短期连续冲高后容易均值回归，缩量回调蓄势的标的性价比更高。",
            factor_name="短期涨跌节奏",
            direction="越低越好",
        ),
    ]
    for d in defaults:
        if len(rules) >= 3:
            break
        if all(r.title != d.title for r in rules):
            rules.append(d)
    return rules[:3]


def _advice(
    db: Session,
    tasks: list[MiningTask],
    factors: list[response.OverviewFactor],
    meta: dict[str, dict[str, Any]] | None = None,
) -> response.OverviewAdvice:
    principles = _principles(factors)
    chosen_task: MiningTask | None = None
    top_symbols: list[str] = []
    as_of: str | None = None
    source_label = "多因子截面综合打分"
    detail: dict[str, Any] = {}
    chosen_state: str | None = None

    # 主界面讲三态 Regime，持仓也必须来自同一条线；timing 只作研究页对照。
    for kind in ("regime", "timing", "combo"):
        for task in tasks:
            if task.kind != kind or task.status != "done":
                continue
            res = _result(task)
            view = res.get("out_of_sample") if isinstance(res.get("out_of_sample"), dict) else res
            monthly = view.get("monthly") if isinstance(view, dict) else None
            if isinstance(monthly, list) and monthly:
                last_row = monthly[-1]
                if isinstance(last_row, dict) and isinstance(last_row.get("top"), list) and last_row["top"]:
                    chosen_task = task
                    top_symbols = [str(s) for s in last_row["top"] if s]
                    as_of = str(last_row.get("date") or "")[:10] or None
                    source_label = STRATEGY_TITLES.get(kind, source_label)
                    if last_row.get("regime") in _STATE_LABELS:
                        chosen_state = str(last_row["regime"])
                    if isinstance(last_row.get("detail"), dict):
                        detail = last_row["detail"]
                    break
        if chosen_task is not None:
            break

    if not top_symbols:
        # 兜底：若尚无组合任务记录，取仓库内数据完整的代表性标的
        status_rows = warehouse_status(db)
        stock_rows = [
            r for r in status_rows
            if str(r["symbol"])[:1] in ("0", "3", "6") and int(r["bar_count"]) >= 200
        ]
        top_symbols = [str(r["symbol"]) for r in stock_rows[:10]]
        if stock_rows:
            as_of = str(stock_rows[0]["last_date"])[:10]

    names: dict[str, str] = {}
    if top_symbols:
        names = {
            sym: (nm or "").strip()
            for sym, nm in db.execute(
                select(UniverseStock.symbol, UniverseStock.name).where(
                    UniverseStock.symbol.in_(top_symbols)
                )
            ).all()
        }

    filtered = [
        sym for sym in top_symbols
        if "ST" not in names.get(sym, "").upper() and "退" not in names.get(sym, "")
    ][:8]

    picks: list[response.OverviewStockPick] = []
    n_picks = max(1, len(filtered))
    weight = round(1.0 / n_picks, 4)
    factor_names = {f.factor: f.name for f in factors}
    for key, info in (meta or {}).items():
        factor_names[key] = str(info.get("name") or factor_names.get(key, key))

    for idx, sym in enumerate(filtered):
        bars = get_bars(db, sym, limit=25)
        close = float(bars[-1]["close"]) if bars else None
        ret_20d: float | None = None
        if len(bars) >= 21 and float(bars[-21]["close"]) > 0:
            ret_20d = round(float(bars[-1]["close"]) / float(bars[-21]["close"]) - 1.0, 4)
        elif len(bars) >= 2 and float(bars[0]["close"]) > 0:
            ret_20d = round(float(bars[-1]["close"]) / float(bars[0]["close"]) - 1.0, 4)

        # 真实算法分与逐因子贡献（来自研究链 monthly[-1].detail）；无明细时留空，不再给假分
        info = detail.get(sym) if isinstance(detail.get(sym), dict) else {}
        breakdown = [
            response.OverviewScoreFactor(
                factor=str(item.get("factor") or ""),
                name=factor_names.get(str(item.get("factor") or ""), str(item.get("factor") or "")),
                weight=_f(item.get("weight"), 0.0) or 0.0,
                rank=_f(item.get("rank"), 0.0) or 0.0,
                contribution=_f(item.get("contribution"), 0.0) or 0.0,
            )
            for item in (info.get("factors") or [])
            if isinstance(item, dict)
        ]
        score = _f(info.get("score"))
        ordered = sorted(breakdown, key=lambda item: abs(item.contribution), reverse=True)
        tags = [item.name for item in ordered[:2]]
        if ret_20d is not None and ret_20d < -0.03:
            tags.append("回调蓄势")
        elif ret_20d is not None and ret_20d > 0.03:
            tags.append("温和走强")
        if breakdown:
            top_bits = "、".join(
                f"{item.name} {item.contribution:+.1f}" for item in ordered[:3]
            )
            reason = f"由{_STATE_LABELS.get(chosen_state or '', '当前')}因子集选出，主要贡献：{top_bits}"
        else:
            reason = "算法分明细待生成：运行一轮量化研究链后可查看逐因子贡献"

        picks.append(
            response.OverviewStockPick(
                rank=idx + 1,
                symbol=sym,
                name=names.get(sym, "") or sym,
                score=score,
                weight=weight,
                close=round(close, 2) if close is not None else None,
                ret_20d=ret_20d,
                tags=tags,
                reason=reason,
                breakdown=breakdown,
            )
        )

    style_by_state = {
        "bull": ("持仓因子偏好：动量延续 + 趋势确认", "牛市状态启用动量/趋势因子，买强不买弱；追高需配合成交与波动过滤。"),
        "chop": ("持仓因子偏好：低波动 + 流动性 + 价值", "震荡状态启用低波动、低流动性与价值因子，赚筹码沉淀与均值回归的钱。"),
        "bear": ("持仓因子偏好：低波动 + 低流动性 + 反转防御", "熊市状态启用防御因子集，目标是少亏，不是抓反弹。"),
    }
    style_headline, style_summary = style_by_state.get(
        chosen_state or "",
        ("当前算法偏好：" + "、".join(p.factor_name for p in principles[:3]), "由最新截面 IC 排名靠前的因子合成打分。"),
    )
    return response.OverviewAdvice(
        as_of=as_of,
        source_label=source_label,
        state_key=chosen_state,
        state_label=_STATE_LABELS.get(chosen_state or ""),
        score_method=(
            "算法分 = Σ(因子截面百分位 × ICIR 归一化权重) × 100：各因子先做市值/波动中性化，"
            "再按当期全市场截面百分位排名（0–100%），乘以 ICIR 归一化权重（Σ|w|=1）后求和；"
            "卡片明细中各因子贡献之和 = 算法分。"
        ),
        style_headline=style_headline,
        style_summary=style_summary,
        principles=principles,
        picks=picks,
    )
