from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .domain.diagnostics import IndustrialDiagnostic
from .store_artifacts import (
    _persist_component_evidence_artifacts,
    _persist_registration_evidence_artifacts,
    _read_json_object,
    _relative,
    _write_json_atomic,
)
from .store_contracts import IndustrialCvPersistenceError
from .store_helpers import _remove_failed_staging_directory


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def persist_run_evidence_and_recipes(
    *,
    result,
    run,
    plan,
    run_payload: dict[str, Any],
    artifacts_dir: Path,
    temporary_run_dir: Path,
    run_dir: Path,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, str]]:
    registration_refs = _persist_registration(
        result=result,
        run=run,
        plan=plan,
        run_payload=run_payload,
        artifacts_dir=artifacts_dir,
        temporary_run_dir=temporary_run_dir,
        run_dir=run_dir,
    )
    component_refs = _persist_components(
        result=result,
        run=run,
        plan=plan,
        run_payload=run_payload,
        artifacts_dir=artifacts_dir,
        temporary_run_dir=temporary_run_dir,
        run_dir=run_dir,
    )
    recipe_refs, recipe_hashes = _persist_execution_recipes(
        run=run,
        plan=plan,
        artifacts_dir=artifacts_dir,
        temporary_run_dir=temporary_run_dir,
        run_dir=run_dir,
    )
    if recipe_refs:
        run_payload["execution_recipe_refs"] = recipe_refs
        run_payload["execution_recipe_hashes"] = recipe_hashes
    return registration_refs, component_refs, recipe_refs


def _persist_registration(
    *,
    result,
    run,
    plan,
    run_payload: dict[str, Any],
    artifacts_dir: Path,
    temporary_run_dir: Path,
    run_dir: Path,
) -> dict[str, dict[str, Any]]:
    try:
        refs = _persist_registration_evidence_artifacts(
            result,
            artifacts_dir=artifacts_dir,
            run_root=temporary_run_dir,
        )
    except Exception as exc:
        _raise_persistence_error(
            exc=exc,
            code="registration_evidence_artifact_write_failed",
            message="Industrial registration evidence could not be persisted.",
            plan=plan,
            run=run,
            required={"registration_artifact": "exact accepted aligned PNG"},
            safe_action=(
                "Do not review this registration. Correct the image/storage "
                "failure and rerun the plan."
            ),
            stage="registration_evidence",
            temporary_run_dir=temporary_run_dir,
            run_dir=run_dir,
        )
    for action_id, artifact in refs.items():
        output, data, industrial = _output_context(run_payload, action_id)
        registration = dict(industrial.get("registration", {}) or {})
        registration.update(
            {
                "aligned_artifact_ref": artifact["artifact_ref"],
                "aligned_artifact_sha256": artifact["artifact_sha256"],
                "aligned_artifact_role": "registration_aligned_current",
            }
        )
        industrial["registration"] = registration
        _store_output_context(run_payload, action_id, output, data, industrial)
    return refs


def _persist_components(
    *,
    result,
    run,
    plan,
    run_payload: dict[str, Any],
    artifacts_dir: Path,
    temporary_run_dir: Path,
    run_dir: Path,
) -> dict[str, dict[str, Any]]:
    try:
        refs = _persist_component_evidence_artifacts(
            result,
            artifacts_dir=artifacts_dir,
            run_root=temporary_run_dir,
        )
    except Exception as exc:
        _raise_persistence_error(
            exc=exc,
            code="component_evidence_artifact_write_failed",
            message="Industrial component evidence rasters could not be persisted.",
            plan=plan,
            run=run,
            required={
                "component_artifacts": (
                    "exact component-stage mask and optional intensity PNG"
                )
            },
            safe_action=(
                "Do not inspect this component evidence. Correct the image/storage "
                "failure and rerun the plan."
            ),
            stage="component_evidence",
            temporary_run_dir=temporary_run_dir,
            run_dir=run_dir,
        )
    for action_id, artifact in refs.items():
        output, data, industrial = _output_context(run_payload, action_id)
        context = dict(industrial.get("component_evidence_context", {}) or {})
        context.update(artifact)
        industrial["component_evidence_context"] = context
        _store_output_context(run_payload, action_id, output, data, industrial)
    return refs


