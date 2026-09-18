"""挖掘端点共享：基本面列校验/因子拆分、任务脚手架、任务查询。"""



from __future__ import annotations

import logging
import threading

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import update
from sqlalchemy.orm import Session

from mqt.db.models import MiningTask
from mqt.db.session import get_session
from mqt.research.learned_factors import upsert_learned_factor

logger = logging.getLogger(__name__)


router = APIRouter()

def _validate_fundamental_cols(cols: list[str]) -> tuple[str, ...]:
    from mqt.data.fundamental import FINANCIAL_COLUMNS, VALUATION_COLUMNS

    allowed = set(VALUATION_COLUMNS) | set(FINANCIAL_COLUMNS)
    unknown = [c for c in cols if c not in allowed]
    if unknown:
        raise ValueError(f"未知基本面列: {unknown}（可用: {sorted(allowed)}）")
    return tuple(cols)


_FUND_EXTERNAL_NAMES = frozenset({"hs300_ret"})


def _expr_references(expr: str) -> set[str]:
    """表达式引用的名字（AST，不含函数名）。"""
    import ast as ast_mod

    try:
        tree = ast_mod.parse(expr, mode="eval")
    except SyntaxError:
        return set()
    names = {node.id for node in ast_mod.walk(tree) if isinstance(node, ast_mod.Name)}
    calls = {
        node.func.id
        for node in ast_mod.walk(tree)
        if isinstance(node, ast_mod.Call) and isinstance(node.func, ast_mod.Name)
    }
    return names - calls


def _save_learned(
    db: Session,
    *,
    key: str,
    name: str,
    kind: str,
    features: list[str],
    hyperparams: dict[str, object],
    metrics: dict[str, object],
    model: object,
    scores: list[dict[str, object]],
    weights_format: str | None = None,
):
    from mqt.expressions.engine import FACTOR_NAME_RE
    from mqt.expressions.registry import all_factor_defs

    if not FACTOR_NAME_RE.match(key):
        raise ValueError("因子名须为字母/下划线开头，仅含字母数字下划线")
    expr_keys = {f.key for f in all_factor_defs(db)}
    if key in expr_keys:
        raise ValueError(f"key 与表达式因子冲突: {key}")
    return upsert_learned_factor(
        db,
        key=key,
        name=name,
        kind=kind,
        features=features,
        hyperparams=hyperparams,
        metrics=metrics,
        model=model,
        scores=scores,
        weights_format=weights_format,
    )


def _split_fundamental_factors(
    factors, fundamental_cols: tuple[str, ...]
) -> tuple[list, list[str]]:
    """面板无基本面列时排除依赖基本面列（含间接依赖）的因子，避免恒 None 死因子。

    迭代到不动点：A 依赖 B、B 依赖 pe_ttm → A 也排除。
    """
    from mqt.data.fundamental import FINANCIAL_COLUMNS, VALUATION_COLUMNS

    if fundamental_cols:
        return list(factors), []
    fund_names = set(VALUATION_COLUMNS) | set(FINANCIAL_COLUMNS) | _FUND_EXTERNAL_NAMES
    excluded: set[str] = set()
    while True:
        changed = False
        for f in factors:
            if f.key in excluded:
                continue
            refs = _expr_references(f.render())
            if refs & (fund_names | excluded):
                excluded.add(f.key)
                changed = True
        if not changed:
            break
    kept = [f for f in factors if f.key not in excluded]
    return kept, sorted(excluded)



def _reap_stale_tasks(db: Session) -> None:
    """回收进程中断残留任务：仅回收超时（>30 分钟）非终态任务。

    不能回收全部 pending/running——并行提交的新任务会被误杀。
    """
    from datetime import UTC, datetime, timedelta

    cutoff = datetime.now(UTC) - timedelta(minutes=30)
    db.execute(
        update(MiningTask)
        .where(
            MiningTask.status.in_(["pending", "running"]),
            MiningTask.started_at < cutoff,
        )
        .values(status="failed", message="任务超时或进程中断，已回收")
    )
    db.commit()


def _spawn_task(db: Session, kind: str, runner) -> int:
    _reap_stale_tasks(db)
    task = MiningTask(kind=kind, status="pending")
    db.add(task)
    db.commit()
    db.refresh(task)
    task_id = task.id

    def _run() -> None:
        from datetime import UTC, datetime

        from mqt.db.session import SessionLocal

        session = SessionLocal()
        try:
            row = session.get(MiningTask, task_id)
            row.status = "running"
            row.message = "面板计算中…"
            session.commit()
            result = runner(session)
            row = session.get(MiningTask, task_id)
            row.status = "done"
            row.result = result
            row.message = ""
            row.finished_at = datetime.now(UTC)
            session.commit()
        except Exception as exc:  # noqa: BLE001
            logger.exception("挖掘任务 %s 失败", task_id)
            session.rollback()
            row = session.get(MiningTask, task_id)
            if row:
                row.status = "failed"
                row.message = str(exc)[:400]
                row.finished_at = datetime.now(UTC)
                session.commit()
        finally:
            session.close()

    threading.Thread(target=_run, daemon=True).start()
    return task_id


@router.get("/research/task/{task_id}")
def mining_task(task_id: int, db: Session = Depends(get_session)) -> dict[str, object]:
    task = db.get(MiningTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"任务 {task_id} 不存在")
    return task.to_dict()
