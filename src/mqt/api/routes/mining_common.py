"""挖掘端点共享：基本面列校验/因子拆分、任务脚手架、任务查询。"""



from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from mqt.api import responses as response
from mqt.db.models import MiningTask
from mqt.db.session import get_request_session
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



def _spawn_task(db: Session, kind: str, runner) -> int:
    """研究任务：生命周期委托 mqt.tasks.run_async（统一实现，含回收/终态/异常）。"""
    from mqt.db.session import SessionLocal
    from mqt.tasks import MiningTaskStore, run_async

    return run_async(
        MiningTaskStore(initial_message="面板计算中…"),
        kind=kind,
        total=1,
        body=lambda session, _report: response.TASK_RESULTS[kind].model_validate(
            runner(session)
        ).model_dump(mode="json", by_alias=True, exclude_unset=True),
        db_factory=SessionLocal,
    )


@router.get("/research/task/{task_id}", response_model=response.MiningTaskInfo, response_model_exclude_unset=True)
def mining_task(task_id: int, db: Session = Depends(get_request_session)) -> dict[str, object]:
    task = db.get(MiningTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"任务 {task_id} 不存在")
    return task.to_dict()


@router.post("/research/task/{task_id}/cancel", response_model=response.TaskCancelResponse)
def cancel_mining_task(task_id: int, db: Session = Depends(get_request_session)) -> dict[str, object]:
    """取消任务：排队中立即移除；运行中在下一个检查点退出。"""
    from mqt.tasks import cancel_task

    task = db.get(MiningTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"任务 {task_id} 不存在")
    if task.status in ("done", "failed", "cancelled"):
        return {"task_id": task_id, "status": task.status, "message": task.message}
    if not cancel_task(task_id):
        raise HTTPException(status_code=409, detail="任务不在本进程运行，无法取消")
    db.expire_all()
    row = db.get(MiningTask, task_id)
    return {
        "task_id": task_id,
        "status": row.status if row else "cancelled",
        "message": row.message if row else "",
    }


def _load_mining_task(task_id: int) -> dict[str, object] | None:
    from mqt.db.session import SessionLocal

    with SessionLocal() as session:
        task = session.get(MiningTask, task_id)
        return task.to_dict() if task is not None else None


@router.get("/research/task/{task_id}/events", include_in_schema=False)
def mining_task_events(task_id: int):
    """任务进度 SSE（事件名 task，data 为 MiningTaskInfo JSON）。"""
    if _load_mining_task(task_id) is None:
        raise HTTPException(status_code=404, detail=f"任务 {task_id} 不存在")
    from mqt.api.sse import task_event_stream

    return task_event_stream(lambda: _load_mining_task(task_id))
