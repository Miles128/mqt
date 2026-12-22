"""自动同步：调度窗口、龙虎榜增量起点、任务链跳过。"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from mqt.data.auto_sync import (
    auto_download_enabled,
    expected_session,
    lhb_auto_start,
    run_auto_sync,
    should_run_auto_sync,
)

SH = ZoneInfo("Asia/Shanghai")


def _sh(y: int, m: int, d: int, hh: int, mm: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=SH)


def test_expected_session_before_close_uses_previous_weekday() -> None:
    assert expected_session(_sh(2026, 9, 14, 10, 0)) == date(2026, 9, 11)  # Mon before close → Fri
    assert expected_session(_sh(2026, 9, 13, 1, 40)) == date(2026, 9, 11)  # Sun → Fri


def test_expected_session_after_close_is_today() -> None:
    assert expected_session(_sh(2026, 9, 14, 16, 30)) == date(2026, 9, 14)


def test_should_run_when_bars_behind() -> None:
    now = _sh(2026, 9, 13, 1, 40)
    assert should_run_auto_sync(
        now, last_bar=date(2026, 9, 2), last_success=None, task_running=False
    )


def test_should_not_run_when_fresh_before_close() -> None:
    now = _sh(2026, 9, 14, 10, 0)
    assert not should_run_auto_sync(
        now, last_bar=date(2026, 9, 11), last_success=date(2026, 9, 11), task_running=False
    )


def test_should_run_weekday_after_close_once() -> None:
    now = _sh(2026, 9, 14, 16, 35)
    assert should_run_auto_sync(
        now, last_bar=date(2026, 9, 11), last_success=date(2026, 9, 11), task_running=False
    )
    assert not should_run_auto_sync(
        now, last_bar=date(2026, 9, 14), last_success=date(2026, 9, 14), task_running=False
    )


def test_should_not_run_when_task_already_running() -> None:
    now = _sh(2026, 9, 14, 16, 35)
    assert not should_run_auto_sync(
        now, last_bar=date(2026, 9, 2), last_success=None, task_running=True
    )


def test_lhb_auto_start_resumes_from_last_day() -> None:
    assert lhb_auto_start(date(2026, 9, 2), date(2026, 9, 13)) == "20260902"


def test_lhb_auto_start_lookback_when_empty() -> None:
    assert lhb_auto_start(None, date(2026, 9, 13), lookback_days=30) == "20260814"


def test_auto_download_enabled_default_off(monkeypatch: pytest.MonkeyPatch) -> None:
    # 默认关闭（避免 API 进程内联网轮询争抢写锁/限流）
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.delenv("MQT_AUTO_DOWNLOAD", raising=False)
    assert auto_download_enabled() is False


def test_auto_download_enabled_explicit_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("MQT_AUTO_DOWNLOAD", "1")
    assert auto_download_enabled() is True


def test_auto_download_enabled_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("MQT_AUTO_DOWNLOAD", "0")
    assert auto_download_enabled() is False


def test_run_auto_sync_skips_when_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("mqt.data.auto_sync.current_task", lambda _db: {"status": "running"})
    assert run_auto_sync(object()) == {"ok": False, "skipped": "running"}


def test_run_auto_sync_chains_a_share_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class _Task:
        def __init__(self, name: str) -> None:
            self.id = {"bars": 1, "lhb": 2, "valuation": 3}[name]
            self.status = "done"
            self.message = name

    monkeypatch.setattr("mqt.data.auto_sync.current_task", lambda _db: {"status": "done"})
    monkeypatch.setattr(
        "mqt.data.auto_sync.refresh_universe",
        lambda _db, market="A": calls.append(f"universe:{market}") or {"total": 1},
    )
    monkeypatch.setattr("mqt.data.auto_sync._constituents_due", lambda _db, _today: True)
    monkeypatch.setattr(
        "mqt.data.auto_sync.refresh_index_constituents",
        lambda _db, codes: calls.append(f"constituents:{len(codes)}") or {"snapshots": {}},
    )
    monkeypatch.setattr(
        "mqt.data.auto_sync.start_market_download",
        lambda _db, **kw: calls.append(f"bars:{kw['market']}:{kw['mode']}") or _Task("bars"),
    )
    monkeypatch.setattr(
        "mqt.data.auto_sync.start_lhb_download",
        lambda _db, **kw: calls.append(f"lhb:{kw['start']}") or _Task("lhb"),
    )
    monkeypatch.setattr(
        "mqt.data.auto_sync.start_valuation_download",
        lambda _db, **_kw: calls.append("valuation") or _Task("valuation"),
    )
    monkeypatch.setattr("mqt.data.auto_sync._wait_task", lambda _db, task_id: _Task("bars"))
    monkeypatch.setattr("mqt.data.auto_sync._max_lhb_date", lambda _db: date(2026, 9, 2))
    monkeypatch.setattr("mqt.data.auto_sync._today_sh", lambda: date(2026, 9, 13))

    result = run_auto_sync(object())
    assert result["ok"] is True
    assert calls == [
        "universe:A",
        "constituents:4",
        "bars:A:update",
        "lhb:20260902",
        "valuation",
    ]


def test_run_auto_sync_triggers_maintenance_once_at_end(monkeypatch) -> None:
    """补数链成功：维护在链末尾显式触发一次；下载任务本身关闭回调维护。"""
    calls: list[str] = []
    seen: dict[str, object] = {}

    class _Task:
        def __init__(self, name: str) -> None:
            self.id = 1
            self.status = "done"
            self.message = name

    monkeypatch.setattr("mqt.data.auto_sync.current_task", lambda _db: {"status": "done"})
    monkeypatch.setattr("mqt.data.auto_sync.refresh_universe", lambda _db, market="A": {"total": 1})
    monkeypatch.setattr("mqt.data.auto_sync._constituents_due", lambda _db, _today: False)

    def fake_market(_db, **kw):
        seen["market_maintenance"] = kw.get("maintenance")
        return _Task("bars")

    def fake_valuation(_db, **kw):
        seen["valuation_maintenance"] = kw.get("maintenance")
        return _Task("valuation")

    monkeypatch.setattr("mqt.data.auto_sync.start_market_download", fake_market)
    monkeypatch.setattr("mqt.data.auto_sync.start_lhb_download", lambda _db, **kw: _Task("lhb"))
    monkeypatch.setattr("mqt.data.auto_sync.start_valuation_download", fake_valuation)
    monkeypatch.setattr("mqt.data.auto_sync._wait_task", lambda _db, task_id: _Task("t"))
    monkeypatch.setattr("mqt.data.auto_sync._max_lhb_date", lambda _db: date(2026, 9, 2))
    monkeypatch.setattr("mqt.data.auto_sync._today_sh", lambda: date(2026, 9, 13))
    monkeypatch.setattr("mqt.data.auto_sync.auto_maintenance_enabled", lambda: True)
    monkeypatch.setattr(
        "mqt.data.auto_sync._post_sync_maintenance",
        lambda: calls.append("maintenance") or {"ok": True},
    )

    result = run_auto_sync(object())
    assert result["ok"] is True
    assert result["maintenance"] == {"ok": True}
    assert calls == ["maintenance"]
    assert seen == {"market_maintenance": False, "valuation_maintenance": False}
