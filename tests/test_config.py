"""配置集中化测试：默认值、env 覆盖、范围校验、pytest 感知。"""

from __future__ import annotations

from mqt import config


def test_data_start_policy() -> None:
    assert config.DATA_START == "20140101"
    assert config.DATA_START_ISO == "2014-01-01"


def test_download_workers_default_and_override(monkeypatch) -> None:
    monkeypatch.delenv("MQT_DOWNLOAD_WORKERS", raising=False)
    assert config.download_workers() == 6
    monkeypatch.setenv("MQT_DOWNLOAD_WORKERS", "3")
    assert config.download_workers() == 3
    # 越界收敛到区间内
    monkeypatch.setenv("MQT_DOWNLOAD_WORKERS", "99")
    assert config.download_workers() == 12
    # 非法值回退默认
    monkeypatch.setenv("MQT_DOWNLOAD_WORKERS", "abc")
    assert config.download_workers() == 6


def test_panel_workers_default(monkeypatch) -> None:
    monkeypatch.delenv("MQT_PANEL_WORKERS", raising=False)
    assert config.panel_workers() == 1


def test_cors_origins_default_and_override(monkeypatch) -> None:
    monkeypatch.delenv("MQT_CORS_ORIGINS", raising=False)
    assert "http://localhost:5175" in config.cors_origins()
    monkeypatch.setenv("MQT_CORS_ORIGINS", "http://a:1, http://b:2")
    assert config.cors_origins() == ["http://a:1", "http://b:2"]


def test_auto_toggles_respect_pytest(monkeypatch) -> None:
    # pytest 环境下一律关闭（避免后台线程/联网副作用）
    monkeypatch.setenv("MQT_AUTO_DOWNLOAD", "1")
    monkeypatch.setenv("MQT_AUTO_MAINTENANCE", "1")
    assert config.auto_download_enabled() is False
    assert config.auto_maintenance_enabled() is False
    # 移除 pytest 标记后按 env 生效
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert config.auto_download_enabled() is True
    assert config.auto_maintenance_enabled() is True
    monkeypatch.setenv("MQT_AUTO_DOWNLOAD", "0")
    assert config.auto_download_enabled() is False


def test_parquet_dir_created(monkeypatch, tmp_path) -> None:
    target = tmp_path / "pq"
    monkeypatch.setenv("MQT_PARQUET_DIR", str(target))
    out = config.parquet_dir()
    assert out == target and out.exists()


def test_database_url_default_and_override(monkeypatch) -> None:
    monkeypatch.delenv("QUANTTRADE_DATABASE_URL", raising=False)
    assert config.database_url() == "sqlite:///./mqt.db"
    monkeypatch.setenv("QUANTTRADE_DATABASE_URL", "sqlite:///x.db")
    assert config.database_url() == "sqlite:///x.db"


def test_cache_database_url_defaults_next_to_main(monkeypatch) -> None:
    monkeypatch.delenv("QUANTTRADE_DATABASE_URL", raising=False)
    monkeypatch.delenv("QUANTTRADE_CACHE_DATABASE_URL", raising=False)
    assert config.cache_database_url() == "sqlite:///mqt-cache.db"
    monkeypatch.setenv("QUANTTRADE_DATABASE_URL", "sqlite:////tmp/foo.db")
    assert config.cache_database_url() == "sqlite:////tmp/foo-cache.db"
    monkeypatch.setenv("QUANTTRADE_CACHE_DATABASE_URL", "sqlite:////tmp/other.db")
    assert config.cache_database_url() == "sqlite:////tmp/other.db"


def test_backup_keep_env(monkeypatch) -> None:
    monkeypatch.delenv("MQT_BACKUP_KEEP", raising=False)
    assert config.backup_keep() == 3
    monkeypatch.setenv("MQT_BACKUP_KEEP", "5")
    assert config.backup_keep() == 5
