"""业务响应覆盖、历史报告兼容与约束验证（不访问真实仓库）。"""

import pandas as pd
import pytest
from pydantic import ValidationError

from mqt.api.app import app
from mqt.api.responses import TASK_RESULTS, ComboResult, PortfolioResult
from mqt.research.factor_combo import monthly_rebalance


def test_all_json_routes_have_explicit_response_models() -> None:
    for path, methods in app.openapi()["paths"].items():
        for verb, operation in methods.items():
            for status, response in operation.get("responses", {}).items():
                if not status.startswith("2") or status == "204":
                    continue
                schema = response.get("content", {}).get("application/json", {}).get("schema")
                if schema is not None:
                    assert "$ref" in schema or "anyOf" in schema, (path, verb, schema)


@pytest.mark.parametrize("periods", [1, 4])
def test_real_combo_and_legacy_nested_report(periods: int) -> None:
    rows = [
        {"date": date, "symbol": f"S{i}", "fwd_ret": i * 0.01, "mom": float(i)}
        for date in pd.date_range("2024-01-31", periods=periods, freq="ME")
        for i in range(6)
    ]
    raw = monthly_rebalance(pd.DataFrame(rows), ["mom"], {"mom": 1.0}, top_k=2)
    report = ComboResult.model_validate(raw)
    assert report.months == periods
    if periods == 1:
        assert report.metrics.annual_return is None
    legacy = {"out_of_sample": raw, "train_months": 12, "diagnostic": {"source": "historical"}}
    parsed = ComboResult.model_validate(legacy).model_dump(by_alias=True, exclude_unset=True)
    assert parsed["months"] == periods
    assert parsed["out_of_sample"]["equity"] == raw["equity"]
    assert parsed["diagnostic"] == legacy["diagnostic"]
    assert "months" not in legacy  # 校验不得修改存储中的输入。


def test_task_contract_rejects_malformed_output() -> None:
    with pytest.raises(ValidationError):
        TASK_RESULTS["cross_ic"].model_validate({"ranking": []})
    with pytest.raises(ValidationError):
        PortfolioResult.model_validate({"method": "equal", "weights": {"A": "bad"}, "frontier": []})


def test_polled_result_matches_task_kind() -> None:
    from mqt.api.responses import MiningTaskInfo

    task = {
        "id": 1,
        "kind": "ortho",
        "status": "done",
        "message": "",
        "started_at": None,
        "finished_at": None,
        "result": {"risk_keys": [], "missing_risk_keys": [], "report": []},
    }
    assert MiningTaskInfo.model_validate(task).result.report == []
    with pytest.raises(ValidationError):
        MiningTaskInfo.model_validate({**task, "kind": "cross_ic"})


def test_async_result_is_validated_before_storage(monkeypatch) -> None:
    from mqt.api.routes.mining_common import _spawn_task

    def run_now(store, *, body, **kwargs):
        body(None, None)
        return 123

    monkeypatch.setattr("mqt.tasks.run_async", run_now)
    assert (
        _spawn_task(
            None,
            "ortho",
            lambda _: {
                "risk_keys": [],
                "missing_risk_keys": [],
                "report": [],
            },
        )
        == 123
    )
    with pytest.raises(ValidationError):
        _spawn_task(None, "ortho", lambda _: {"report": []})


def test_impact_cost_knobs_are_part_of_the_http_contract() -> None:
    """三个组合回测端点都要能开关冲击，且成本能回到前端类型里。"""
    from mqt.api.routes.mining import ComboRequest
    from mqt.api.routes.mining_signals import RegimeComboRequest, TimingComboRequest
    from mqt.research.costs import IMPACT_K

    for model in (ComboRequest, RegimeComboRequest, TimingComboRequest):
        assert model.model_fields["account_size"].default == 1_000_000
        assert model.model_fields["impact_k"].default == IMPACT_K
        assert model(account_size=0.0).account_size == 0.0
    with pytest.raises(ValidationError):
        TimingComboRequest(account_size=-1.0)

    schemas = app.openapi()["components"]["schemas"]
    assert "cost" in schemas["ComboResultMonthly"]["properties"]
    assert "cost_model" in schemas["ComboResult"]["properties"]
