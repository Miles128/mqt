"""QuantTrade API — 独立 FastAPI 应用，端口 8001。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from mqt.api.logging import RequestContextMiddleware, install
from mqt.api.routes import (
    backtests,
    bars,
    factors,
    fundamentals,
    market,
    metron,
    mining,
    research,
    strategies,
    system,
    trading,
)
from mqt.db.session import init_db
from mqt.errors import DomainError

install(logging.INFO)  # 统一日志格式：含 [req=] [sid=] 归因
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    from mqt.db.session import SessionLocal
    from mqt.tasks import recover_stale_tasks

    recovered = recover_stale_tasks(SessionLocal)
    if recovered:
        logger.info("启动任务回收: %s", recovered)
    from mqt.data.auto_sync import start_auto_sync_loop

    start_auto_sync_loop()
    logger.info("QuantTrade API ready (SQLite warehouse initialized)")
    yield
    from mqt.tasks import shutdown_tasks

    shutdown_tasks()


class HealthOut(BaseModel):
    status: str
    service: str


app = FastAPI(title="QuantTrade API", version="0.1.0", lifespan=lifespan)


@app.exception_handler(DomainError)
async def _domain_error_handler(_request, exc: DomainError):
    """领域异常 → 统一 JSON {detail}，状态由异常类决定（400/404/409/502）。"""
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})


@app.exception_handler(ValueError)
async def _value_error_handler(_request, exc: ValueError):
    """未包装的 ValueError（研究/数据层大量使用）统一按 400 返回。"""
    return JSONResponse(status_code=400, content={"detail": str(exc)})

def _cors_origins() -> list[str]:
    """允许的前端来源（配置见 mqt.config.cors_origins）。"""
    from mqt.config import cors_origins

    return cors_origins()


app.add_middleware(RequestContextMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(bars.router, prefix="/api/v1")
app.include_router(strategies.router, prefix="/api/v1")
app.include_router(backtests.router, prefix="/api/v1")
app.include_router(factors.router, prefix="/api/v1")
app.include_router(research.router, prefix="/api/v1")
app.include_router(fundamentals.router, prefix="/api/v1")
app.include_router(market.router, prefix="/api/v1")
app.include_router(mining.router, prefix="/api/v1")
app.include_router(metron.router, prefix="/api/v1")
app.include_router(system.router, prefix="/api/v1")
app.include_router(trading.router, prefix="/api/v1")


@app.get("/health", response_model=HealthOut)
def health() -> dict[str, str]:
    return {"status": "ok", "service": "mqt"}
