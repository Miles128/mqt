"""列表端点分页契约：count/total/limit/offset 一致且向后兼容。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from mqt.api.app import app


def test_backtests_pagination_shape() -> None:
    with TestClient(app) as c:
        r = c.get("/api/v1/backtests", params={"limit": 3, "offset": 0})
        assert r.status_code == 200
        b = r.json()
        assert {"count", "total", "limit", "offset", "runs"} <= set(b)
        assert b["limit"] == 3 and b["offset"] == 0
        assert b["count"] <= 3


def test_factors_pagination_slices() -> None:
    with TestClient(app) as c:
        allf = c.get("/api/v1/factors", params={"limit": 1000}).json()
        page = c.get("/api/v1/factors", params={"limit": 5, "offset": 2}).json()
        assert page["total"] == allf["total"]
        assert page["count"] <= 5
        assert [f["key"] for f in page["factors"]] == [f["key"] for f in allf["factors"][2:7]]


def test_pagination_rejects_invalid_params() -> None:
    with TestClient(app) as c:
        assert c.get("/api/v1/backtests", params={"limit": 0}).status_code == 422
        assert c.get("/api/v1/factors", params={"offset": -1}).status_code == 422
