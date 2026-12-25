from __future__ import annotations

import sys
from pathlib import Path

import pytest

from ide_interaction.codegen.final_code_execution import FinalCodeExecutionService
from ide_interaction.codegen.final_code_reporting import (
    FINAL_CODE_ASSERTION_OWNER,
    FINAL_CODE_ASSERTION_VERSION,
    FINAL_CODE_DURATION_ASSERTION,
    FINAL_CODE_EXIT_CODE_ASSERTION,
    FINAL_CODE_STDERR_NOT_CONTAINS_ASSERTION,
    FINAL_CODE_STDOUT_CONTAINS_ASSERTION,
    FINAL_CODE_TERMINAL_STATE_ASSERTION,
    FinalCodeAssertionError,
    FinalCodeReportPublisher,
    build_final_code_scenario,
    build_final_code_session_report,
)
from ide_interaction.codegen.runtime_launch import (
    build_python_final_code_launch_spec,
)
from project_core import ArtifactStore
from runtime.scenarios import (
    RuntimeAssertionSpec,
    RuntimeAssertionStatus,
    RuntimeSessionStatus,
    RuntimeScenarioUnresolvedError,
)
from runtime.scenarios.store import RuntimeReportStore, RuntimeScenarioStore


def _spec(path: Path):
    return build_python_final_code_launch_spec(
        path,
        python_command=(sys.executable, "-I"),
        environment_source={},
    )


def _assertion(assertion_id: str, assertion_type: str, expected):
    return RuntimeAssertionSpec(
        assertion_id=assertion_id,
        owner_id=FINAL_CODE_ASSERTION_OWNER,
        assertion_type=assertion_type,
        version=FINAL_CODE_ASSERTION_VERSION,
        expected=expected,
    )


def test_final_code_assertions_publish_exact_durable_report(tmp_path):
    script = tmp_path / "reported.py"
    script.write_text("print('reported-value', flush=True)\n", encoding="utf-8")
    spec = _spec(script)
    service = FinalCodeExecutionService(spec)
    service.start()
    snapshot = service.wait_terminal(timeout=10)
    assertions = (
        _assertion("terminal", FINAL_CODE_TERMINAL_STATE_ASSERTION, {"state": "completed"}),
        _assertion("exit", FINAL_CODE_EXIT_CODE_ASSERTION, {"equals": 0}),
        _assertion("stdout", FINAL_CODE_STDOUT_CONTAINS_ASSERTION, {"text": "reported-value"}),
        _assertion("stderr", FINAL_CODE_STDERR_NOT_CONTAINS_ASSERTION, {"text": "Traceback"}),
        _assertion("duration", FINAL_CODE_DURATION_ASSERTION, {"max": 10_000}),
    )

    report = build_final_code_session_report(
        session_id="session:report",
        launch_spec=spec,
        snapshot=snapshot,
        scenario_id="scenario:reported",
        assertions=assertions,
    )
    store = RuntimeReportStore(ArtifactStore(tmp_path / "artifacts"))
    ref = store.publish(report)
    document = store.load_document(ref)

    assert report.status is RuntimeSessionStatus.PASSED
    assert all(
        outcome.status is RuntimeAssertionStatus.PASSED
        for outcome in report.assertion_outcomes
    )
    assert document["report_id"] == report.report_id
    assert document["status"] == "passed"
    assert document["subject_refs"][0]["digest"] == spec.subject.digest
    assert document["diagnostics"]["process_receipt"]["state"] == "completed"
    assert ref.digest.startswith("sha256:")
    assert ref.artifact_id.startswith("runtime/reports/")
    service.close()


def test_final_code_failed_assertion_is_failed_report(tmp_path):
    script = tmp_path / "failed_assertion.py"
    script.write_text("print('actual')\n", encoding="utf-8")
    spec = _spec(script)
    service = FinalCodeExecutionService(spec)
    service.start()
    snapshot = service.wait_terminal(timeout=10)

    report = build_final_code_session_report(
        session_id="session:failed",
        launch_spec=spec,
        snapshot=snapshot,
        scenario_id="scenario:failed",
        assertions=(
            _assertion(
                "stdout",
                FINAL_CODE_STDOUT_CONTAINS_ASSERTION,
                {"text": "missing"},
            ),
        ),
    )

    assert report.status is RuntimeSessionStatus.FAILED
    assert report.assertion_outcomes[0].status is RuntimeAssertionStatus.FAILED
    assert report.assertion_outcomes[0].diagnostics["matched"] is False
    service.close()


def test_final_code_launch_failure_produces_error_report(tmp_path):
    script = tmp_path / "not_started.py"
    script.write_text("print('never')\n", encoding="utf-8")
    spec = _spec(script)

    class BrokenHost:
        def start(self, *args, **kwargs):
            raise OSError("creation failed")

    service = FinalCodeExecutionService(spec, process_host=BrokenHost())
    service.start()
    snapshot = service.wait_terminal(timeout=5)

    report = build_final_code_session_report(
        session_id="session:error",
        launch_spec=spec,
        snapshot=snapshot,
        scenario_id="scenario:error",
        assertions=(
            _assertion("exit", FINAL_CODE_EXIT_CODE_ASSERTION, {"equals": 0}),
        ),
    )

    assert report.status is RuntimeSessionStatus.ERROR
    assert report.assertion_outcomes[0].status is RuntimeAssertionStatus.ERROR
    assert "no terminal process receipt" in report.assertion_outcomes[0].reason
    service.close()