def _persist_execution_recipes(
    *,
    run,
    plan,
    artifacts_dir: Path,
    temporary_run_dir: Path,
    run_dir: Path,
) -> tuple[dict[str, str], dict[str, str]]:
    refs: dict[str, str] = {}
    hashes: dict[str, str] = {}
    recipes_dir = artifacts_dir / "execution_recipes"
    try:
        for index, (action_id, raw_payload) in enumerate(
            sorted(dict(run.execution_recipes or {}).items())
        ):
            payload = _validated_recipe_payload(raw_payload)
            recipes_dir.mkdir(parents=True, exist_ok=True)
            recipe_path = recipes_dir / f"recipe_{index + 1:03d}.json"
            _write_json_atomic(recipe_path, payload)
            restored = _validated_recipe_payload(_read_json_object(recipe_path))
            if restored != payload:
                raise RuntimeError(
                    "Industrial execution recipe changed during write/readback."
                )
            refs[str(action_id)] = _relative(recipe_path, temporary_run_dir)
            hashes[str(action_id)] = str(payload["recipe_hash"])
    except Exception as exc:
        _raise_persistence_error(
            exc=exc,
            code="execution_recipe_write_failed",
            message="Industrial execution recipe could not be persisted exactly.",
            plan=plan,
            run=run,
            required={"execution_recipe": "canonical hash-verified JSON"},
            safe_action=(
                "Do not use this run for code generation. Correct storage or "
                "recipe validation and rerun the plan."
            ),
            stage="execution_recipe",
            temporary_run_dir=temporary_run_dir,
            run_dir=run_dir,
        )
    return refs, hashes


def _validated_recipe_payload(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("Industrial execution recipe must be an object.")
    canonical = dict(value)
    supplied_hash = str(canonical.pop("recipe_hash", "") or "")
    if not _SHA256_RE.fullmatch(supplied_hash):
        raise ValueError("Industrial execution recipe has no valid recipe_hash.")
    encoded = json.dumps(
        canonical,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    actual_hash = hashlib.sha256(encoded).hexdigest()
    if supplied_hash != actual_hash:
        raise ValueError("Industrial execution recipe hash mismatch.")
    return {**canonical, "recipe_hash": supplied_hash}


def _output_context(
    run_payload: dict[str, Any],
    action_id: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    output = dict(run_payload.get("outputs", {}).get(action_id, {}) or {})
    data = dict(output.get("data", {}) or {})
    industrial = dict(data.get("industrial", {}) or {})
    return output, data, industrial


def _store_output_context(
    run_payload: dict[str, Any],
    action_id: str,
    output: dict[str, Any],
    data: dict[str, Any],
    industrial: dict[str, Any],
) -> None:
    data["industrial"] = industrial
    output["data"] = data
    run_payload["outputs"][action_id] = output


def _raise_persistence_error(
    *,
    exc: Exception,
    code: str,
    message: str,
    plan,
    run,
    required: dict[str, str],
    safe_action: str,
    stage: str,
    temporary_run_dir: Path,
    run_dir: Path,
) -> None:
    diagnostic = IndustrialDiagnostic(
        code=code,
        message=message,
        severity="error",
        plan_id=plan.plan_id,
        run_id=run.run_id,
        required=required,
        found={"error_type": type(exc).__name__, "error": str(exc)},
        safe_action=safe_action,
        details={"persistence_stage": stage},
    )
    _remove_failed_staging_directory(
        temporary_run_dir,
        expected_parent=run_dir.parent,
    )
    raise IndustrialCvPersistenceError(diagnostic) from exc


__all__ = ["persist_run_evidence_and_recipes"]
