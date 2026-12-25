from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any

from .atomic_publication import publish_directory_without_overwrite
from .domain.diagnostics import IndustrialDiagnostic
from .domain.markup import (
    map_industrial_run_to_markup_refs,
)
from .execution.runner import IndustrialCvPlanRunResult
from .run_evidence_persistence import persist_run_evidence_and_recipes
from .store_artifacts import (
    _relative,
    _write_json_atomic,
    _persist_source_input_artifacts,
    _run_inputs_with_source_artifacts,
    _write_jsonl_atomic,
    _materialize_output_artifacts,
    _read_json_object,
)
from .store_helpers import (
    _build_report,
    _trace_write_failure_diagnostic,
    _remove_failed_staging_directory,
)

from .store_context import IndustrialStoreContext
from .store_contracts import IndustrialCvPersistenceError, IndustrialCvStoredRun


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IndustrialRunRepository(IndustrialStoreContext):
    def persist(self, result: IndustrialCvPlanRunResult) -> IndustrialCvStoredRun:
        if not isinstance(result, IndustrialCvPlanRunResult):
            raise TypeError("Industrial CV store requires a plan run result.")
        # Reject an invalid session/store binding before any publication.
        self.read_manifest()
        self.layout.ensure()
        run = result.run
        from .measurement_values import validate_encoded_output_values
        validate_encoded_output_values(run.outputs)
        plan = result.plan
        run_dir = self.layout.run_dir(run.run_id)
        if run_dir.exists():
            raise FileExistsError(f"Industrial run {run.run_id!r} already exists.")

        plan_path = self.layout.plan_path(plan.plan_id)
        plan_ref = _relative(plan_path, self.layout.root)
        if plan_path.exists():
            existing = _read_json_object(plan_path)
            if existing != plan.to_dict():
                raise FileExistsError(
                    f"Industrial plan {plan.plan_id!r} already exists with different content."
                )
        else:
            _write_json_atomic(plan_path, plan.to_dict())

        temporary_run_dir = run_dir.with_name(f".{run_dir.name}.tmp")
        if temporary_run_dir.exists():
            raise RuntimeError(
                f"Industrial run staging directory already exists: {temporary_run_dir}"
            )
        temporary_run_dir.mkdir(parents=False, exist_ok=False)
        artifacts_dir = temporary_run_dir / "artifacts"
        artifacts_dir.mkdir()
        try:
            source_artifact_refs = _persist_source_input_artifacts(
                result,
                artifacts_dir=artifacts_dir,
                run_root=temporary_run_dir,
            )
        except Exception as exc:
            diagnostic = IndustrialDiagnostic(
                code="source_artifact_write_failed",
                message="Industrial source image artifacts could not be persisted.",
                severity="error",
                plan_id=plan.plan_id,
                run_id=run.run_id,
                required={
                    "source_artifacts": "used Industrial input frames encoded as PNG",
                },
                found={
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                },
                safe_action=(
                    "Do not review or apply candidates from this run. Correct the "
                    "source image format or storage failure, then rerun the plan."
                ),
                details={"persistence_stage": "source_artifacts"},
            )
            logger.exception(
                "industrial.store.source_artifact_write_failed plan_id=%s run_id=%s",
                plan.plan_id,
                run.run_id,
            )
            _remove_failed_staging_directory(
                temporary_run_dir,
                expected_parent=run_dir.parent,
            )
            raise IndustrialCvPersistenceError(diagnostic) from exc

        trace_path = temporary_run_dir / "trace.json"
        diagnostics_path = temporary_run_dir / "diagnostics.jsonl"
        markup_refs_path = artifacts_dir / "markup_refs.json"
        report_path = artifacts_dir / "report.json"
        run_path = temporary_run_dir / "run.json"

        try:
            _write_json_atomic(
                trace_path,
                {"run_id": run.run_id, "traces": list(run.traces)},
            )
        except Exception as exc:
            diagnostic = _trace_write_failure_diagnostic(
                run_id=run.run_id,
                plan_id=plan.plan_id,
                trace_path=trace_path,
                root=self.layout.root,
                error=exc,
            )
            logger.exception(
                "industrial.store.trace_write_failed plan_id=%s run_id=%s "
                "required=%s found=%s safe_action=%s",
                diagnostic.plan_id,
                diagnostic.run_id,
                diagnostic.required,
                diagnostic.found,
                diagnostic.safe_action,
            )
            _remove_failed_staging_directory(
                temporary_run_dir,
                expected_parent=run_dir.parent,
            )
            raise IndustrialCvPersistenceError(diagnostic) from exc
        _write_jsonl_atomic(
            diagnostics_path,
            [diagnostic.to_dict() for diagnostic in run.diagnostics],
        )
        run_payload_dict = run.to_dict()
        run_payload_dict["inputs"] = _run_inputs_with_source_artifacts(
            run.inputs, source_artifact_refs
        )
        run_payload_dict["outputs"] = _materialize_output_artifacts(
            run_payload_dict.get("outputs", {}),
            artifacts_dir=artifacts_dir,
            run_root=temporary_run_dir,
        )
        (
            registration_artifact_refs,
            component_artifact_refs,
            execution_recipe_refs,
        ) = persist_run_evidence_and_recipes(
            result=result,
            run=run,
            plan=plan,
            run_payload=run_payload_dict,
            artifacts_dir=artifacts_dir,
            temporary_run_dir=temporary_run_dir,
            run_dir=run_dir,
        )

        artifact_refs = {
            "trace": _relative(trace_path, temporary_run_dir),
            "diagnostics": _relative(diagnostics_path, temporary_run_dir),
            "markup_refs": _relative(markup_refs_path, temporary_run_dir),
            "report": _relative(report_path, temporary_run_dir),
        }
        artifact_refs.update(
            {
                f"execution_recipe:{action_id}": artifact_ref
                for action_id, artifact_ref in execution_recipe_refs.items()
            }
        )
        artifact_refs.update(
            {
                f"component_{role}:{action_id}": value[key]
                for action_id, value in component_artifact_refs.items()
                for role, key in (
                    ("mask", "mask_artifact_ref"),
                    ("intensity", "intensity_artifact_ref"),
                )
                if key in value
            }
        )
        artifact_refs.update(
            {
                f"registration_aligned:{action_id}": value["artifact_ref"]
                for action_id, value in registration_artifact_refs.items()
            }
        )
        try:
            markup_refs = map_industrial_run_to_markup_refs(
                run, artifact_refs=artifact_refs
            )
            _write_json_atomic(markup_refs_path, markup_refs.to_dict())
        except Exception:
            # A rejected package must not block a corrected retry of this run ID.
            _remove_failed_staging_directory(
                temporary_run_dir,
                expected_parent=run_dir.parent,
            )
            raise
        report = _build_report(result, artifact_refs=artifact_refs)
        _write_json_atomic(report_path, report)
        run_payload = {
            **run_payload_dict,
            "plan_ref": _relative(plan_path, run_dir),
            "artifact_refs": artifact_refs,
        }
        _write_json_atomic(run_path, run_payload)
        publish_directory_without_overwrite(temporary_run_dir, run_dir)

        trace_path = run_dir / trace_path.relative_to(temporary_run_dir)
        diagnostics_path = run_dir / diagnostics_path.relative_to(temporary_run_dir)
        markup_refs_path = run_dir / markup_refs_path.relative_to(temporary_run_dir)
        report_path = run_dir / report_path.relative_to(temporary_run_dir)
        run_path = run_dir / run_path.relative_to(temporary_run_dir)

        run_ref = _relative(run_path, self.layout.root)
        self._update_manifest(
            source_refs=tuple(str(item.get("source_ref") or "") for item in run.inputs),
            plan_ref=plan_ref,
            run_ref=run_ref,
            markup_refs_ref=_relative(markup_refs_path, self.layout.root),
        )
        return IndustrialCvStoredRun(
            run_ref=run_ref,
            plan_ref=plan_ref,
            trace_ref=_relative(trace_path, self.layout.root),
            report_ref=_relative(report_path, self.layout.root),
            diagnostics_ref=_relative(diagnostics_path, self.layout.root),
            markup_refs_ref=_relative(markup_refs_path, self.layout.root),
        )

    def list_runs(self) -> tuple[dict[str, Any], ...]:
        manifest = self.read_manifest()
        return tuple(
            _read_json_object(self.layout.root / run_ref)
            for run_ref in manifest.run_refs
        )