def test_final_code_preview_launch_failure_is_error_not_preview(tmp_path):
    script = tmp_path / "preview_not_started.py"
    script.write_text("print('never')\n", encoding="utf-8")
    spec = _spec(script)

    class BrokenHost:
        def start(self, *args, **kwargs):
            raise OSError("preview creation failed")

    service = FinalCodeExecutionService(spec, process_host=BrokenHost())
    service.start()
    snapshot = service.wait_terminal(timeout=5)
    report = build_final_code_session_report(
        session_id="session:preview-error",
        launch_spec=spec,
        snapshot=snapshot,
    )

    assert report.status is RuntimeSessionStatus.ERROR
    assert report.assertion_outcomes == ()
    service.close()


def test_final_code_report_publisher_rejects_scenario_without_assertions(tmp_path):
    store = RuntimeReportStore(ArtifactStore(tmp_path / "artifacts"))

    with pytest.raises(FinalCodeAssertionError, match="requires at least one"):
        FinalCodeReportPublisher(store, scenario_id="scenario:ambiguous")


def test_stored_final_code_scenario_reopens_and_publishes_passed_report(tmp_path):
    script = tmp_path / "stored_scenario.py"
    script.write_text("print('stored-output')\n", encoding="utf-8")
    spec = _spec(script)
    assertion = _assertion(
        "stdout.stored",
        FINAL_CODE_STDOUT_CONTAINS_ASSERTION,
        {"text": "stored-output"},
    )
    artifact_root = tmp_path / "artifacts"
    artifacts = ArtifactStore(artifact_root)
    scenario_store = RuntimeScenarioStore(artifacts)
    scenario_ref = scenario_store.publish(
        build_final_code_scenario(
            scenario_id="scenario:stored-final-code",
            project_id="project:stored",
            project_revision="12",
            launch_spec=spec,
            assertions=(assertion,),
        )
    )

    reopened_artifacts = ArtifactStore(artifact_root)
    reopened_scenario = RuntimeScenarioStore(reopened_artifacts).load(
        scenario_ref
    )
    publisher = FinalCodeReportPublisher.for_scenario(
        RuntimeReportStore(reopened_artifacts),
        scenario=reopened_scenario,
        launch_spec=spec,
        project_id="project:stored",
        project_revision="12",
    )
    service = FinalCodeExecutionService(spec)
    service.start()
    snapshot = service.wait_terminal(timeout=10)
    report, report_ref = publisher.publish(
        session_id="session:stored-scenario",
        launch_spec=spec,
        snapshot=snapshot,
    )
    document = RuntimeReportStore(reopened_artifacts).load_document(report_ref)

    assert report.status is RuntimeSessionStatus.PASSED
    assert report.scenario_id == "scenario:stored-final-code"
    assert document["assertion_outcomes"][0]["status"] == "passed"
    service.close()


def test_stored_final_code_scenario_rejects_changed_code_revision(tmp_path):
    script = tmp_path / "stale_scenario.py"
    script.write_text("print('revision-one')\n", encoding="utf-8")
    original_spec = _spec(script)
    scenario = build_final_code_scenario(
        scenario_id="scenario:stale-final-code",
        project_id="project:stored",
        project_revision="12",
        launch_spec=original_spec,
        assertions=(
            _assertion("exit", FINAL_CODE_EXIT_CODE_ASSERTION, {"equals": 0}),
        ),
    )
    script.write_text("print('revision-two')\n", encoding="utf-8")
    changed_spec = _spec(script)

    with pytest.raises(
        RuntimeScenarioUnresolvedError,
        match="subject_revision_mismatch",
    ):
        FinalCodeReportPublisher.for_scenario(
            RuntimeReportStore(ArtifactStore(tmp_path / "artifacts")),
            scenario=scenario,
            launch_spec=changed_spec,
            project_id="project:stored",
            project_revision="12",
        )


def test_final_code_assertion_contract_rejects_ambiguous_expected_shape(tmp_path):
    script = tmp_path / "strict.py"
    script.write_text("print('ok')\n", encoding="utf-8")
    spec = _spec(script)
    service = FinalCodeExecutionService(spec)
    service.start()
    snapshot = service.wait_terminal(timeout=10)

    with pytest.raises(FinalCodeAssertionError, match="expected keys"):
        build_final_code_session_report(
            session_id="session:strict",
            launch_spec=spec,
            snapshot=snapshot,
            scenario_id="scenario:strict",
            assertions=(
                _assertion(
                    "exit",
                    FINAL_CODE_EXIT_CODE_ASSERTION,
                    {"equals": 0, "fallback": 1},
                ),
            ),
        )
    service.close()
