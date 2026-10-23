"""显式 schema 版本：初始化、幂等、拒绝未来版本。"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mqt.db.models import Base
from mqt.db.schema import SCHEMA_VERSION, ensure_schema_version, schema_info


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def test_schema_version_is_created_once(db) -> None:
    assert ensure_schema_version(db) == SCHEMA_VERSION
    assert ensure_schema_version(db) == SCHEMA_VERSION
    info = schema_info(db)
    assert info["stored_version"] == str(SCHEMA_VERSION)
    assert info["missing_core_tables"] == []


def test_schema_rejects_future_database(db) -> None:
    ensure_schema_version(db, version=SCHEMA_VERSION)
    with pytest.raises(RuntimeError, match="高于代码支持"):
        ensure_schema_version(db, version=SCHEMA_VERSION - 1)
