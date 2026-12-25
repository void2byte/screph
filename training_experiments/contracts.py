"""Immutable experiment and bounded run protocol wire contracts."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from project_core.serialization import CanonicalJsonError, canonical_json_bytes
from schemas.contract_validation import contract_schema_errors

EXPERIMENT_SPEC_SCHEMA_RESOURCE = "screph-experiment-spec-1.0.0.schema.json"
RUN_COMMAND_SCHEMA_RESOURCE = "screph-experiment-run-command-1.0.0.schema.json"
RUN_EVENT_SCHEMA_RESOURCE = "screph-experiment-run-event-2.0.0.schema.json"

MAX_RUN_COMMAND_BYTES = 64 * 1024
MAX_RUN_EVENT_BYTES = 256 * 1024


class TrainingContractError(ValueError):
    """An experiment or run-protocol value violates its current exact contract."""


def _wire_errors(
    schema_resource: str,
    payload: Mapping[str, Any],
    *,
    max_bytes: int | None = None,
) -> tuple[str, ...]:
    if not isinstance(payload, Mapping):
        return ("$: payload must be an object",)
    try:
        encoded = canonical_json_bytes(dict(payload))
    except (CanonicalJsonError, TypeError, ValueError) as exc:
        return (f"$: not Screph Canonical JSON V1: {exc}",)
    if max_bytes is not None and len(encoded) > max_bytes:
        return (f"$: canonical payload exceeds {max_bytes} bytes",)
    return contract_schema_errors(schema_resource, payload)


def experiment_spec_errors(payload: Mapping[str, Any]) -> tuple[str, ...]:
    wire_errors = _wire_errors(EXPERIMENT_SPEC_SCHEMA_RESOURCE, payload)
    if wire_errors:
        return wire_errors
    errors: list[str] = []
    recipe = payload["recipe"]
    epochs = int(recipe["epochs"])
    if int(recipe["patience_epochs"]) > epochs:
        errors.append("$.recipe.patience_epochs: cannot exceed epochs")
    if int(recipe["checkpoint_interval_epochs"]) > epochs:
        errors.append("$.recipe.checkpoint_interval_epochs: cannot exceed epochs")
    if int(recipe["evaluation_interval_epochs"]) > epochs:
        errors.append("$.recipe.evaluation_interval_epochs: cannot exceed epochs")
    export_variants = tuple(payload["output_policy"]["export_variants"])
    if not export_variants:
        errors.append("$.output_policy.export_variants: at least one explicit format is required")
    elif export_variants != tuple(sorted(export_variants)):
        errors.append("$.output_policy.export_variants: formats must be sorted")

    evidence_bindings = (
        (
            payload["base_model"]["license_evidence"]["architecture"],
            "model_architecture",
            payload["base_model"]["model_ref"],
            payload["base_model"]["model_revision"],
            "$.base_model.license_evidence.architecture",
        ),
        (
            payload["base_model"]["license_evidence"]["weights"],
            "model_weights",
            payload["base_model"]["model_ref"],
            payload["base_model"]["model_revision"],
            "$.base_model.license_evidence.weights",
        ),
        (
            payload["backend"]["license_evidence"]["backend_code"],
            "backend_code",
            payload["backend"]["backend_ref"],
            payload["backend"]["backend_version"],
            "$.backend.license_evidence.backend_code",
        ),
        (
            payload["backend"]["license_evidence"]["runtime_distribution"],
            "runtime_distribution",
            payload["backend"]["runtime_profile_ref"],
            payload["backend"]["runtime_profile_digest"],
            "$.backend.license_evidence.runtime_distribution",
        ),
    )
    for evidence, kind, subject_ref, subject_revision, path in evidence_bindings:
        if evidence["subject_kind"] != kind:
            errors.append(f"{path}.subject_kind: does not match bound component")
        if evidence["subject_ref"] != subject_ref:
            errors.append(f"{path}.subject_ref: does not match bound component")
        if evidence["subject_revision"] != subject_revision:
            errors.append(f"{path}.subject_revision: does not match bound component")
        scopes = tuple(evidence["scopes"])
        if scopes != tuple(sorted(scopes)):
            errors.append(f"{path}.scopes: entries must be sorted")
    if payload["effective_output_disposition"]["decision"] == "unresolved_blocked":
        errors.append(
            "$.effective_output_disposition.decision: unresolved disposition cannot authorize a run"
        )
    return tuple(errors)


def run_command_errors(payload: Mapping[str, Any]) -> tuple[str, ...]:
    return _wire_errors(
        RUN_COMMAND_SCHEMA_RESOURCE,
        payload,
        max_bytes=MAX_RUN_COMMAND_BYTES,
    )


def run_event_errors(payload: Mapping[str, Any]) -> tuple[str, ...]:
    wire_errors = _wire_errors(
        RUN_EVENT_SCHEMA_RESOURCE,
        payload,
        max_bytes=MAX_RUN_EVENT_BYTES,
    )
    if wire_errors:
        return wire_errors
    errors: list[str] = []
    event_type = payload["event_type"]
    event_payload = payload["payload"]
    if event_type == "attempt_started":
        # Import after package initialization; the store uses this validator.
        from .run_control.contracts import ProcessIdentity
        from screph_process.linux_process_identity import LinuxProcessBirthError

        document = event_payload["process_identity"]
        try:
            identity = ProcessIdentity.from_document({
                key: document[key]
                for key in ("platform", "birth", "launch_nonce", "attempt_id")
            })
        except (ValueError, TypeError, LinuxProcessBirthError) as error:
            errors.append(f"$.payload.process_identity: {error}")
        else:
            if identity.attempt_id != payload["attempt_id"]:
                errors.append("$.payload.process_identity.attempt_id: does not match event attempt")
    if event_type == "phase_changed":
        previous = event_payload["previous_phase"]
        if previous is not None and previous == event_payload["current_phase"]:
            errors.append("$.payload.current_phase: phase transition must change phase")
    if event_type == "progress_reported":
        total = event_payload["total_units"]
        if total is not None and int(event_payload["completed_units"]) > int(total):
            errors.append("$.payload.completed_units: cannot exceed total_units")
    return tuple(errors)


def _require_valid(
    payload: Mapping[str, Any],
    validator: Callable[[Mapping[str, Any]], Sequence[str]],
    noun: str,
) -> None:
    errors = validator(payload)
    if errors:
        raise TrainingContractError(f"Invalid {noun}: " + "; ".join(errors))


def require_valid_experiment_spec(payload: Mapping[str, Any]) -> None:
    _require_valid(payload, experiment_spec_errors, "experiment spec")


def require_valid_run_command(payload: Mapping[str, Any]) -> None:
    _require_valid(payload, run_command_errors, "run command")


def require_valid_run_event(payload: Mapping[str, Any]) -> None:
    _require_valid(payload, run_event_errors, "run event")


__all__ = [
    "EXPERIMENT_SPEC_SCHEMA_RESOURCE",
    "MAX_RUN_COMMAND_BYTES",
    "MAX_RUN_EVENT_BYTES",
    "RUN_COMMAND_SCHEMA_RESOURCE",
    "RUN_EVENT_SCHEMA_RESOURCE",
    "TrainingContractError",
    "experiment_spec_errors",
    "require_valid_experiment_spec",
    "require_valid_run_command",
    "require_valid_run_event",
    "run_command_errors",
    "run_event_errors",
]
