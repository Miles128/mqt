"""API 层 smoke 测试：TestClient + 临时 SQLite（不碰真实 mqt.db）。

通过 monkeypatch mqt.db.session 的 engine/SessionLocal 隔离数据：
init_db（lifespan）与 get_session 均查找模块全局名，patch 后指向临时库。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.db.models import Base


@pytest.fixture
def client(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'smoke.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("mqt.db.session.engine", engine)
    monkeypatch.setattr("mqt.db.session.SessionLocal", TestSession)
    from mqt.api.app import app

    with TestClient(app) as test_client:
        yield test_client


def test_health(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["service"] == "mqt"


def test_bars_status_empty(client: TestClient) -> None:
    resp = client.get("/api/v1/bars/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {"symbols": 0, "warehouse": []}


def test_bars_404_when_missing(client: TestClient) -> None:
    resp = client.get("/api/v1/bars", params={"symbol": "600519"})
    assert resp.status_code == 404


def test_strategies_roundtrip(client: TestClient) -> None:
    resp = client.get("/api/v1/strategies")
    assert resp.status_code == 200
    builtin_count = resp.json()["builtin_count"]
    assert builtin_count >= 5

    resp = client.post(
        "/api/v1/strategies",
        json={
            "name": "测试策略",
            "entry_expr": "cross_up(sma(close, 5), sma(close, 20))",
            "exit_expr": "cross_down(sma(close, 5), sma(close, 20))",
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["name"] == "测试策略"

    resp = client.get("/api/v1/strategies")
    assert resp.json()["user_count"] == 1


def test_strategies_rejects_invalid_expr(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/strategies",
        json={"name": "坏策略", "entry_expr": "no_such_column > 1", "exit_expr": "close < 0"},
    )
    assert resp.status_code == 400


def test_factors_roundtrip(client: TestClient) -> None:
    resp = client.get("/api/v1/factors", params={"limit": 1000})
    assert resp.status_code == 200
    # 内置因子库 200+（total 为全量，count 为当前页）
    assert resp.json()["total"] >= 200

    resp = client.post(
        "/api/v1/factors",
        json={
            "key": "my_mom",
            "name": "自定义动量",
            "expression": "close / close.shift(10) - 1",
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["key"] == "my_mom"

    resp = client.get("/api/v1/factors", params={"limit": 1000})
    assert any(f["key"] == "my_mom" for f in resp.json()["factors"])


def test_factors_rejects_bad_name(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/factors",
        json={"key": "1bad", "name": "x", "expression": "close"},
    )
    assert resp.status_code == 400


def test_ml_models_empty(client: TestClient) -> None:
    resp = client.get("/api/v1/research/ml-models")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 0 and body["models"] == []
    assert {"total", "limit", "offset"} <= set(body)


def test_learned_factors_empty(client: TestClient) -> None:
    resp = client.get("/api/v1/research/learned-factors")
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 0 and body["factors"] == []
    assert {"total", "limit", "offset"} <= set(body)


def test_cross_ic_empty_universe(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/research/cross-ic",
        json={"max_stocks": 50, "horizon": 20, "async_run": False},
    )
    assert resp.status_code == 400
    assert "面板为空" in resp.json()["detail"]


def test_cross_ic_async_task_lifecycle(client: TestClient) -> None:
    """异步任务：提交 → 轮询 → 无数据时失败（message 含原因）。"""
    import time

    resp = client.post(
        "/api/v1/research/cross-ic",
        json={"max_stocks": 50, "horizon": 20, "async_run": True},
    )
    assert resp.status_code == 200
    task_id = resp.json()["task_id"]

    for _ in range(50):
        task = client.get(f"/api/v1/research/task/{task_id}").json()
        if task["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    assert task["status"] == "failed"
    assert "面板为空" in task["message"]


def test_mining_task_404(client: TestClient) -> None:
    resp = client.get("/api/v1/research/task/99999")
    assert resp.status_code == 404


def test_cross_ml_unknown_factor(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/research/cross-ml",
        json={"features": ["mom20", "no_such_factor", "rsi14"], "async_run": False},
    )
    assert resp.status_code == 400
    assert "未知因子" in resp.json()["detail"]


def test_market_status_empty(client: TestClient) -> None:
    resp = client.get("/api/v1/market/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0
    assert body["auto_sync"]["enabled"] is False


def test_factor_refine_empty_universe(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/research/factor-refine",
        json={"max_stocks": 50, "async_run": False},
    )
    assert resp.status_code == 400
    assert "面板为空" in resp.json()["detail"]


def test_factor_ortho_empty_universe(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/research/factor-ortho",
        json={"factor_keys": ["mom"], "async_run": False},
    )
    assert resp.status_code == 400
    assert "面板为空" in resp.json()["detail"]


def test_regime_combo_empty_universe(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/research/regime-combo",
        json={"max_stocks": 50, "async_run": False},
    )
    assert resp.status_code == 400
    assert "面板为空" in resp.json()["detail"]


def test_timing_combo_empty_universe(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/research/timing-combo",
        json={"max_stocks": 50, "async_run": False},
    )
    assert resp.status_code == 400
    assert "面板为空" in resp.json()["detail"]


def test_deep_factor_empty_universe(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/research/deep-factor",
        json={"max_stocks": 100, "epochs": 3, "async_run": False},
    )
    assert resp.status_code == 400
    assert "无可用" in resp.json()["detail"]


def test_lhb_ic_empty_universe(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/research/lhb-ic",
        json={"max_stocks": 50, "async_run": False},
    )
    assert resp.status_code == 400
    assert "面板为空" in resp.json()["detail"]


def test_advanced_research_async_returns_task_id(client: TestClient) -> None:
    for path in (
        "/api/v1/research/factor-refine",
        "/api/v1/research/regime-combo",
        "/api/v1/research/timing-combo",
        "/api/v1/research/deep-factor",
        "/api/v1/research/lhb-ic",
    ):
        resp = client.post(path, json={"async_run": True})
        assert resp.status_code == 200, path
        assert "task_id" in resp.json()

    resp = client.post(
        "/api/v1/research/factor-ortho",
        json={"factor_keys": ["mom"], "async_run": True},
    )
    assert resp.status_code == 200
    assert "task_id" in resp.json()


def test_screener_empty_universe(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/screener/run",
        json={"conditions": [{"key": "mom20", "op": "top_n", "n": 10}]},
    )
    assert resp.status_code == 400
    assert "面板为空" in resp.json()["detail"]


def test_paper_account_bootstraps(client: TestClient) -> None:
    resp = client.get("/api/v1/paper")
    assert resp.status_code == 200
    body = resp.json()
    assert body["account"]["init_cash"] == 100000
    assert body["positions"] == []


def test_portfolio_too_few_prices(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/portfolio/optimize",
        json={"symbols": ["600000", "000001"], "method": "equal"},
    )
    assert resp.status_code == 400


def test_backtest_scan_missing_symbol(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/backtests/scan",
        json={"symbol": "600519", "kind": "sma_cross", "n": 3},
    )
    assert resp.status_code == 404


def test_response_contracts_are_explicit(client: TestClient) -> None:
    """关键端点必须有显式响应模型（而非裸 dict），且实测字段不被丢。"""
    schema = client.get("/openapi.json").json()

    def ref(path: str) -> str:
        node = schema["paths"][path]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        return node.get("$ref", "").rsplit("/", 1)[-1]

    assert ref("/api/v1/bars") == "BarsOut"
    assert ref("/api/v1/bars/status") == "WarehouseStatusOut"
    assert ref("/health") == "HealthOut"

    # 实测：响应字段与模型一致（无数据时也必须满足外壳契约）
    status = client.get("/api/v1/bars/status").json()
    assert set(status) == {"symbols", "warehouse"}
    assert client.get("/health").json() == {"status": "ok", "service": "mqt"}


def test_task_cancel_404_and_conflict(client: TestClient) -> None:
    assert client.post("/api/v1/research/task/99999/cancel").status_code == 404
    assert client.post("/api/v1/market/task/99999/cancel").status_code == 404

    from mqt.db.models import MiningTask
    from mqt.db.session import SessionLocal

    with SessionLocal() as session:
        task = MiningTask(kind="cross_ic", status="running")
        session.add(task)
        session.commit()
        task_id = task.id
    # 行存在但不在本进程 _ACTIVE 中（例如上一进程残留）→ 拒绝而不是假装取消
    assert client.post(f"/api/v1/research/task/{task_id}/cancel").status_code == 409


def test_task_events_streams_terminal_state(client: TestClient) -> None:
    from mqt.db.models import MiningTask
    from mqt.db.session import SessionLocal

    with SessionLocal() as session:
        task = MiningTask(kind="cross_ic", status="done", message="完成", result={"ok": True})
        session.add(task)
        session.commit()
        task_id = task.id

    with client.stream("GET", f"/api/v1/research/task/{task_id}/events") as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert "event: task" in body
    assert '"status":"done"' in body
    assert '"ok":true' in body


def test_system_maintenance_smoke(client: TestClient) -> None:
    schema = client.get("/api/v1/system/schema")
    assert schema.status_code == 200
    assert schema.json()["schema_version"] >= 1

    constituents = client.get("/api/v1/system/constituents")
    assert constituents.status_code == 200
    assert "items" in constituents.json()

    backups = client.get("/api/v1/system/backups")
    assert backups.status_code == 200
    assert "items" in backups.json()


def test_metron_rejects_empty_panel(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/research/metron",
        json={"factors": ["mom", "reversal"], "max_stocks": 50, "async_run": False},
    )
    assert resp.status_code in (400, 422)
