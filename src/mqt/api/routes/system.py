"""数据与系统维护端点：体检、schema、缓存、备份、基准、成分股、Parquet、压缩。"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from mqt.api.execution import run_heavy, run_io
from mqt.config import DATA_START
from mqt.db.session import get_request_session

logger = logging.getLogger(__name__)
router = APIRouter()


def _db_path() -> Path:
    from mqt.db.session import _DATABASE_URL

    raw = _DATABASE_URL.removeprefix("sqlite:///")
    return Path(raw)


class DoctorFinding(BaseModel):
    check: str
    level: str
    count: int | None = None
    detail: str = ""


class DoctorOut(BaseModel):
    status: str
    checked_at: str
    findings: list[DoctorFinding]


class SchemaOut(BaseModel):
    schema_version: int
    stored_version: str | None = None
    missing_core_tables: list[str] = Field(default_factory=list)
    tables: int
    db_mb: float | None = None
    freelist_pages: int | None = None


class CacheStatsOut(BaseModel):
    fingerprints: int
    rows: int
    blob_mb: float


class CacheEntryOut(BaseModel):
    params_fp: str
    rows: int
    mb: float
    factors: int
    start: str | None = None
    last_bar_min: str | None = None
    last_bar_max: str | None = None
    computed_at: str | None = None


class CacheReportOut(BaseModel):
    stats: CacheStatsOut
    fingerprints: list[CacheEntryOut]


class BackupFileOut(BaseModel):
    name: str
    path: str
    mb: float
    modified_at: str


class BackupListOut(BaseModel):
    items: list[BackupFileOut]


class BackupCreateOut(BaseModel):
    path: str
    mb: float
    created_at: str
    removed: list[str] = Field(default_factory=list)


class BenchmarkRefreshRequest(BaseModel):
    start: str = Field(default=DATA_START, pattern=r"^\d{8}$")


class BenchmarkRefreshOut(BaseModel):
    symbol: str
    rows: int
    inserted: int
    updated: int
    last_date: str
    start: str


class ConstituentStatusOut(BaseModel):
    index_code: str
    snapshots: int
    first_as_of: str | None = None
    last_as_of: str | None = None
    latest_rows: int


class ConstituentsOut(BaseModel):
    items: list[ConstituentStatusOut]


class ConstituentsRefreshRequest(BaseModel):
    indices: list[str] | None = None


class ConstituentsRefreshOut(BaseModel):
    snapshots: dict[str, dict[str, object]]
    indices: list[str]


class ParquetExportRequest(BaseModel):
    start: str = Field(default="20140101", pattern=r"^\d{8}$")


class ParquetExportOut(BaseModel):
    start: str
    tables: list[dict[str, object]]
    meta: dict[str, object]


class CompactRequest(BaseModel):
    vacuum: bool = True
    keep_cache: int = Field(default=4, ge=1, le=20)


class CompactOut(BaseModel):
    cache_removed: int
    cache_evicted: int
    cache_stats: CacheStatsOut
    main: dict[str, object]


@router.get("/system/doctor", response_model=DoctorOut, response_model_exclude_unset=True)
async def system_doctor(db: Session = Depends(get_request_session)) -> dict[str, object]:
    from mqt.data.doctor import run_checks
    from mqt.db.cache import get_cache_session

    def _run() -> dict[str, object]:
        cache = get_cache_session()
        try:
            return run_checks(db, cache_db=cache)
        finally:
            cache.close()

    return await run_io(_run)


@router.get("/system/schema", response_model=SchemaOut, response_model_exclude_unset=True)
def system_schema(db: Session = Depends(get_request_session)) -> dict[str, object]:
    from mqt.db.schema import schema_info

    return schema_info(db)


@router.get("/system/cache", response_model=CacheReportOut, response_model_exclude_unset=True)
def system_cache(
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, object]:
    from mqt.data.maintenance import cache_report, cache_stats
    from mqt.db.cache import get_cache_session

    cache = get_cache_session()
    try:
        return {"stats": cache_stats(cache), "fingerprints": cache_report(cache, limit=limit)}
    finally:
        cache.close()


@router.get("/system/backups", response_model=BackupListOut, response_model_exclude_unset=True)
def system_backups() -> dict[str, object]:
    db_path = _db_path()
    backup_dir = db_path.parent / "backups"
    items: list[dict[str, object]] = []
    if backup_dir.exists():
        files = sorted(backup_dir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        for f in files[:30]:
            stat = f.stat()
            items.append(
                {
                    "name": f.name,
                    "path": str(f),
                    "mb": round(stat.st_size / 1e6, 1),
                    "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                }
            )
    return {"items": items}


@router.post("/system/backup", response_model=BackupCreateOut, response_model_exclude_unset=True)
async def system_backup(db: Session = Depends(get_request_session)) -> dict[str, object]:
    from mqt.data.backup import backup

    db_path = _db_path()

    def _run() -> dict[str, object]:
        return backup(db, str(db_path))

    return await run_io(_run)


@router.post("/system/benchmark/refresh", response_model=BenchmarkRefreshOut, response_model_exclude_unset=True)
async def system_benchmark_refresh(
    req: BenchmarkRefreshRequest | None = None,
    db: Session = Depends(get_request_session),
) -> dict[str, object]:
    from mqt.data.benchmark import refresh_total_return_benchmark

    start = req.start if req is not None else DATA_START
    return await run_io(refresh_total_return_benchmark, db, start=start)


@router.get("/system/constituents", response_model=ConstituentsOut, response_model_exclude_unset=True)
def system_constituents(db: Session = Depends(get_request_session)) -> dict[str, object]:
    from mqt.data.constituents import constituent_status

    return {"items": constituent_status(db)}


@router.post("/system/constituents/refresh", response_model=ConstituentsRefreshOut, response_model_exclude_unset=True)
async def system_constituents_refresh(
    req: ConstituentsRefreshRequest | None = None,
    db: Session = Depends(get_request_session),
) -> dict[str, object]:
    from mqt.data.constituents import refresh_index_constituents

    indices = req.indices if req is not None else None
    return await run_io(refresh_index_constituents, db, indices)


@router.post("/system/parquet/export", response_model=ParquetExportOut, response_model_exclude_unset=True)
async def system_parquet_export(req: ParquetExportRequest | None = None) -> dict[str, object]:
    from mqt.data.parquet_store import export_all

    start = req.start if req is not None else "20140101"
    return await run_io(export_all, str(_db_path()), start=start)


@router.post("/system/compact", response_model=CompactOut, response_model_exclude_unset=True)
async def system_compact(
    req: CompactRequest | None = None,
    db: Session = Depends(get_request_session),
) -> dict[str, object]:
    from mqt.data.maintenance import cache_stats, compact, maintain_panel_cache
    from mqt.db.cache import get_cache_session

    vacuum = req.vacuum if req is not None else True
    keep = req.keep_cache if req is not None else 4

    def _run() -> dict[str, object]:
        cache = get_cache_session()
        try:
            result = maintain_panel_cache(cache, current_start=DATA_START, keep=keep)
            if vacuum:
                cache.commit()
                cache.execute(text("VACUUM"))
                cache.commit()
            main = compact(db, vacuum=vacuum)
            stats = cache_stats(cache)
            return {
                "cache_removed": int(result["legacy"]["removed_rows"]),
                "cache_evicted": int(result["evicted"]["removed_fingerprints"]),
                "cache_stats": stats,
                "main": main,
            }
        finally:
            cache.close()

    return await run_heavy(_run)
