"""重计算请求的并发闸门。

FastAPI 的同步路由会占用默认线程池（40 线程）中的一个；全市场面板/回测这类
CPU + 内存密集型请求并发几个就会把线程池占满，连健康检查都要排队。

统一走 `await run_heavy(...)`：等待并发令牌时不占线程，真正的计算最多
`MQT_HEAVY_WORKERS` 个同时跑。阻塞型网络 IO（刷新估值/板块）走 `run_io`，
与重计算分开限流，避免互相挤占。
"""

from __future__ import annotations

import functools
from collections.abc import Callable

import anyio
from anyio import CapacityLimiter

from mqt.config import heavy_compute_workers

_LIMITER = CapacityLimiter(heavy_compute_workers())
_IO_LIMITER = CapacityLimiter(8)


async def run_heavy[T](fn: Callable[..., T], /, *args: object, **kwargs: object) -> T:
    """在线程池中执行阻塞计算，并用独立限流器约束并发。"""
    call = functools.partial(fn, *args, **kwargs)
    return await anyio.to_thread.run_sync(call, limiter=_LIMITER)


async def run_io[T](fn: Callable[..., T], /, *args: object, **kwargs: object) -> T:
    """在线程池中执行阻塞 IO（网络/大文件），与重计算分开限流。"""
    call = functools.partial(fn, *args, **kwargs)
    return await anyio.to_thread.run_sync(call, limiter=_IO_LIMITER)
