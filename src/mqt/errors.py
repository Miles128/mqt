"""领域异常：数据/研究层的错误语义，由全局处理器统一映射为 HTTP 状态。

设计要点——**多重继承保持向后兼容**：领域异常同时继承它所替代的内建异常，
因此既有 `except ValueError` / `except RuntimeError` 与既有测试断言继续有效，
迁移可以逐处进行而不需要一次性改完。

| 异常 | 状态 | 何时用 |
|---|---|---|
| InvalidError | 400 | 参数/输入非法（因子不存在、列不合法） |
| NotFoundError | 404 | 目标不存在（标的无数据、任务/模型不存在） |
| ConflictError | 409 | 状态冲突（已有任务在跑、股票池为空、区间非法） |
| UpstreamError | 502 | 上游数据源失败（下载失败、接口超时/为空） |
"""

from __future__ import annotations


class DomainError(Exception):
    """领域异常基类：status_code 决定 HTTP 状态。"""

    status_code = 400


class InvalidError(DomainError, ValueError):
    status_code = 400


class NotFoundError(DomainError, LookupError):
    status_code = 404


class ConflictError(DomainError, RuntimeError):
    status_code = 409


class UpstreamError(DomainError, RuntimeError):
    status_code = 502
