"""固定快照不能写生产库，损坏输入不能继续生成证据。"""

import importlib.util
import sqlite3
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_research_snapshot.py"
_spec = importlib.util.spec_from_file_location("snapshot_evidence", _SCRIPT)
evidence = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(evidence)


def test_freeze_is_read_only_and_records_exact_parameters(tmp_path):
    source = tmp_path / "source.db"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE universe (symbol TEXT, market TEXT, last_bar_date TEXT)")
        db.execute("CREATE TABLE bars (symbol TEXT,date TEXT,open REAL,high REAL,low REAL,close REAL,volume REAL,amount REAL,adjust TEXT)")
        db.executemany("INSERT INTO universe VALUES (?, 'A', '2024-01-02')", [(f"{i:06d}",) for i in range(60)])
        db.executemany("INSERT INTO bars VALUES (?, '2024-01-02', 10,10,10,10,100,1000,'qfq')", [(f"{i:06d}",) for i in range(60)])
    before = evidence.sha256(source)
    out = tmp_path / "snapshot"
    manifest = evidence.freeze(source, out, 60, "2024-01-01", "2024-02-01")
    assert evidence.sha256(source) == before
    assert len(manifest["symbols"]) == 60
    assert manifest["source_rows"] == 60
    assert manifest["parameters"]["train_frac"] == 0.6
    assert "not historical v7 replication" in manifest["scope"]
    assert all(evidence.sha256(out / name) == digest for name, digest in manifest["files"].items())
    with pytest.raises(ValueError, match="快照已存在"):
        evidence.freeze(source, out, 60, "2024-01-01", "2024-02-01")
    (out / "bars.csv.gz").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="哈希不一致"):
        evidence.compute(out, manifest)
