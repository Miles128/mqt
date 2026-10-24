"""Server-Sent Events：任务进度推送（替代前端固定间隔轮询）。"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

from anyio import CapacityLimiter, to_thread
from fastapi.responses import StreamingResponse

logger = logging.getLogger(__name__)

_TERMINAL = frozenset({"done", "failed", "cancelled"})

# 进度读取是短 DB 查询；给 SSE 单独限流，避免大量长连接耗尽默认线程池。
_LOAD_LIMITER = CapacityLimiter(4)


def task_event_stream(
    loader: Callable[[], dict[str, Any] | None],
    *,
    interval: float = 1.0,
) -> StreamingResponse:
    """每秒读一次任务行；内容变化才推送，终态后关闭连接。

    loader 必须自己开/关 Session（在 worker 线程执行，不能用请求作用域的 Session）。
    """

    async def events():
        last: str | None = None
        ticks = 0
        while True:
            payload = await to_thread.run_sync(loader, limiter=_LOAD_LIMITER)
            if payload is None:
                data = json.dumps({"detail": "任务不存在"}, ensure_ascii=False)
                yield f"event: error\ndata: {data}\n\n"
                return
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            if body != last:
                last = body
                yield f"event: task\ndata: {body}\n\n"
            if str(payload.get("status")) in _TERMINAL:
                return
            ticks += 1
            if ticks % 15 == 0:  # 心跳，避免代理把长连接当空闲断开
                yield ": ping\n\n"
            await asyncio.sleep(interval)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
