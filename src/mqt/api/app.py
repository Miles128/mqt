"""QuantTrade API — 独立 FastAPI 应用，端口 8001。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from mqt.api.routes import (
    backtests,
    bars,
    factors,
    fundamentals,
    market,
    mining,
    research,
    strategies,
    trading,
)
from mqt.db.session import init_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-5s %(name)s | %(message)s")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    from mqt.data.auto_sync import start_auto_sync_loop

    start_auto_sync_loop()
    logger.info("QuantTrade API ready (SQLite warehouse initialized)")
    yield


app = FastAPI(title="QuantTrade API", version="0.1.0", lifespan=lifespan)

def _cors_origins() -> list[str]:
    """允许的前端来源：MQT_CORS_ORIGINS 逗号分隔覆盖（默认 Vite 5175）。"""
    import os

    raw = os.environ.get("MQT_CORS_ORIGINS", "").strip()
    if raw:
        return [o.strip() for o in raw.split(",") if o.strip()]
    return ["http://localhost:5175", "http://127.0.0.1:5175"]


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
app.include_router(trading.router, prefix="/api/v1")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "mqt"}
