from __future__ import annotations

import json

import numpy as np
import pytest

from screen_selector.cv.industrial.domain.actions import (
    IndustrialAction,
    IndustrialActionStep,
)
from screen_selector.cv.industrial.domain.inputs import IndustrialInputBundle
from screen_selector.cv.industrial.domain.plans import IndustrialCvPlan
from screen_selector.cv.industrial.run_service import (
    IndustrialRunRequest,
    IndustrialStoreConfig,
    execute_industrial_plan,
    execute_industrial_run_request,
    load_latest_industrial_run,
)


def _plan() -> IndustrialCvPlan:
    return IndustrialCvPlan(
        plan_id="service-plan",
        actions=(
            IndustrialAction(
                action_id="inspect",
                action_type="inspect",
                source_ref="frame",
                steps=(
                    IndustrialActionStep(
                        id="threshold",
                        step_type="threshold_mask",
                        params={"method": "fixed", "threshold": 1},
                    ),
                    IndustrialActionStep(id="emit", step_type="emit_result"),
                ),
            ),
        ),
    )


def _inputs() -> IndustrialInputBundle:
    return IndustrialInputBundle.from_frames(
        {"frame": np.zeros((12, 16, 3), dtype=np.uint8)}
    )


def test_store_config_rejects_missing_values(tmp_path) -> None:
    with pytest.raises(ValueError, match="root"):
        IndustrialStoreConfig.create("", "session")
    with pytest.raises(ValueError, match="session_id"):
        IndustrialStoreConfig.create(tmp_path, "")


def test_execute_without_store_returns_typed_runtime_result() -> None:
    execution = execute_industrial_plan(
        _plan(),
        _inputs(),
        run_id="service-run",
    )

    assert execution.result.run.run_id == "service-run"
    assert execution.run_payload["run_id"] == "service-run"
    assert execution.store_root is None
    assert execution.stored_run is None


def test_typed_run_request_validates_identity_and_input_bundle() -> None:
    with pytest.raises(ValueError, match="run_id"):
        IndustrialRunRequest(plan=_plan(), inputs=_inputs(), run_id="")
    with pytest.raises(TypeError, match="IndustrialInputBundle"):
        IndustrialRunRequest(plan=_plan(), inputs=object(), run_id="run")  # type: ignore[arg-type]


def test_execute_typed_run_request() -> None:
    execution = execute_industrial_run_request(
        IndustrialRunRequest(
            plan=_plan(),
            inputs=_inputs(),
            run_id="typed-service-run",
        )
    )

    assert execution.run_payload["run_id"] == "typed-service-run"


def test_execute_and_load_latest_round_trip(tmp_path) -> None:
    config = IndustrialStoreConfig.create(tmp_path / "industrial", "session")
    execution = execute_industrial_plan(
        _plan(),
        _inputs(),
        run_id="stored-service-run",
        store_config=config,
    )

    loaded = load_latest_industrial_run(config)

    assert execution.stored_run is not None
    assert loaded.run["run_id"] == "stored-service-run"
    assert loaded.plan["plan_id"] == "service-plan"
    assert loaded.stored_run["markup_refs_ref"]


def test_load_latest_rejects_corrupt_run_payload(tmp_path) -> None:
    config = IndustrialStoreConfig.create(tmp_path / "industrial", "session")
    execution = execute_industrial_plan(
        _plan(),
        _inputs(),
        run_id="corrupt-service-run",
        store_config=config,
    )
    assert execution.stored_run is not None
    run_path = execution.store_root / execution.stored_run["run_ref"]
    run_path.write_text(json.dumps({"schema_version": "broken"}), encoding="utf-8")

    with pytest.raises(ValueError, match="unsupported schema_version"):
        load_latest_industrial_run(config)
