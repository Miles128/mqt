"""全局配置：数据起点 + 所有环境变量的唯一入口。

约定：每个可配置项都有默认值、范围校验与说明；模块不再各自 `os.environ.get`。
读取函数保持「每次调用读环境」（而非导入时快照），以便测试 monkeypatch 生效。
"""

from __future__ import annotations

import os
from pathlib import Path

# ── 数据政策 ──────────────────────────────────────────────
# 仅保留 2014 年以来数据（约 12 年完整周期，含 2015 股灾/2016 熔断/2018 熊市）
DATA_START = "20140101"
DATA_START_ISO = "2014-01-01"


# ── 内部工具 ──────────────────────────────────────────────
def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _flag(name: str, default: bool) -> bool:
    raw = _env(name, "1" if default else "0").lower()
    return raw in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(_env(name, str(default)))))
    except ValueError:
        return default


# ── 运行环境 ──────────────────────────────────────────────
def in_pytest() -> bool:
    """pytest 环境（用于跳过后台线程/联网循环等副作用）。"""
    return bool(os.environ.get("PYTEST_CURRENT_TEST"))


def database_url() -> str:
    return _env("QUANTTRADE_DATABASE_URL", "sqlite:///./mqt.db")


def cache_database_url() -> str:
    """研究面板缓存库 URL：默认与主库同目录的 `<主库名>-cache.db`。

    缓存是可重建的派生数据（曾占主库 16.6GB / 18GB），拆独立文件后主库的
    备份 / VACUUM / 拷贝只涉及行情；缓存整体删除也不影响主库。
    """
    explicit = _env("QUANTTRADE_CACHE_DATABASE_URL")
    if explicit:
        return explicit
    main = database_url()
    if main.startswith("sqlite:///") and ":memory:" not in main:
        path = Path(main.removeprefix("sqlite:///"))
        return f"sqlite:///{path.with_name(path.stem + '-cache' + path.suffix)}"
    return "sqlite:///./mqt-cache.db"


def backup_keep() -> int:
    """自动备份滚动保留份数（仅 mqt-<时间戳>.db；pre-restore 现场保留）。"""
    return _int_env("MQT_BACKUP_KEEP", 3, 1, 30)


# ── 下载与后台任务 ────────────────────────────────────────
def auto_download_enabled() -> bool:
    """API 进程内自动补数：默认关闭（避免与显式任务争锁/触发限流）。"""
    return not in_pytest() and _flag("MQT_AUTO_DOWNLOAD", False)


def auto_maintenance_enabled() -> bool:
    """下载完成后自动维护（清死缓存 + 重导 Parquet）：默认开启。"""
    return not in_pytest() and _flag("MQT_AUTO_MAINTENANCE", True)


def download_workers() -> int:
    """下载进程池并发（SQLite 写锁折中，默认 6）。"""
    return _int_env("MQT_DOWNLOAD_WORKERS", 6, 1, 12)


def research_workers() -> int:
    """研究任务并发（线程池，默认 2）。

    重计算为 CPU/内存密集型，并发过高会互相拖慢并放大面板内存峰值。
    """
    return _int_env("MQT_RESEARCH_WORKERS", 2, 1, 8)


def heavy_compute_workers() -> int:
    """同步重计算请求并发上限（默认 2，避免占满 FastAPI 线程池）。"""
    return _int_env("MQT_HEAVY_WORKERS", 2, 1, 8)


# ── 研究面板 ──────────────────────────────────────────────
def panel_workers() -> int:
    """面板构建并发（forkserver 在后台线程下有限制，默认 1）。"""
    return _int_env("MQT_PANEL_WORKERS", 1, 1, 16)


def panel_cache_budget_mb() -> int:
    """研究面板缓存预算（MB）。超过则跳过缓存直接计算。

    高截面频率 × 多因子的面板极大（日频×257 因子×3000 股 ≈ 9.5GB），
    必须设护栏；可用 MQT_PANEL_CACHE_MB 覆盖。
    """
    return _int_env("MQT_PANEL_CACHE_MB", 2000, 0, 100_000)


def panel_cache_keep() -> int:
    """自动维护保留的最近缓存指纹数（按写入时间）。"""
    return _int_env("MQT_PANEL_CACHE_KEEP", 4, 1, 100)


# ── 存储 ─────────────────────────────────────────────────
def parquet_dir() -> Path:
    """Parquet 输出目录（可由 mqt export-parquet 重建）。"""
    p = Path(_env("MQT_PARQUET_DIR", "./data/parquet"))
    p.mkdir(parents=True, exist_ok=True)
    return p


# ── API ──────────────────────────────────────────────────
def cors_origins() -> list[str]:
    """允许的前端来源；逗号分隔覆盖，默认 Vite 5175。"""
    raw = _env("MQT_CORS_ORIGINS")
    if raw:
        return [o.strip() for o in raw.split(",") if o.strip()]
    return ["http://localhost:5175", "http://127.0.0.1:5175"]
