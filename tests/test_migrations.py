"""Alembic 基线：新库建表、旧库 stamp 后再升级。"""

from __future__ import annotations

from sqlalchemy import create_engine, inspect, text

from mqt.db.migrate import upgrade_to_head
from mqt.db.models import Base


def _tables(url: str) -> set[str]:
    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def _columns(url: str, table: str) -> set[str]:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            return {row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))}
    finally:
        engine.dispose()


def test_fresh_database_upgrades_to_head(tmp_path) -> None:
    url = f"sqlite:///{tmp_path / 'fresh.db'}"
    upgrade_to_head(url)
    tables = _tables(url)
    assert "alembic_version" in tables
    assert set(Base.metadata.tables) <= tables
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    finally:
        engine.dispose()
    assert version


def test_legacy_create_all_database_is_stamped_and_upgraded(tmp_path) -> None:
    url = f"sqlite:///{tmp_path / 'legacy.db'}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE universe"))
        conn.execute(
            text(
                "CREATE TABLE universe ("
                "symbol VARCHAR(12) PRIMARY KEY, name VARCHAR(64), "
                "added_at DATETIME, last_bar_date DATE)"
            )
        )
    engine.dispose()

    upgrade_to_head(url)

    assert "alembic_version" in _tables(url)
    assert {"market", "status"} <= _columns(url, "universe")
    # 幂等：再次升级不报错
    upgrade_to_head(url)
