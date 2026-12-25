"""Final Code assertion evaluation and RuntimeSessionReport construction."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import datetime, timezone

from runtime.process_host import ProcessLaunchSpec
from runtime.inspection import ArtifactPayloadRef
from runtime.scenarios import (
    RuntimeAssertionOutcome,
    RuntimeAssertionSpec,
    RuntimeAssertionStatus,
    RuntimeScenarioResolutionContext,
    RuntimeScenarioSpec,
    RuntimeSessionReport,
    RuntimeSessionStatus,
    RuntimeSubjectRef,
    require_resolved_runtime_scenario,
)
from runtime.scenarios.store import RuntimeReportStore

from .final_code_execution import FinalCodeExecutionSnapshot

FINAL_CODE_ASSERTION_OWNER = "screph.codegen"
FINAL_CODE_ASSERTION_VERSION = "1.0"
FINAL_CODE_TERMINAL_STATE_ASSERTION = "process.terminal_state"
FINAL_CODE_EXIT_CODE_ASSERTION = "process.exit_code"
FINAL_CODE_STDOUT_CONTAINS_ASSERTION = "process.stdout_contains"
FINAL_CODE_STDERR_NOT_CONTAINS_ASSERTION = "process.stderr_not_contains"
FINAL_CODE_DURATION_ASSERTION = "process.duration_ms"


class FinalCodeAssertionError(ValueError):
    """A Final Code assertion is unsupported or ambiguous."""


class FinalCodeReportPublisher:
    """Evaluate and durably publish one report for each terminal generation."""

    def __init__(
        self,
        report_store: RuntimeReportStore,
        *,
        scenario_id: str | None = None,
        assertions: Sequence[RuntimeAssertionSpec] = (),
    ) -> None:
        if not isinstance(report_store, RuntimeReportStore):
            raise TypeError("report_store must be a RuntimeReportStore")
        specs = tuple(assertions)
        if any(not isinstance(item, RuntimeAssertionSpec) for item in specs):
            raise TypeError("assertions must contain RuntimeAssertionSpec values")
        normalized_scenario = str(scenario_id or "").strip()
        if specs and not normalized_scenario:
            raise FinalCodeAssertionError(
                "scenario_id is required when Final Code assertions are configured"
            )
        if normalized_scenario and not specs:
            raise FinalCodeAssertionError(
                "scenario_id requires at least one Final Code assertion"
            )
        self._report_store = report_store
        self._scenario_id = normalized_scenario or None
        self._assertions = specs

    @classmethod
    def for_scenario(
        cls,
        report_store: RuntimeReportStore,
        *,
        scenario: RuntimeScenarioSpec,
        launch_spec: ProcessLaunchSpec,
        project_id: str,
        project_revision: str,
    ) -> "FinalCodeReportPublisher":
        require_resolved_runtime_scenario(
            scenario,
            final_code_scenario_resolution_context(
                launch_spec=launch_spec,
                project_id=project_id,
                project_revision=project_revision,
            ),
        )
        return cls(
            report_store,
            scenario_id=scenario.scenario_id,
            assertions=scenario.assertions,
        )

    @property
    def assertions(self) -> tuple[RuntimeAssertionSpec, ...]:
        return self._assertions

    @property
    def scenario_id(self) -> str | None:
        return self._scenario_id

    def publish(
        self,
        *,
        session_id: str,
        launch_spec: ProcessLaunchSpec,
        snapshot: FinalCodeExecutionSnapshot,
    ) -> tuple[RuntimeSessionReport, ArtifactPayloadRef]:
        report = build_final_code_session_report(
            session_id=session_id,
            launch_spec=launch_spec,
            snapshot=snapshot,
            scenario_id=self._scenario_id,
            assertions=self._assertions,
        )
        return report, self._report_store.publish(report)


def final_code_report_projection(
    report: RuntimeSessionReport,
) -> dict[str, object]:
    """Return the bounded inline projection used by Runtime UI and Problems."""

    if not isinstance(report, RuntimeSessionReport):
        raise TypeError("report must be a RuntimeSessionReport")
    outcomes = [
        {
            "assertion_id": outcome.assertion_id,
            "status": outcome.status.value,
            "reason": outcome.reason,
            "diagnostics": dict(outcome.diagnostics),
        }
        for outcome in report.assertion_outcomes
    ]
    issues = [
        {
            "severity": "error",
            "code": outcome.assertion_id,
            "message": outcome.reason,
        }
        for outcome in report.assertion_outcomes
        if outcome.status in {
            RuntimeAssertionStatus.FAILED,
            RuntimeAssertionStatus.ERROR,
        }
    ]
    return {
        "report_id": report.report_id,
        "session_id": report.session_id,
        "scenario_id": report.scenario_id or "",
        "status": report.status.value,
        "assertion_outcomes": outcomes,
        "issues": issues,
    }


def evaluate_final_code_assertions(
    assertions: Sequence[RuntimeAssertionSpec],
    snapshot: FinalCodeExecutionSnapshot,
) -> tuple[RuntimeAssertionOutcome, ...]:
    if not isinstance(snapshot, FinalCodeExecutionSnapshot):
        raise TypeError("snapshot must be a FinalCodeExecutionSnapshot")
    specs = tuple(assertions)
    if any(not isinstance(item, RuntimeAssertionSpec) for item in specs):
        raise TypeError("assertions must contain RuntimeAssertionSpec values")
    if len({item.assertion_id for item in specs}) != len(specs):
        raise FinalCodeAssertionError("assertions contain duplicate assertion_id")
    return tuple(_evaluate(item, snapshot) for item in specs)


def build_final_code_session_report(
    *,
    session_id: str,
    launch_spec: ProcessLaunchSpec,
    snapshot: FinalCodeExecutionSnapshot,
    scenario_id: str | None = None,
    assertions: Sequence[RuntimeAssertionSpec] = (),
) -> RuntimeSessionReport:
    normalized_session = str(session_id or "").strip()
    if not normalized_session:
        raise ValueError("session_id must not be empty")
    if not isinstance(launch_spec, ProcessLaunchSpec):
        raise TypeError("launch_spec must be a ProcessLaunchSpec")
    specs = tuple(assertions)
    if specs and not str(scenario_id or "").strip():
        raise FinalCodeAssertionError(
            "scenario_id is required when Final Code assertions are configured"
        )
    outcomes = evaluate_final_code_assertions(specs, snapshot)
    receipt = snapshot.receipt
    now = datetime.now(timezone.utc)
    started_at = receipt.started_at if receipt is not None else now
    finished_at = receipt.completed_at if receipt is not None else now
    if receipt is None:
        status = RuntimeSessionStatus.ERROR
    elif not specs and receipt.state.value == "cancelled":
        status = RuntimeSessionStatus.CANCELLED
    elif not specs and receipt.state.value != "completed":
        status = RuntimeSessionStatus.ERROR
    elif not specs:
        status = RuntimeSessionStatus.PREVIEW_ONLY
    elif all(
        outcome.status is RuntimeAssertionStatus.PASSED
        for outcome in outcomes
    ):
        status = RuntimeSessionStatus.PASSED
    else:
        status = RuntimeSessionStatus.FAILED
    identity_material = (
        f"{normalized_session}\0{snapshot.run_generation}\0"
        f"{launch_spec.subject.digest}\0{finished_at.isoformat()}"
    )
    report_id = "final-code-report:" + hashlib.sha256(
        identity_material.encode("utf-8")
    ).hexdigest()
    receipt_document = receipt.to_document() if receipt is not None else {}
    return RuntimeSessionReport(
        report_id=report_id,
        session_id=normalized_session,
        target_id="screph.codegen.final_code",
        target_provider_id=FINAL_CODE_ASSERTION_OWNER,
        target_version="1.0",
        status=status,
        started_at=started_at,
        finished_at=finished_at,
        scenario_id=(str(scenario_id).strip() if scenario_id is not None else None),
        subject_refs=(
            final_code_scenario_subject(launch_spec),
        ),
        assertion_outcomes=outcomes,
        diagnostics={
            "process_state": snapshot.state,
            "process_error": snapshot.error,
            "process_receipt": receipt_document,
            "stdout": snapshot.stdout.to_document(),
            "stderr": snapshot.stderr.to_document(),
            "protocol_event_count": snapshot.protocol_event_count,
            "run_generation": snapshot.run_generation,
        },
    )


def build_final_code_scenario(
    *,
    scenario_id: str,
    project_id: str,
    project_revision: str,
    launch_spec: ProcessLaunchSpec,
    assertions: Sequence[RuntimeAssertionSpec],
) -> RuntimeScenarioSpec:
    """Author an exact process-only scenario for one generated code revision."""

    specs = tuple(assertions)
    if not specs:
        raise FinalCodeAssertionError(
            "Final Code Scenario Test requires at least one assertion"
        )
    context = final_code_scenario_resolution_context(
        launch_spec=launch_spec,
        project_id=project_id,
        project_revision=project_revision,
    )
    return RuntimeScenarioSpec(
        scenario_id=scenario_id,
        project_id=context.project_id,
        project_revision=context.project_revision,
        target_id="screph.codegen.final_code",
        target_provider_id=FINAL_CODE_ASSERTION_OWNER,
        target_version="1.0",
        source=None,
        subjects=context.subjects,
        assertions=specs,
        configuration=context.configuration,
        runtime_profile=context.runtime_profile,
        safety_policy={
            "actuation": False,
            "process_tree_containment": True,
        },
        evidence_policy={
            "terminal_receipt": True,
            "bounded_stream_tails": True,
        },
        retention_policy={"report": "project"},
    )


def final_code_scenario_resolution_context(
    *,
    launch_spec: ProcessLaunchSpec,
    project_id: str,
    project_revision: str,
) -> RuntimeScenarioResolutionContext:
    if not isinstance(launch_spec, ProcessLaunchSpec):
        raise TypeError("launch_spec must be a ProcessLaunchSpec")
    return RuntimeScenarioResolutionContext(
        project_id=project_id,
        project_revision=project_revision,
        target_id="screph.codegen.final_code",
        target_provider_id=FINAL_CODE_ASSERTION_OWNER,
        target_version="1.0",
        source=None,
        subjects=(final_code_scenario_subject(launch_spec),),
        configuration={
            "timeout_seconds": launch_spec.timeout_seconds,
            "stop_grace_seconds": launch_spec.stop_grace_seconds,
            "stdout_limit_bytes": launch_spec.stdout_limit_bytes,
            "stderr_limit_bytes": launch_spec.stderr_limit_bytes,
            "protocol_line_limit_bytes": launch_spec.protocol_line_limit_bytes,
        },
        runtime_profile={
            "executable": launch_spec.executable,
            "argv": launch_spec.argv,
            "cwd": launch_spec.cwd,
            "protocol_mode": launch_spec.protocol_mode.value,
            "process_contract_version": launch_spec.contract_version,
            "inherited_environment": launch_spec.inherited_environment,
            "explicit_environment_keys": tuple(sorted(launch_spec.environment)),
        },
    )


def final_code_scenario_subject(
    launch_spec: ProcessLaunchSpec,
) -> RuntimeSubjectRef:
    if not isinstance(launch_spec, ProcessLaunchSpec):
        raise TypeError("launch_spec must be a ProcessLaunchSpec")
    return RuntimeSubjectRef(
        subject_kind="final_code",
        owner_id=FINAL_CODE_ASSERTION_OWNER,
        subject_id=launch_spec.subject.subject_id,
        revision=launch_spec.subject.subject_revision,
        digest=launch_spec.subject.digest,
        schema_version=launch_spec.contract_version,
        metadata={
            "file_path": launch_spec.subject.file_path,
            "media_type": launch_spec.subject.media_type,
            "executable": launch_spec.executable,
            "argv": launch_spec.argv,
            "cwd": launch_spec.cwd,
        },
    )


def _evaluate(
    spec: RuntimeAssertionSpec,
    snapshot: FinalCodeExecutionSnapshot,
) -> RuntimeAssertionOutcome:
    if spec.owner_id != FINAL_CODE_ASSERTION_OWNER:
        raise FinalCodeAssertionError(
            f"Final Code cannot evaluate owner {spec.owner_id}"
        )
    if spec.version != FINAL_CODE_ASSERTION_VERSION:
        raise FinalCodeAssertionError(
            f"Unsupported Final Code assertion version: {spec.version}"
        )
    if spec.channel_id is not None or spec.scope:
        raise FinalCodeAssertionError(
            "Final Code process assertions do not accept channel_id or scope"
        )
    receipt = snapshot.receipt
    if receipt is None:
        return RuntimeAssertionOutcome(
            assertion_id=spec.assertion_id,
            owner_id=spec.owner_id,
            status=RuntimeAssertionStatus.ERROR,
            reason="Final Code has no terminal process receipt",
            diagnostics={"process_state": snapshot.state, "error": snapshot.error},
        )
    assertion_type = spec.assertion_type
    expected = dict(spec.expected)
    if assertion_type == FINAL_CODE_TERMINAL_STATE_ASSERTION:
        _require_exact_keys(expected, {"state"}, assertion_type)
        wanted = _required_string(expected["state"], "expected.state")
        actual = receipt.state.value
        passed = actual == wanted
        diagnostics = {"expected": wanted, "actual": actual}
    elif assertion_type == FINAL_CODE_EXIT_CODE_ASSERTION:
        _require_exact_keys(expected, {"equals"}, assertion_type)
        wanted = _required_int(expected["equals"], "expected.equals")
        actual = receipt.exit_code
        passed = actual == wanted
        diagnostics = {"expected": wanted, "actual": actual}
    elif assertion_type == FINAL_CODE_STDOUT_CONTAINS_ASSERTION:
        _require_exact_keys(expected, {"text"}, assertion_type)
        wanted = _required_string(expected["text"], "expected.text")
        passed = wanted in receipt.stdout_tail
        diagnostics = {"expected_text": wanted, "matched": passed}
    elif assertion_type == FINAL_CODE_STDERR_NOT_CONTAINS_ASSERTION:
        _require_exact_keys(expected, {"text"}, assertion_type)
        wanted = _required_string(expected["text"], "expected.text")
        passed = wanted not in receipt.stderr_tail
        diagnostics = {"forbidden_text": wanted, "matched": not passed}
    elif assertion_type == FINAL_CODE_DURATION_ASSERTION:
        _require_exact_keys(expected, {"max"}, assertion_type)
        wanted = _required_int(expected["max"], "expected.max", minimum=0)
        actual = receipt.duration_ms
        passed = actual <= wanted
        diagnostics = {"maximum": wanted, "actual": actual}
    else:
        raise FinalCodeAssertionError(
            f"Unsupported Final Code assertion type: {assertion_type}"
        )
    return RuntimeAssertionOutcome(
        assertion_id=spec.assertion_id,
        owner_id=spec.owner_id,
        status=(
            RuntimeAssertionStatus.PASSED
            if passed
            else RuntimeAssertionStatus.FAILED
        ),
        reason=(
            f"{assertion_type} passed"
            if passed
            else f"{assertion_type} failed"
        ),
        diagnostics=diagnostics,
    )


def _require_exact_keys(
    value: dict[str, object],
    expected: set[str],
    assertion_type: str,
) -> None:
    if set(value) != expected:
        raise FinalCodeAssertionError(
            f"{assertion_type} expected keys must be {sorted(expected)}"
        )


def _required_string(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value:
        raise FinalCodeAssertionError(f"{field_name} must be a non-empty string")
    return value


def _required_int(
    value: object,
    field_name: str,
    *,
    minimum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise FinalCodeAssertionError(f"{field_name} must be an integer")
    if minimum is not None and value < minimum:
        raise FinalCodeAssertionError(f"{field_name} must be at least {minimum}")
    return value


__all__ = [
    "FINAL_CODE_ASSERTION_OWNER",
    "FINAL_CODE_ASSERTION_VERSION",
    "FINAL_CODE_DURATION_ASSERTION",
    "FINAL_CODE_EXIT_CODE_ASSERTION",
    "FINAL_CODE_STDERR_NOT_CONTAINS_ASSERTION",
    "FINAL_CODE_STDOUT_CONTAINS_ASSERTION",
    "FINAL_CODE_TERMINAL_STATE_ASSERTION",
    "FinalCodeAssertionError",
    "FinalCodeReportPublisher",
    "build_final_code_scenario",
    "build_final_code_session_report",
    "evaluate_final_code_assertions",
    "final_code_scenario_resolution_context",
    "final_code_scenario_subject",
    "final_code_report_projection",
]
