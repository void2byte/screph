from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any

from screen_selector.selector.persistence.artifact_refs import sanitize_artifact_part

from .domain.collection import UAV_COLLECTION_LABEL_TRUST, UavCollectionManifest
from .domain.exports import UavExportManifest
from .domain.manifests import UavCvArtifactLayout, UavCvSessionManifest
from .domain.markup import UavMarkupRefPackage, map_uav_run_to_markup_refs
from .domain.promotion import promote_uav_markup_ref_to_canonical_markup
from .domain.review import UavReviewDecision
from .domain.runs import UavCvRun
from ..review_targets import enrich_metadata_with_review_target, review_targets_selected_artifacts
from .execution.runner import UavCvPlanRunResult


@dataclass(frozen=True)
class UavCvStoredRun:
    run_ref: str
    plan_ref: str
    trace_ref: str
    report_ref: str
    diagnostics_ref: str
    markup_refs_ref: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "run_ref": self.run_ref,
            "plan_ref": self.plan_ref,
            "trace_ref": self.trace_ref,
            "report_ref": self.report_ref,
            "diagnostics_ref": self.diagnostics_ref,
            "markup_refs_ref": self.markup_refs_ref,
        }


@dataclass(frozen=True)
class UavCvRunStore:
    layout: UavCvArtifactLayout
    session_id: str

    @classmethod
    def at(cls, root: str | Path, *, session_id: str) -> "UavCvRunStore":
        normalized_session_id = str(session_id or "").strip()
        if not normalized_session_id:
            raise ValueError("UAV CV store session_id is required.")
        return cls(
            layout=UavCvArtifactLayout(Path(root)),
            session_id=normalized_session_id,
        )

    def persist(self, result: UavCvPlanRunResult) -> UavCvStoredRun:
        if not isinstance(result, UavCvPlanRunResult):
            raise TypeError("UAV CV store requires a plan run result.")
        self.layout.ensure()
        run = result.run
        plan = result.plan
        run_dir = self.layout.run_dir(run.run_id)
        if run_dir.exists():
            raise FileExistsError(f"UAV run {run.run_id!r} already exists.")

        plan_path = self.layout.plan_path(plan.plan_id)
        plan_ref = _relative(plan_path, self.layout.root)
        if plan_path.exists():
            existing = _read_json_object(plan_path)
            if existing != plan.to_dict():
                raise FileExistsError(
                    f"UAV plan {plan.plan_id!r} already exists with different content."
                )
        else:
            _write_json_atomic(plan_path, plan.to_dict())

        source_bundle_path = self.layout.sources_dir / _safe_filename(
            f"{plan.source_bundle.source_id}.json"
        )
        source_bundle_ref = _relative(source_bundle_path, self.layout.root)
        if source_bundle_path.exists():
            existing = _read_json_object(source_bundle_path)
            if existing != plan.source_bundle.to_dict():
                raise FileExistsError(
                    "UAV source bundle "
                    f"{plan.source_bundle.source_id!r} already exists with different content."
                )
        else:
            _write_json_atomic(source_bundle_path, plan.source_bundle.to_dict())

        source_inputs_path = self.layout.inputs_dir / _safe_filename(
            f"{run.run_id}_source_inputs.jsonl"
        )
        if source_inputs_path.exists():
            raise FileExistsError(
                f"UAV source inputs already exist for run_id {run.run_id!r}."
            )
        source_input_rows = [dict(item) for item in run.inputs]
        _write_jsonl_atomic(source_inputs_path, source_input_rows)

        telemetry_path = self.layout.telemetry_dir / _safe_filename(
            f"{run.run_id}_telemetry.json"
        )
        if telemetry_path.exists():
            raise FileExistsError(f"UAV telemetry artifact already exists for run_id {run.run_id!r}.")
        calibration_path = self.layout.calibration_dir / _safe_filename(
            f"{run.run_id}_calibration.json"
        )
        if calibration_path.exists():
            raise FileExistsError(
                f"UAV calibration artifact already exists for run_id {run.run_id!r}."
            )
        telemetry_payload = _build_telemetry_artifact(result)
        calibration_payload = _build_calibration_artifact(result)
        _write_json_atomic(telemetry_path, telemetry_payload)
        _write_json_atomic(calibration_path, calibration_payload)

        temporary_run_dir = run_dir.with_name(f".{run_dir.name}.tmp")
        if temporary_run_dir.exists():
            raise RuntimeError(f"UAV run staging directory already exists: {temporary_run_dir}")
        temporary_run_dir.mkdir(parents=False, exist_ok=False)
        artifacts_dir = temporary_run_dir / "artifacts"
        artifacts_dir.mkdir()

        trace_path = temporary_run_dir / "trace.json"
        diagnostics_path = temporary_run_dir / "diagnostics.jsonl"
        frame_index_path = temporary_run_dir / "frame_index.jsonl"
        detections_path = artifacts_dir / "detections.jsonl"
        segments_path = artifacts_dir / "segments.jsonl"
        tracks_path = artifacts_dir / "tracks.jsonl"
        changes_path = artifacts_dir / "changes.jsonl"
        geo_observations_path = artifacts_dir / "geo_observations.jsonl"
        quality_metrics_path = artifacts_dir / "quality_metrics.jsonl"
        markup_refs_path = artifacts_dir / "markup_refs.json"
        report_path = artifacts_dir / "report.json"
        run_path = temporary_run_dir / "run.json"

        _write_json_atomic(
            trace_path,
            {
                "run_id": run.run_id,
                "plan_id": run.plan_id,
                "plan_ref": _relative(plan_path, temporary_run_dir),
                "status": run.status,
                "started_at": run.started_at,
                "finished_at": run.finished_at,
                "traces": list(run.traces),
            },
        )
        _write_jsonl_atomic(
            diagnostics_path,
            [diagnostic.to_dict() for diagnostic in run.diagnostics],
        )
        _write_jsonl_atomic(frame_index_path, source_input_rows)
        evidence_rows = _collect_evidence_rows(run.outputs)
        _write_jsonl_atomic(detections_path, evidence_rows["detections"])
        _write_jsonl_atomic(segments_path, evidence_rows["segments"])
        _write_jsonl_atomic(tracks_path, evidence_rows["tracks"])
        _write_jsonl_atomic(changes_path, evidence_rows["changes"])
        _write_jsonl_atomic(geo_observations_path, evidence_rows["geo_observations"])
        _write_jsonl_atomic(quality_metrics_path, evidence_rows["quality_metrics"])

        run_payload_dict = run.to_dict()
        run_payload_dict["outputs"] = _materialize_output_artifacts(
            run_payload_dict.get("outputs", {}),
            artifacts_dir=artifacts_dir,
            run_root=temporary_run_dir,
        )
        artifact_refs = {
            "trace": _relative(trace_path, temporary_run_dir),
            "diagnostics": _relative(diagnostics_path, temporary_run_dir),
            "source_bundle": _relative(source_bundle_path, temporary_run_dir),
            "source_inputs": _relative(source_inputs_path, temporary_run_dir),
            "telemetry": _relative(telemetry_path, temporary_run_dir),
            "calibration": _relative(calibration_path, temporary_run_dir),
            "frame_index": _relative(frame_index_path, temporary_run_dir),
            "detections": _relative(detections_path, temporary_run_dir),
            "segments": _relative(segments_path, temporary_run_dir),
            "tracks": _relative(tracks_path, temporary_run_dir),
            "changes": _relative(changes_path, temporary_run_dir),
            "geo_observations": _relative(geo_observations_path, temporary_run_dir),
            "quality_metrics": _relative(quality_metrics_path, temporary_run_dir),
            "markup_refs": _relative(markup_refs_path, temporary_run_dir),
            "report": _relative(report_path, temporary_run_dir),
        }
        markup_refs = _markup_refs_for_store(run, artifact_refs=artifact_refs)
        _write_json_atomic(markup_refs_path, markup_refs)
        report = _build_report(result, artifact_refs=artifact_refs)
        _write_json_atomic(report_path, report)
        run_payload = {
            **run_payload_dict,
            "plan_ref": _relative(plan_path, run_dir),
            "artifact_refs": artifact_refs,
        }
        _write_json_atomic(run_path, run_payload)
        _commit_directory(temporary_run_dir, run_dir)

        trace_path = run_dir / trace_path.relative_to(temporary_run_dir)
        diagnostics_path = run_dir / diagnostics_path.relative_to(temporary_run_dir)
        frame_index_path = run_dir / frame_index_path.relative_to(temporary_run_dir)
        markup_refs_path = run_dir / markup_refs_path.relative_to(temporary_run_dir)
        report_path = run_dir / report_path.relative_to(temporary_run_dir)
        run_path = run_dir / run_path.relative_to(temporary_run_dir)

        run_ref = _relative(run_path, self.layout.root)
        self._update_manifest(
            source_refs=tuple(str(item.get("source_ref") or "") for item in run.inputs),
            telemetry_ref=plan.source_bundle.telemetry_ref,
            calibration_ref=plan.source_bundle.calibration_ref,
            source_bundle_ref=source_bundle_ref,
            plan_ref=plan_ref,
            run_ref=run_ref,
            markup_refs_ref=_relative(markup_refs_path, self.layout.root),
        )
        return UavCvStoredRun(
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

    def append_review_decision(self, decision: UavReviewDecision) -> UavReviewDecision:
        if not isinstance(decision, UavReviewDecision):
            raise TypeError("append_review_decision requires a UavReviewDecision.")
        self.layout.ensure()
        manifest = self.read_manifest()
        run_refs_by_id = {
            str(_read_json_object(self.layout.root / run_ref).get("run_id") or ""): run_ref
            for run_ref in manifest.run_refs
        }
        expected_run_ref = run_refs_by_id.get(decision.run_id, "")
        if not expected_run_ref:
            raise ValueError(f"UAV review references unknown run_id {decision.run_id!r}.")
        if decision.run_ref and decision.run_ref != expected_run_ref:
            raise ValueError(
                "UAV review run_ref does not match the referenced run_id: "
                f"{decision.run_ref!r} != {expected_run_ref!r}."
            )
        run_ref = expected_run_ref
        run_payload = _read_json_object(self.layout.root / run_ref)
        known_artifacts = set(_run_artifact_refs(run_payload))
        if decision.artifact_ref not in known_artifacts:
            raise ValueError("UAV review artifact_ref does not belong to the referenced run.")
        review_type_refs = _review_type_refs_for_markup_candidate(
            decision,
            run_payload=run_payload,
            run_ref=run_ref,
            root=self.layout.root,
        )
        resolved = UavReviewDecision(
            decision_id=decision.decision_id,
            run_id=decision.run_id,
            run_ref=run_ref,
            artifact_ref=decision.artifact_ref,
            target_ref=decision.target_ref,
            decision=decision.decision,
            markup_candidate_id=decision.markup_candidate_id,
            element_id=decision.element_id,
            region_id=decision.region_id,
            feature_id=decision.feature_id,
            type_namespace=review_type_refs["type_namespace"],
            type_catalog_id=review_type_refs["type_catalog_id"],
            type_id=review_type_refs["type_id"],
            edited_geometry=decision.edited_geometry,
            notes=decision.notes,
            reviewer=decision.reviewer,
            created_at=decision.created_at,
            metadata=enrich_metadata_with_review_target(
                decision.metadata,
                element_id=decision.element_id,
                region_id=decision.region_id,
                feature_id=decision.feature_id,
                markup_candidate_id=decision.markup_candidate_id,
                artifact_ref=decision.artifact_ref,
                run_ref=run_ref,
                legacy_target_ref=decision.target_ref,
            ),
        )
        path = self._review_decisions_path()
        rows = self.list_review_decisions()
        if any(row.decision_id == resolved.decision_id for row in rows):
            raise FileExistsError(f"UAV review decision {resolved.decision_id!r} already exists.")
        _append_jsonl(path, resolved.to_dict())
        return resolved

    def list_review_decisions(self) -> tuple[UavReviewDecision, ...]:
        path = self._review_decisions_path()
        if not path.exists():
            return ()
        rows: list[UavReviewDecision] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            payload = json.loads(line)
            if not isinstance(payload, dict):
                raise ValueError("UAV review decision row must be an object.")
            rows.append(UavReviewDecision.from_dict(payload))
        return tuple(rows)

    def build_markup_promotion_patch(
        self,
        *,
        run_id: str,
        markup_candidate_id: str,
        target_ref: str = "",
        name: str = "",
        operation: str = "create",
        expected_target_revision: str = "",
    ) -> dict[str, Any]:
        run_ref, run_payload = self._find_run_payload(run_id)
        candidate_id = str(markup_candidate_id or "").strip()
        if not candidate_id:
            raise ValueError("UAV markup promotion requires markup_candidate_id.")
        package = _markup_ref_package_for_run(
            run_payload,
            run_ref=run_ref,
            root=self.layout.root,
        )
        ref = next(
            (
                item
                for item in package.refs
                if item.markup_candidate_id == candidate_id
            ),
            None,
        )
        if ref is None:
            raise ValueError("UAV markup promotion references unknown markup_candidate_id.")
        decision = _latest_accepted_review_for_candidate(
            self.list_review_decisions(),
            run_id=str(run_payload.get("run_id") or ""),
            run_ref=run_ref,
            markup_candidate_id=candidate_id,
        )
        if decision is None:
            raise ValueError(
                "UAV markup promotion requires an accepted review decision "
                "for markup_candidate_id."
            )
        patch = promote_uav_markup_ref_to_canonical_markup(
            ref,
            decision,
            target_ref=target_ref,
            name=name,
            operation=operation,
            expected_target_revision=expected_target_revision,
        ).to_project_patch()
        markup_refs_ref = _run_artifact_root_ref(
            run_payload,
            run_ref,
            "markup_refs",
            self.layout.root,
        )
        patch["markup_refs_ref"] = markup_refs_ref
        operations = [
            item for item in list(patch.get("operations") or []) if isinstance(item, dict)
        ]
        if len(operations) != 1 or not isinstance(operations[0].get("payload"), dict):
            raise ValueError("UAV canonical markup patch must contain one target payload.")
        properties = operations[0]["payload"].setdefault("properties", {})
        if not isinstance(properties, dict):
            raise ValueError("UAV canonical markup target properties must be an object.")
        properties["markup_refs_ref"] = markup_refs_ref
        properties["mode_package_ref"] = markup_refs_ref
        return patch

    def write_export_manifest(
        self,
        *,
        run_id: str,
        artifact_keys: tuple[str, ...] | list[str] = (),
        require_review: bool = True,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        manifest = self.read_manifest()
        run_ref, run_payload = self._find_run_payload(run_id)
        selected_artifacts = _attach_artifact_integrity(
            _export_artifacts(run_payload, artifact_keys),
            run_ref=run_ref,
            root=self.layout.root,
        )
        if not selected_artifacts:
            raise ValueError(f"UAV export manifest found no artifacts for run_id {run_id!r}.")
        review_required_by_artifact = _artifacts_require_review(selected_artifacts)
        if review_required_by_artifact and not require_review:
            keys = ", ".join(
                sorted(
                    str(item.get("artifact_key") or "")
                    for item in selected_artifacts
                    if bool(item.get("review_required", False))
                )
            )
            raise ValueError(
                "review_required: UAV export manifest cannot disable review for "
                f"review-required artifacts: {keys}."
            )
        review_refs: tuple[str, ...] = ()
        if require_review:
            review_refs = self._review_refs_for_artifacts(
                run_id=str(run_payload.get("run_id") or ""),
                run_ref=run_ref,
                artifact_refs=tuple(
                    str(item.get("artifact_ref") or "")
                    for item in selected_artifacts
                    if item.get("artifact_ref")
                ),
            )
            if not review_refs:
                raise ValueError("review_required: UAV export manifest requires review before export.")
        export = UavExportManifest(
            session_id=self.session_id,
            run_id=str(run_payload.get("run_id") or ""),
            run_ref=run_ref,
            plan_ref=_root_relative_run_ref(
                str(run_payload.get("plan_ref") or ""),
                run_ref=run_ref,
                root=self.layout.root,
            ),
            source_refs=tuple(str(item) for item in manifest.source_refs),
            artifacts=tuple(selected_artifacts),
            review_required=bool(require_review),
            review_decision_ref=(
                _relative(self._review_decisions_path(), self.layout.root)
                if review_refs
                else ""
            ),
            review_decision_refs=review_refs,
            markup_refs_ref=_run_artifact_root_ref(
                run_payload,
                run_ref,
                "markup_refs",
                self.layout.root,
            ),
            type_catalog_id="uav",
            metadata=dict(metadata or {}),
        )
        export_path = self._export_manifest_path()
        _write_json_atomic(export_path, export.to_dict())
        return _relative(export_path, self.layout.root)

    def read_export_manifest(self) -> UavExportManifest:
        return UavExportManifest.from_dict(_read_json_object(self._export_manifest_path()))

    def write_collection_manifest(
        self,
        *,
        run_id: str,
        label_trust: str = "unreviewed",
        artifact_keys: tuple[str, ...] | list[str] = (),
        metadata: dict[str, Any] | None = None,
    ) -> str:
        trust = str(label_trust or "").strip().lower()
        if trust not in UAV_COLLECTION_LABEL_TRUST:
            allowed = ", ".join(sorted(UAV_COLLECTION_LABEL_TRUST))
            raise ValueError(f"UAV collection label_trust must be one of: {allowed}.")
        run_ref, run_payload = self._find_run_payload(run_id)
        selected_artifacts = _attach_artifact_integrity(
            _export_artifacts(run_payload, artifact_keys),
            run_ref=run_ref,
            root=self.layout.root,
        )
        if not selected_artifacts:
            raise ValueError(f"UAV collection manifest found no artifacts for run_id {run_id!r}.")
        report_ref = _run_artifact_root_ref(run_payload, run_ref, "report", self.layout.root)
        if not report_ref:
            raise ValueError("UAV collection sample requires a report artifact_ref.")
        review_refs = self._review_refs_for_artifacts(
            run_id=str(run_payload.get("run_id") or ""),
            run_ref=run_ref,
            artifact_refs=tuple(
                str(item.get("artifact_ref") or "")
                for item in selected_artifacts
                if item.get("artifact_ref")
            ),
        )
        if trust == "reviewed" and not review_refs:
            raise ValueError(
                "review_required: UAV collection sample requires accepted review decision."
            )
        trace_ref = _run_artifact_root_ref(run_payload, run_ref, "trace", self.layout.root)
        diagnostics_ref = _run_artifact_root_ref(
            run_payload, run_ref, "diagnostics", self.layout.root
        )
        sample = {
            "sample_id": f"sample-{_safe_filename(str(run_payload.get('run_id') or run_id))}-s1",
            "run_id": str(run_payload.get("run_id") or ""),
            "run_ref": run_ref,
            "plan_ref": _root_relative_run_ref(
                str(run_payload.get("plan_ref") or ""),
                run_ref=run_ref,
                root=self.layout.root,
            ),
            "source_refs": [
                str(item.get("source_ref") or "")
                for item in run_payload.get("inputs", []) or []
                if isinstance(item, dict)
            ],
            "trace_ref": trace_ref,
            "diagnostics_ref": diagnostics_ref,
            "report_ref": report_ref,
            "markup_refs_ref": _run_artifact_root_ref(
                run_payload,
                run_ref,
                "markup_refs",
                self.layout.root,
            ),
            "type_catalog_id": "uav",
            "artifacts": tuple(selected_artifacts),
            "review_decision_refs": review_refs,
            "label_trust": trust,
            "usable_for_ml": trust == "reviewed",
            "training_performed_by_screph": False,
        }
        manifest = UavCollectionManifest(
            session_id=self.session_id,
            samples=(sample,),
            metadata=dict(metadata or {}),
        )
        path = self._collection_manifest_path()
        _write_json_atomic(path, manifest.to_dict())
        return _relative(path, self.layout.root)

    def read_collection_manifest(self) -> UavCollectionManifest:
        return UavCollectionManifest.from_dict(
            _read_json_object(self._collection_manifest_path())
        )

    def read_manifest(self) -> UavCvSessionManifest:
        if not self.layout.manifest_path.exists():
            return UavCvSessionManifest(session_id=self.session_id)
        manifest = UavCvSessionManifest.from_dict(
            _read_json_object(self.layout.manifest_path)
        )
        if manifest.session_id != self.session_id:
            raise ValueError("UAV CV store session_id does not match the existing manifest.")
        return manifest

    def _review_decisions_path(self) -> Path:
        return self.layout.review_dir / "decisions.jsonl"

    def _export_manifest_path(self) -> Path:
        return self.layout.exports_dir / "export_manifest.json"

    def _collection_manifest_path(self) -> Path:
        return self.layout.collection_dir / "collection_manifest.json"

    def _find_run_payload(self, run_id: str) -> tuple[str, dict[str, Any]]:
        expected = str(run_id or "").strip()
        if not expected:
            raise ValueError("UAV export manifest run_id is required.")
        for run_ref in self.read_manifest().run_refs:
            payload = _read_json_object(self.layout.root / run_ref)
            if str(payload.get("run_id") or "") == expected:
                return run_ref, payload
        raise ValueError(f"UAV export manifest references unknown run_id {expected!r}.")

    def _review_refs_for_artifacts(
        self,
        *,
        run_id: str,
        run_ref: str,
        artifact_refs: tuple[str, ...],
    ) -> tuple[str, ...]:
        accepted: list[str] = []
        artifact_ref_set = {item for item in artifact_refs if item}
        has_markup_refs_artifact = any(
            str(item).replace("\\", "/").endswith("markup_refs.json")
            for item in artifact_ref_set
        )
        for decision in self.list_review_decisions():
            if decision.run_id != run_id:
                continue
            if decision.run_ref and decision.run_ref != run_ref:
                continue
            if decision.artifact_ref not in artifact_ref_set and not review_targets_selected_artifacts(
                dict(decision.metadata or {}).get("review_target"),
                artifact_refs=artifact_ref_set,
                has_markup_refs_artifact=has_markup_refs_artifact,
            ):
                continue
            if decision.decision != "accepted":
                continue
            accepted.append(_review_decision_ref(decision.decision_id))
        return tuple(accepted)

    def _update_manifest(
        self,
        *,
        source_refs: tuple[str, ...],
        telemetry_ref: str,
        calibration_ref: str,
        source_bundle_ref: str,
        plan_ref: str,
        run_ref: str,
        markup_refs_ref: str,
    ) -> None:
        current = self.read_manifest()
        manifest = UavCvSessionManifest(
            session_id=current.session_id,
            source_refs=_append_unique(current.source_refs, source_refs),
            telemetry_ref=telemetry_ref or current.telemetry_ref,
            calibration_ref=calibration_ref or current.calibration_ref,
            plan_refs=_append_unique(current.plan_refs, (plan_ref,)),
            run_refs=_append_unique(current.run_refs, (run_ref,)),
            created_at=current.created_at,
            metadata={
                **dict(current.metadata or {}),
                "source_bundle_ref": source_bundle_ref or dict(current.metadata or {}).get("source_bundle_ref", ""),
                "type_catalog_id": "uav",
                "markup_refs_by_run": {
                    **dict(
                        dict(current.metadata or {}).get("markup_refs_by_run", {})
                        if isinstance(dict(current.metadata or {}).get("markup_refs_by_run", {}), dict)
                        else {}
                    ),
                    run_ref: markup_refs_ref,
                },
            },
        )
        _write_json_atomic(self.layout.manifest_path, manifest.to_dict())


def _build_report(
    result: UavCvPlanRunResult,
    *,
    artifact_refs: dict[str, str] | None = None,
) -> dict[str, Any]:
    refs = dict(artifact_refs or {})
    detections: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []
    tracks: list[dict[str, Any]] = []
    geo_observations: list[dict[str, Any]] = []
    quality: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []
    for output in result.run.outputs.values():
        uav = dict(dict(output or {}).get("data", {}) or {}).get("uav")
        if not isinstance(uav, dict):
            continue
        detections.extend(dict(item) for item in uav.get("detections", []) if isinstance(item, dict))
        segments.extend(dict(item) for item in uav.get("segments", []) if isinstance(item, dict))
        tracks.extend(dict(item) for item in uav.get("tracks", []) if isinstance(item, dict))
        geo_observations.extend(
            dict(item) for item in uav.get("geo_observations", []) if isinstance(item, dict)
        )
        quality.extend(dict(item) for item in uav.get("quality", []) if isinstance(item, dict))
        for key, artifact in dict(uav.get("artifacts", {}) or {}).items():
            if isinstance(artifact, dict):
                artifacts.append({"artifact_key": key, **_artifact_ref(artifact)})
    return {
        "report_role": "uav_cv_report",
        "run_id": result.run.run_id,
        "plan_id": result.plan.plan_id,
        "status": result.run.status,
        "summary": {
            "detections": len(detections),
            "segments": len(segments),
            "tracks": len(tracks),
            "geo_observations": len(geo_observations),
            "quality_rows": len(quality),
            "quality_failed": sum(1 for item in quality if item.get("passed") is False),
            "quality_codes": _quality_codes(quality),
        },
        "source_bundle_ref": refs.get("source_bundle", ""),
        "source_inputs_ref": refs.get("source_inputs", ""),
        "telemetry_ref": refs.get("telemetry", ""),
        "calibration_ref": refs.get("calibration", ""),
        "frame_index_ref": refs.get("frame_index", ""),
        "detections_ref": refs.get("detections", ""),
        "segments_ref": refs.get("segments", ""),
        "tracks_ref": refs.get("tracks", ""),
        "changes_ref": refs.get("changes", ""),
        "geo_observations_ref": refs.get("geo_observations", ""),
        "quality_metrics_ref": refs.get("quality_metrics", ""),
        "markup_refs_ref": refs.get("markup_refs", ""),
        "trace_ref": refs.get("trace", ""),
        "diagnostics_ref": refs.get("diagnostics", ""),
        "detections": detections,
        "segments": segments,
        "tracks": tracks,
        "geo_observations": geo_observations,
        "quality": quality,
        "artifacts": artifacts,
        "diagnostics": [item.to_dict() for item in result.run.diagnostics],
    }


def _review_type_refs_for_markup_candidate(
    decision: UavReviewDecision,
    *,
    run_payload: dict[str, Any],
    run_ref: str,
    root: Path,
) -> dict[str, str]:
    current = {
        "type_namespace": str(decision.type_namespace or "").strip(),
        "type_catalog_id": str(decision.type_catalog_id or "").strip(),
        "type_id": str(decision.type_id or "").strip(),
    }
    candidate_id = str(decision.markup_candidate_id or "").strip()
    if not candidate_id:
        return current
    refs = dict(run_payload.get("artifact_refs", {}) or {})
    markup_refs_ref = str(refs.get("markup_refs") or "").strip()
    if not markup_refs_ref:
        raise ValueError("UAV review markup_candidate_id requires run markup_refs artifact.")
    markup_path = _resolve_artifact_ref(markup_refs_ref, run_ref=run_ref, root=root)
    package = UavMarkupRefPackage.from_dict(_read_json_object(markup_path))
    by_candidate = {
        str(item.markup_candidate_id or ""): item
        for item in package.refs
        if str(item.markup_candidate_id or "").strip()
    }
    ref = by_candidate.get(candidate_id)
    if ref is None:
        raise ValueError("UAV review references unknown markup_candidate_id.")
    if current["type_catalog_id"] and current["type_catalog_id"] != ref.type_catalog_id:
        raise ValueError("UAV review type_catalog_id does not match markup_candidate_id.")
    if current["type_id"] and current["type_id"] != ref.type_id:
        raise ValueError("UAV review type_id does not match markup_candidate_id.")
    return {
        "type_namespace": current["type_namespace"] or ref.type_namespace,
        "type_catalog_id": current["type_catalog_id"] or ref.type_catalog_id,
        "type_id": current["type_id"] or ref.type_id,
    }


def _markup_ref_package_for_run(
    run_payload: dict[str, Any],
    *,
    run_ref: str,
    root: Path,
) -> UavMarkupRefPackage:
    refs = dict(run_payload.get("artifact_refs", {}) or {})
    markup_refs_ref = str(refs.get("markup_refs") or "").strip()
    if not markup_refs_ref:
        raise ValueError("UAV markup promotion requires run markup_refs artifact.")
    markup_path = _resolve_artifact_ref(markup_refs_ref, run_ref=run_ref, root=root)
    return UavMarkupRefPackage.from_dict(_read_json_object(markup_path))


def _latest_accepted_review_for_candidate(
    decisions: tuple[UavReviewDecision, ...],
    *,
    run_id: str,
    run_ref: str,
    markup_candidate_id: str,
) -> UavReviewDecision | None:
    candidate_id = str(markup_candidate_id or "").strip()
    for decision in reversed(decisions):
        if decision.run_id != run_id:
            continue
        if decision.run_ref and decision.run_ref != run_ref:
            continue
        if decision.markup_candidate_id != candidate_id:
            continue
        # Journal append order defines the current decision, not created_at.
        # A later refusal must not revive an older acceptance.
        if decision.decision != "accepted":
            return None
        return decision
    return None


def _markup_refs_for_store(
    run: UavCvRun,
    *,
    artifact_refs: dict[str, str],
) -> dict[str, Any]:
    expected = map_uav_run_to_markup_refs(run, artifact_refs=artifact_refs).to_dict()
    pipeline_payload = _pipeline_markup_refs_payload(run)
    if pipeline_payload is None:
        return expected
    expected_ids = _markup_candidate_ids(expected)
    pipeline_ids = _markup_candidate_ids(pipeline_payload)
    if pipeline_ids != expected_ids:
        raise ValueError(
            "UAV pipeline markup_refs do not match run evidence; "
            "place map_to_markup after all evidence-producing steps or remove stale "
            "markup_refs artifacts."
        )
    expected_by_id = {ref["markup_candidate_id"]: ref for ref in expected["refs"]}
    for ref in pipeline_payload["refs"]:
        actual_ref = dict(ref)
        expected_ref = dict(expected_by_id[ref["markup_candidate_id"]])
        properties = actual_ref.pop("properties", {})
        expected_properties = expected_ref.pop("properties", {})
        # Typed identity, geometry and artifact links must match final evidence.
        # Only new top-level properties keys are extensions; mapper-owned values
        # (including nested structures) cannot be removed or overwritten.
        if actual_ref != expected_ref or any(
            key not in properties or properties[key] != value
            for key, value in expected_properties.items()
        ):
            raise ValueError(
                "UAV pipeline markup_refs do not match run evidence content for "
                f"{ref['markup_candidate_id']!r}; "
                "place map_to_markup after all evidence-producing steps."
            )
    return pipeline_payload


def _pipeline_markup_refs_payload(run: UavCvRun) -> dict[str, Any] | None:
    packages: list[UavMarkupRefPackage] = []
    seen_candidates: set[str] = set()
    for output in dict(run.outputs or {}).values():
        output_map = dict(output or {})
        for payload in _markup_ref_payload_candidates(output_map):
            package = UavMarkupRefPackage.from_dict(dict(payload))
            if package.run_id != run.run_id:
                raise ValueError(
                    "UAV pipeline markup_refs run_id does not match persisted run."
                )
            if package.plan_id != run.plan_id:
                raise ValueError(
                    "UAV pipeline markup_refs plan_id does not match persisted run."
                )
            for ref in package.refs:
                candidate_id = ref.markup_candidate_id
                if candidate_id in seen_candidates:
                    raise ValueError(
                        "UAV pipeline markup_refs contain duplicate "
                        f"markup_candidate_id: {candidate_id}"
                    )
                seen_candidates.add(candidate_id)
            packages.append(package)
    if not packages:
        return None
    if len(packages) == 1:
        return packages[0].to_dict()
    merged = UavMarkupRefPackage(
        run_id=run.run_id,
        plan_id=run.plan_id,
        refs=tuple(ref for package in packages for ref in package.refs),
    )
    return merged.to_dict()


def _markup_ref_payload_candidates(output: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    artifacts = dict(output.get("artifacts", {}) or {})
    data = dict(output.get("data", {}) or {})
    uav = dict(data.get("uav", {}) or {})
    for value in (
        artifacts.get("markup_refs"),
        data.get("markup_refs"),
        uav.get("markup_refs"),
    ):
        if isinstance(value, dict):
            candidates.append(value)
    unique: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in candidates:
        key = json.dumps(item, sort_keys=True, ensure_ascii=False, default=str)
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _markup_candidate_ids(payload: dict[str, Any]) -> set[str]:
    return {
        str(item.get("markup_candidate_id") or "")
        for item in list(payload.get("refs") or [])
        if isinstance(item, dict) and str(item.get("markup_candidate_id") or "").strip()
    }


def _collect_evidence_rows(outputs: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    rows = {
        "detections": [],
        "segments": [],
        "tracks": [],
        "changes": [],
        "geo_observations": [],
        "quality_metrics": [],
    }
    for action_id, output in dict(outputs or {}).items():
        uav = dict(dict(output or {}).get("data", {}) or {}).get("uav")
        if not isinstance(uav, dict):
            continue
        rows["detections"].extend(
            _evidence_rows(action_id, uav.get("detections", []))
        )
        rows["segments"].extend(_evidence_rows(action_id, uav.get("segments", [])))
        rows["tracks"].extend(_evidence_rows(action_id, uav.get("tracks", [])))
        rows["changes"].extend(
            _evidence_rows(action_id, uav.get("change_results", []))
        )
        rows["geo_observations"].extend(
            _evidence_rows(action_id, uav.get("geo_observations", []))
        )
        rows["quality_metrics"].extend(_evidence_rows(action_id, uav.get("quality", [])))
    return rows


def _quality_codes(rows: list[dict[str, Any]]) -> list[str]:
    codes: list[str] = []
    for row in rows:
        for key in ("code", "metric", "name", "status"):
            value = str(row.get(key) or "").strip()
            if value:
                codes.append(value)
                break
    return sorted(dict.fromkeys(codes))


def _evidence_rows(action_id: str, values: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for value in values or []:
        if not isinstance(value, dict):
            continue
        row = dict(value)
        row.setdefault("action_id", str(action_id))
        rows.append(row)
    return rows


def _build_telemetry_artifact(result: UavCvPlanRunResult) -> dict[str, Any]:
    bundle_metadata = dict(result.plan.source_bundle.metadata or {})
    inline_bundle = bundle_metadata.get("telemetry")
    return {
        "schema_version": "uav-run-telemetry-evidence.v1",
        "run_id": result.run.run_id,
        "plan_id": result.plan.plan_id,
        "source_bundle_telemetry_ref": result.plan.source_bundle.telemetry_ref,
        "source_bundle_inline": dict(inline_bundle) if isinstance(inline_bundle, dict) else {},
        "frames": _collect_contract_rows(result.run.outputs, "telemetry"),
    }


def _build_calibration_artifact(result: UavCvPlanRunResult) -> dict[str, Any]:
    bundle_metadata = dict(result.plan.source_bundle.metadata or {})
    inline_bundle = bundle_metadata.get("calibration")
    return {
        "schema_version": "uav-run-calibration-evidence.v1",
        "run_id": result.run.run_id,
        "plan_id": result.plan.plan_id,
        "source_bundle_calibration_ref": result.plan.source_bundle.calibration_ref,
        "source_bundle_inline": dict(inline_bundle) if isinstance(inline_bundle, dict) else {},
        "frames": _collect_contract_rows(result.run.outputs, "calibration"),
    }


def _collect_contract_rows(outputs: dict[str, Any], contract_key: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for action_id, output in dict(outputs or {}).items():
        uav = dict(dict(output or {}).get("data", {}) or {}).get("uav")
        if not isinstance(uav, dict):
            continue
        payload = uav.get(contract_key)
        if not isinstance(payload, dict) or not payload:
            continue
        frame = dict(uav.get("frame", {}) or dict(output or {}).get("source", {}) or {})
        rows.append(
            {
                "action_id": str(action_id),
                "source_ref": str(frame.get("source_ref") or ""),
                "frame_id": str(frame.get("frame_id") or ""),
                contract_key: dict(payload),
            }
        )
    return rows


def _append_unique(existing: tuple[str, ...], additions: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*existing, *(item for item in additions if item))))


def _relative(path: Path, root: Path) -> str:
    return Path(os.path.relpath(path, root)).as_posix()


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text + "\n", encoding="utf-8")
    temporary.replace(path)


def _write_jsonl_atomic(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in rows)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def _commit_directory(source: Path, target: Path) -> None:
    attempts = 5 if os.name == "nt" else 1
    last_error: OSError | None = None
    for attempt in range(attempts):
        try:
            source.replace(target)
            return
        except PermissionError as exc:
            last_error = exc
            if os.name != "nt" or attempt == attempts - 1:
                break
            time.sleep(0.05 * (attempt + 1))
    raise PermissionError(
        f"Failed to commit UAV run directory {source} -> {target}: {last_error}"
    ) from last_error


def _append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")


def _materialize_output_artifacts(
    outputs: Any,
    *,
    artifacts_dir: Path,
    run_root: Path,
) -> dict[str, Any]:
    payload = json.loads(json.dumps(outputs, ensure_ascii=False, default=str))
    for action_id, output in dict(payload or {}).items():
        artifacts = dict(dict(output or {}).get("artifacts", {}) or {})
        for key, artifact in artifacts.items():
            if not isinstance(artifact, dict):
                continue
            content = artifact.get("content")
            if content in (None, ""):
                continue
            path = artifacts_dir / _artifact_filename(
                action_id=str(action_id),
                artifact_key=str(key),
                artifact=artifact,
            )
            path.write_text(str(content), encoding="utf-8")
            artifact["path"] = _relative(path, run_root)
    return payload


def _export_artifacts(
    run_payload: dict[str, Any],
    artifact_keys: tuple[str, ...] | list[str],
) -> list[dict[str, Any]]:
    requested = {str(item) for item in artifact_keys if str(item or "").strip()}
    artifacts: list[dict[str, Any]] = []
    artifact_refs = dict(run_payload.get("artifact_refs", {}) or {})
    for key, ref in artifact_refs.items():
        if requested and str(key) not in requested:
            continue
        artifacts.append(
            {
                "artifact_key": str(key),
                "artifact_ref": str(ref),
                "artifact_role": _artifact_role_for_key(str(key)),
                "format": str(key),
                "media_type": _media_type_for_key(str(key)),
            }
        )
    for action_id, output in dict(run_payload.get("outputs", {}) or {}).items():
        for key, artifact in dict(dict(output or {}).get("artifacts", {}) or {}).items():
            if requested and str(key) not in requested:
                continue
            if str(key) in artifact_refs:
                continue
            if not isinstance(artifact, dict):
                continue
            artifact_ref = str(artifact.get("path") or key)
            artifacts.append(
                {
                    "action_id": str(action_id),
                    "artifact_key": str(key),
                    "artifact_ref": artifact_ref,
                    "ref": artifact_ref,
                    "artifact_role": str(artifact.get("artifact_role") or ""),
                    "format": str(artifact.get("format") or ""),
                    "media_type": str(artifact.get("media_type") or ""),
                    "feature_count": artifact.get("feature_count"),
                    "review_required": bool(artifact.get("review_required", False)),
                }
            )
    return artifacts


def _artifacts_require_review(artifacts: list[dict[str, Any]]) -> bool:
    return any(bool(item.get("review_required", False)) for item in artifacts)


def _attach_artifact_integrity(
    artifacts: list[dict[str, Any]],
    *,
    run_ref: str,
    root: Path,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for artifact in artifacts:
        row = dict(artifact)
        artifact_ref = str(row.get("artifact_ref") or row.get("ref") or "").strip()
        if not artifact_ref:
            raise ValueError("UAV export artifact is missing artifact_ref.")
        path = _resolve_artifact_ref(artifact_ref, run_ref=run_ref, root=root)
        if not path.exists() or not path.is_file():
            raise ValueError(
                f"UAV export artifact_ref does not resolve to an existing file: {artifact_ref}"
            )
        row["sha256"] = _sha256_file(path)
        row["size_bytes"] = path.stat().st_size
        rows.append(row)
    return rows


def _resolve_artifact_ref(ref: str, *, run_ref: str, root: Path) -> Path:
    text = str(ref or "").strip()
    if not text:
        raise ValueError("UAV export artifact_ref is required.")
    path = Path(text)
    root_path = root.resolve()
    if path.is_absolute():
        resolved = path.resolve()
    else:
        run_path = (root / run_ref).resolve()
        resolved = (run_path.parent / path).resolve()
    if resolved != root_path and root_path not in resolved.parents:
        raise ValueError(f"UAV export artifact_ref escapes UAV artifact root: {ref}")
    return resolved


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _artifact_filename(
    *,
    action_id: str,
    artifact_key: str,
    artifact: dict[str, Any],
) -> str:
    extension = _artifact_extension(
        str(artifact.get("format") or ""),
        str(artifact.get("media_type") or ""),
    )
    return _safe_filename(f"{action_id}__{artifact_key}{extension}")


def _artifact_extension(vector_format: str, media_type: str) -> str:
    fmt = vector_format.strip().lower()
    media = media_type.strip().lower()
    if fmt in {"geojson", "json"} or media in {"application/geo+json", "application/json"}:
        return ".geojson" if fmt == "geojson" else ".json"
    if fmt == "kml" or media == "application/vnd.google-earth.kml+xml":
        return ".kml"
    if fmt == "csv" or media == "text/csv":
        return ".csv"
    if media == "application/x-ndjson":
        return ".jsonl"
    return ".txt"


def _root_relative_run_ref(ref: str, *, run_ref: str, root: Path) -> str:
    text = str(ref or "").strip()
    if not text:
        return ""
    path = Path(text)
    if path.is_absolute():
        return _relative(path, root)
    run_path = root / run_ref
    resolved = (run_path.parent / path).resolve()
    return _relative(resolved, root)


def _run_artifact_root_ref(
    run_payload: dict[str, Any],
    run_ref: str,
    key: str,
    root: Path,
) -> str:
    ref = str(dict(run_payload.get("artifact_refs", {}) or {}).get(key) or "")
    if not ref:
        return ""
    return _root_relative_run_ref(ref, run_ref=run_ref, root=root)


def _run_artifact_refs(run_payload: dict[str, Any]) -> list[str]:
    refs = [str(value) for value in dict(run_payload.get("artifact_refs", {}) or {}).values()]
    for output in dict(run_payload.get("outputs", {}) or {}).values():
        for artifact in dict(dict(output or {}).get("artifacts", {}) or {}).values():
            if isinstance(artifact, dict) and artifact.get("path"):
                refs.append(str(artifact.get("path")))
    return refs


def _review_decision_ref(decision_id: str) -> str:
    return f"review/decisions.jsonl#{_safe_filename(decision_id)}"


def _artifact_ref(artifact: dict[str, Any]) -> dict[str, Any]:
    return {
        "artifact_role": str(artifact.get("artifact_role") or ""),
        "path": str(artifact.get("path") or ""),
        "format": str(artifact.get("format") or ""),
        "media_type": str(artifact.get("media_type") or ""),
        "feature_count": artifact.get("feature_count"),
    }


def _artifact_role_for_key(key: str) -> str:
    if key == "source_bundle":
        return "uav_source_bundle_json"
    if key == "source_inputs":
        return "uav_source_inputs_jsonl"
    if key == "telemetry":
        return "uav_telemetry_json"
    if key == "calibration":
        return "uav_calibration_json"
    if key == "report":
        return "uav_report_json"
    if key == "markup_refs":
        return "uav_markup_refs_json"
    if key == "trace":
        return "uav_trace"
    if key == "diagnostics":
        return "uav_diagnostics"
    return f"uav_{key}"


def _media_type_for_key(key: str) -> str:
    if key in {"report", "trace", "source_bundle", "telemetry", "calibration", "markup_refs"}:
        return "application/json"
    if key in {
        "diagnostics",
        "source_inputs",
        "frame_index",
        "detections",
        "segments",
        "tracks",
        "changes",
        "geo_observations",
        "quality_metrics",
    }:
        return "application/x-ndjson"
    return ""


def _safe_filename(value: str) -> str:
    return sanitize_artifact_part(value, fallback="artifact")


def _read_json_object(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid UAV CV JSON artifact: {path}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"UAV CV JSON artifact must be an object: {path}")
    return payload
