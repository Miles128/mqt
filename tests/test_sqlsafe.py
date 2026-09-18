"""SQL 护栏测试：非法标识符/字面量/数据源必须被拒绝。"""

from __future__ import annotations

import pytest

from mqt.db.sqlsafe import ident, idents, literal, read_source


def test_ident_accepts_plain_names() -> None:
    assert ident("bars") == "bars"
    assert idents(["symbol", "date"]) == "symbol, date"


@pytest.mark.parametrize("bad", ["bars; DROP TABLE", "x'); DROP--", "1bad", "", "a b"])
def test_ident_rejects_injection(bad: str) -> None:
    with pytest.raises(ValueError):
        ident(bad)


def test_literal_escapes_quotes() -> None:
    assert literal("a'b") == "'a''b'"
    assert literal("/tmp/x.parquet") == "'/tmp/x.parquet'"


def test_literal_rejects_nul() -> None:
    with pytest.raises(ValueError):
        literal("a\x00b")


def test_read_source_allowlist() -> None:
    assert read_source("read_parquet('/x/y.parquet')")
    assert read_source("sqlite_scan('/db', 'bars')")
    for bad in ["evil(1)", "read_parquet('/x'); DROP TABLE bars--", "bars"]:
        with pytest.raises(ValueError):
            read_source(bad)
