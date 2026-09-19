"""请求正常结束与异常结束时都必须归还连接。"""
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import QueuePool

from mqt.db.models import Base, UniverseStock
from mqt.db.session import get_request_session


@pytest.mark.parametrize("fail", [False, True])
def test_request_closes_session_and_rolls_back(tmp_path, monkeypatch, fail):
    engine = create_engine(f"sqlite:///{tmp_path / 'request.db'}", poolclass=QueuePool, pool_size=1, max_overflow=0)
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine)
    monkeypatch.setattr("mqt.db.session.SessionLocal", maker)
    app = FastAPI()

    @app.get("/test")
    def endpoint(db: Session = Depends(get_request_session)):
        db.add(UniverseStock(symbol="pending", name="pending", market="A"))
        db.flush()
        if fail:
            raise RuntimeError("failed")
        return {"ok": True}

    with TestClient(app, raise_server_exceptions=False) as client:
        for _ in range(3):
            response = client.get("/test")
            assert response.status_code == (500 if fail else 200)
            assert engine.pool.checkedout() == 0
    with maker() as db:
        assert db.scalar(select(UniverseStock)) is None
    engine.dispose()
