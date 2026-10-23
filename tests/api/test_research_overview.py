"""AI 研究简报：只读聚合最近的落库结果。"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.db.models import Bar, Base, MiningTask


@pytest.fixture
def session_factory(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'overview.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("mqt.db.session.engine", engine)
    monkeypatch.setattr("mqt.db.session.SessionLocal", TestSession)
    return TestSession


@pytest.fixture
def client(session_factory):
    from mqt.api.app import app

    with TestClient(app) as test_client:
        yield test_client


def test_overview_empty_database_is_readable(client: TestClient) -> None:
    resp = client.get("/api/v1/research/overview")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data"]["bars"] == 0
    assert body["regime"]["label"] == "unknown"
    assert body["factors"] == []
    assert isinstance(body["strategies"], list)
    assert body["verdict"]["label"]
    assert body["pipeline"][0]["status"] == "pending"


def test_overview_uses_latest_valid_research(client: TestClient, session_factory) -> None:
    session = session_factory()
    try:
        start = date(2025, 1, 1)
        for i in range(260):
            session.add(
                Bar(
                    symbol="H00300",
                    date=start + timedelta(days=i),
                    open=100 + i,
                    high=101 + i,
                    low=99 + i,
                    close=100 + i,
                    volume=1.0,
                    adjust="none",
                )
            )
        session.add(
            MiningTask(
                kind="cross_ic",
                status="done",
                message="",
                result={
                    "symbols": 5000,
                    "horizon": 20,
                    "rows": 289033,
                    "screened": 125,
                    "ranking": [
                        {
                            "factor": "liquidity",
                            "name": "成交额均值",
                            "group": "量价",
                            "category": "技术面",
                            "ic_mean": -0.15,
                            "ic_ir": -1.1,
                            "ic_positive_ratio": 0.1,
                            "recent_ic": -0.14,
                            "stale": False,
                            "sign_flip": False,
                            "recent_pass": True,
                        },
                        {
                            "factor": "liquidity20",
                            "name": "成交额均值(20)（兼容别名）",
                            "group": "量价",
                            "category": "技术面",
                            "ic_mean": -0.15,
                            "ic_ir": -1.1,
                            "ic_positive_ratio": 0.1,
                        },
                    ],
                },
            )
        )
        session.add(
            MiningTask(
                kind="regime",
                status="done",
                message="",
                result={
                    "months": 75,
                    "metrics": {
                        "annual_return": 0.19,
                        "benchmark_annual": 0.14,
                        "excess_annual": 0.05,
                        "max_drawdown": -0.48,
                        "sharpe": 0.67,
                    },
                    "equity": [{"time": "2020-05-29", "value": 1.0}],
                    "benchmark_equity": [{"time": "2020-05-29", "value": 1.0}],
                },
            )
        )
        session.commit()
    finally:
        session.close()

    resp = client.get("/api/v1/research/overview")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["regime"]["label"] == "bull"
    assert [row["factor"] for row in body["factors"]] == ["liquidity"]
    assert any(row["title"] == "Regime 三态轮动" for row in body["strategies"])
    assert body["pipeline"][0]["status"] == "done"
    assert body["latest_factor_task_at"] is not None
