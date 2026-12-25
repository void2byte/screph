import pytest

from screen_selector.cv.ground_robotics.domain import (
    GroundRobotCvPlan,
    GroundRoboticsCvRun,
    GroundRoboticsExecutionBackend,
    GroundRoboticsExecutionRequest,
    GroundRoboticsExecutionResult,
)


class _ExecutionBackend:
    def preflight(self, request: GroundRoboticsExecutionRequest):
        return {"status": "ready", "plan_id": request.plan.plan_id}

    def execute(self, request: GroundRoboticsExecutionRequest):
        return GroundRoboticsExecutionResult(
            run=GroundRoboticsCvRun(
                run_id="run_contract",
                plan_id=request.plan.plan_id,
                source_id=request.source_id,
                source_bundle_ref=request.sensor_bundle_ref,
            ),
            artifacts={"trace": "runs/run_contract/trace.json"},
        )


def _plan() -> GroundRobotCvPlan:
    return GroundRobotCvPlan.from_dict(
        {
            "schema_version": "ground-robot-cv-plan.v1",
            "cv_mode": "ground_robotics",
            "plan_id": "plan_contract",
            "sensor_bundle_ref": "sources/source_a/sensor_bundle.json",
            "actions": [],
        }
    )


def test_ground_robotics_execution_contract_accepts_backend():
    backend = _ExecutionBackend()
    request = GroundRoboticsExecutionRequest(
        plan=_plan(),
        sensor_bundle_ref="sources/source_a/sensor_bundle.json",
        source_id="source_a",
    )

    assert isinstance(backend, GroundRoboticsExecutionBackend)
    assert backend.preflight(request)["status"] == "ready"
    result = backend.execute(request)
    assert result.run.run_id == "run_contract"
    assert result.artifacts == {"trace": "runs/run_contract/trace.json"}


def test_ground_robotics_execution_request_requires_typed_plan():
    with pytest.raises(TypeError, match="plan must be typed"):
        GroundRoboticsExecutionRequest(
            plan={"plan_id": "bad"},
            sensor_bundle_ref="sources/source_a/sensor_bundle.json",
            source_id="source_a",
        )


def test_ground_robotics_execution_request_requires_sensor_ref():
    with pytest.raises(ValueError, match="sensor_bundle_ref"):
        GroundRoboticsExecutionRequest(
            plan=_plan(),
            sensor_bundle_ref="",
            source_id="source_a",
        )
