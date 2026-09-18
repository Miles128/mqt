"""结构化日志：req/sid 归因与 X-Request-ID 回写。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from mqt.api.app import app
from mqt.api.logging import current_request_id


def test_request_id_echoed_and_scoped() -> None:
    with TestClient(app) as c:
        r = c.get("/health", headers={"X-Request-ID": "abc123", "X-Session-ID": "s1"})
        assert r.status_code == 200
        assert r.headers["X-Request-ID"] == "abc123"
    # 请求外无上下文
    assert current_request_id() == "-"


def test_request_id_generated_when_absent() -> None:
    with TestClient(app) as c:
        r = c.get("/health")
        assert len(r.headers["X-Request-ID"]) == 8
