from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .domain.collection import (
    INDUSTRIAL_COLLECTION_LABEL_TRUST,
    IndustrialCollectionManifest,
)
from .domain.exports import IndustrialExportManifest
from .store_artifacts import (
    _relative,
    _write_json_atomic,
    _export_artifacts,
    _safe_filename,
    _read_json_object,
)
from .workflow_status import industrial_workflow_status
from ..review_targets import (
    review_targets_selected_artifacts,
)
from .store_helpers import (
    _side_effect_workflow_status,
    _root_relative_run_ref,
    _run_artifact_root_ref,
)

from .store_context import IndustrialStoreContext
from .review_repository import IndustrialReviewRepository


@dataclass(frozen=True)
class IndustrialExportRepository(IndustrialStoreContext):
    def write_export_manifest(
        self,
        *,
        run_id: str,
        artifact_keys: tuple[str, ...] | list[str] = (),
        require_review: bool = True,
        metadata: dict[str, Any] | None = None,
        allow_workflow_not_ready: bool = False,
    ) -> str:
        manifest = self.read_manifest()
        run_ref, run_payload = self._find_run_payload(run_id)
        selected_artifacts = _export_artifacts(run_payload, artifact_keys)
        if not selected_artifacts:
            raise ValueError(
                f"Industrial export manifest found no artifacts for run_id {run_id!r}."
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
                raise ValueError(
                    "review_required: Industrial export manifest requires review before export."
                )
        workflow = _side_effect_workflow_status(
            operation="export manifest write",
            allow_workflow_not_ready=allow_workflow_not_ready,
        )
        export_metadata = dict(metadata or {})
        export_metadata["workflow_status"] = dict(workflow)
        export_metadata["workflow_bypass"] = bool(
            allow_workflow_not_ready and not bool(workflow.get("workflow_ready"))
        )
        export = IndustrialExportManifest(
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
            type_catalog_id="industrial",
            metadata=export_metadata,
        )
        export_path = self._export_manifest_path()
        _write_json_atomic(export_path, export.to_dict())
        return _relative(export_path, self.layout.root)

    def read_export_manifest(self) -> IndustrialExportManifest:
        return IndustrialExportManifest.from_dict(
            _read_json_object(self._export_manifest_path())
        )

    def write_collection_manifest(
        self,
        *,
        run_id: str,
        label_trust: str = "unreviewed",
        metadata: dict[str, Any] | None = None,
        allow_workflow_not_ready: bool = False,
    ) -> str:
        trust = str(label_trust or "").strip().lower()
        if trust not in INDUSTRIAL_COLLECTION_LABEL_TRUST:
            allowed = ", ".join(sorted(INDUSTRIAL_COLLECTION_LABEL_TRUST))
            raise ValueError(
                f"Industrial collection label_trust must be one of: {allowed}."
            )
        run_ref, run_payload = self._find_run_payload(run_id)
        report_artifact_ref = str(
            dict(run_payload.get("artifact_refs", {}) or {}).get("report") or ""
        )
        if not report_artifact_ref:
            raise ValueError(
                "Industrial collection sample requires a report artifact_ref."
            )
        run_status = str(run_payload.get("status") or "").strip()
        if trust == "reviewed" and run_status != "completed":
            raise ValueError(
                "review_required: Industrial collection sample requires a completed run "
                f"before reviewed labels are usable for ML; got status {run_status!r}."
            )
        reviewed = bool(
            self._review_refs_for_artifacts(
                run_id=str(run_payload.get("run_id") or ""),
                run_ref=run_ref,
                artifact_refs=(report_artifact_ref,),
            )
        )
        if trust == "reviewed" and not reviewed:
            raise ValueError(
                "review_required: Industrial collection sample requires accepted review decision."
            )
        if trust == "reviewed":
            workflow = _side_effect_workflow_status(
                operation="reviewed collection manifest write",
                allow_workflow_not_ready=allow_workflow_not_ready,
            )
        else:
            workflow = industrial_workflow_status()
        trace_ref = _run_artifact_root_ref(
            run_payload, run_ref, "trace", self.layout.root
        )
        diagnostics_ref = _run_artifact_root_ref(
            run_payload, run_ref, "diagnostics", self.layout.root
        )
        report_ref = _run_artifact_root_ref(
            run_payload, run_ref, "report", self.layout.root
        )
        missing_refs = [
            key
            for key, value in {
                "trace_ref": trace_ref,
                "diagnostics_ref": diagnostics_ref,
                "report_ref": report_ref,
            }.items()
            if not value
        ]
        if missing_refs:
            raise ValueError(
                "Industrial collection sample is missing artifact refs: "
                + ", ".join(missing_refs)
                + "."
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
            "type_catalog_id": "industrial",
            "label_trust": trust,
            "usable_for_ml": trust == "reviewed",
            "training_performed_by_screph": False,
        }
        collection_metadata = dict(metadata or {})
        collection_metadata["workflow_status"] = dict(workflow)
        collection_metadata["workflow_bypass"] = bool(
            trust == "reviewed"
            and allow_workflow_not_ready
            and not bool(workflow.get("workflow_ready"))
        )
        collection_metadata["collection_scope"] = "collection_only"
        manifest = IndustrialCollectionManifest(
            session_id=self.session_id,
            samples=(sample,),
            metadata=collection_metadata,
        )
        path = self._collection_manifest_path()
        _write_json_atomic(path, manifest.to_dict())
        return _relative(path, self.layout.root)

    def read_collection_manifest(self) -> IndustrialCollectionManifest:
        return IndustrialCollectionManifest.from_dict(
            _read_json_object(self._collection_manifest_path())
        )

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
        for decision in IndustrialReviewRepository(
            self.layout, self.session_id
        ).list_review_decisions():
            if decision.run_id != run_id:
                continue
            if decision.run_ref and decision.run_ref != run_ref:
                continue
            review_target_matches = review_targets_selected_artifacts(
                dict(decision.metadata or {}).get("review_target"),
                artifact_refs=artifact_ref_set,
                has_markup_refs_artifact=has_markup_refs_artifact,
            )
            if (
                decision.artifact_ref not in artifact_ref_set
                and not review_target_matches
            ):
                continue
            if decision.decision != "accepted":
                continue
            accepted.append(decision.decision_id)
        return tuple(accepted)
