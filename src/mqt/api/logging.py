"""结构化请求日志：请求级 req id + 可选会话 sid 归因。

动机：API 侧原先只有基本 basicConfig，出问题只能按时间翻日志。这里给每个
请求分配 id（可经 X-Request-ID 传入，否则生成），并以 contextvar 注入所有
日志记录，格式变为：

    ... INFO  [req=ab12cd34] [sid=...] mqt.research.panel_builder | 面板计算中…

背景线程不自动继承 context（如需归因，可在启动线程时显式捕获）。
"""

from __future__ import annotations

import contextvars
import logging
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.types import ASGIApp

_req_id: contextvars.ContextVar[str] = contextvars.ContextVar("req_id", default="-")
_sid: contextvars.ContextVar[str] = contextvars.ContextVar("sid", default="-")


def current_request_id() -> str:
    return _req_id.get()


class _ContextFilter(logging.Filter):
    """把 req/sid 注入每条日志记录（无请求上下文时显示 -）。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.req_id = _req_id.get()
        record.sid = _sid.get()
        return True


def install(level: int = logging.INFO) -> None:
    """安装统一的日志格式（含 req/sid 占位）。在 app 启动时调用一次。"""
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)-5s [req=%(req_id)s] [sid=%(sid)s] %(name)s | %(message)s"
        )
    )
    handler.addFilter(_ContextFilter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)


class RequestContextMiddleware(BaseHTTPMiddleware):
    """分配请求 id / 会话 id，记录访问日志与耗时，并回写 X-Request-ID。"""

    def __init__(self, app: ASGIApp, logger_name: str = "mqt.api.access") -> None:
        super().__init__(app)
        self.logger = logging.getLogger(logger_name)

    async def dispatch(self, request, call_next):  # type: ignore[no-untyped-def]
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:8]
        sid = request.headers.get("X-Session-ID") or "-"
        token_req = _req_id.set(rid)
        token_sid = _sid.set(sid)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            elapsed_ms = (time.perf_counter() - started) * 1000
            response.headers["X-Request-ID"] = rid
            # 在仍持有上下文时记录访问日志（否则显示 -）
            self.logger.info(
                "%s %s -> %d (%.0fms)",
                request.method, request.url.path, response.status_code, elapsed_ms,
            )
            return response
        finally:
            _req_id.reset(token_req)
            _sid.reset(token_sid)
