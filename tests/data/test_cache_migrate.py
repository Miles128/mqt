"""旧缓存表迁移到独立缓存库：复制行、删主库旧表、幂等（隔离临时库）。"""

from __future__ import annotations

import sqlite3

from sqlalchemy import create_engine, inspect

from mqt.db.models import CacheBase
from mqt.research.panel_cache import PanelRow, _panel_row_pack

_LEGACY_DDL = """
CREATE TABLE factor_panel_cache (
    params_fp VARCHAR(32) NOT NULL,
    symbol VARCHAR(12) NOT NULL,
    start VARCHAR(16) NOT NULL,
    horizon INTEGER NOT NULL,
    factor_keys_json VARCHAR(8192) NOT NULL,
    dates_json VARCHAR(8192) NOT NULL,
    values_blob BLOB NOT NULL,
    forward_blob BLOB NOT NULL,
    max_bar_date DATE,
    computed_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
    PRIMARY KEY (params_fp, symbol)
)
"""


def test_migrate_legacy_panel_cache_moves_rows_and_drops_table(tmp_path, monkeypatch) -> None:
    import mqt.db.cache as db_cache

    main_db = tmp_path / "main.db"
    cache_db = tmp_path / "main-cache.db"
    con = sqlite3.connect(main_db)
    con.execute(_LEGACY_DDL)
    dates_json, values_blob, forward_blob = _panel_row_pack(
        PanelRow("S1", ["2024-01-31"], {"mom": [0.5]}, [0.01], ["2024-02-29"]), ["mom"]
    )
    con.execute(
        "INSERT INTO factor_panel_cache VALUES (?,?,?,?,?,?,?,?,?,?)",
        ("fp1", "S1", "20140101", 20, '["mom"]', dates_json, values_blob,
         forward_blob, "2024-01-31", "2026-01-01 00:00:00"),
    )
    con.commit()
    con.close()

    cache_engine = create_engine(f"sqlite:///{cache_db}")
    monkeypatch.setattr(db_cache, "engine", cache_engine)
    monkeypatch.setattr(db_cache, "_schema_ready", False)

    from mqt.data.cache_migrate import migrate_legacy_panel_cache

    out = migrate_legacy_panel_cache(str(main_db), vacuum=True)
    assert out["status"] == "ok"
    assert out["copied"] == 1 and out["cache_rows"] == 1
    assert "factor_panel_cache" not in inspect(create_engine(f"sqlite:///{main_db}")).get_table_names()

    c2 = sqlite3.connect(cache_db)
    row = c2.execute(
        "SELECT params_fp, symbol, values_blob, dates_json FROM factor_panel_cache"
    ).fetchone()
    c2.close()
    assert row[0] == "fp1" and row[1] == "S1" and row[2] == values_blob and row[3] == dates_json
    assert CacheBase.metadata.tables  # 缓存表由 CacheBase 维护

    # 幂等：主库已无旧表
    again = migrate_legacy_panel_cache(str(main_db))
    assert again["status"] == "no_legacy_table"
