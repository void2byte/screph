from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .adapters.mcap_writer import (
    GroundRoboticsMcapWriterBackend,
)
from .domain.exports import (
    GroundRoboticsExportManifest,
)
from .store_artifacts import (
    _review_ids_from_export,
    _control_like_export_artifact,
    _write_json_atomic,
    _read_json_object,
    _relative,
    _safe_filename,
)
from .domain.plans import GroundRobotCvPlan
from .domain.runs import GroundRoboticsCvRun
from .export_repository import GroundRoboticsExportMixin
from .persistence_repository import GroundRoboticsPersistenceMixin
from .review_repository import GroundRoboticsReviewMixin
from .store_helpers import (
    _append_unique,
    _minimal_plan_payload,
    _validate_plan_sensor_bundle_for_run,
)

GROUND_ROBOTICS_SESSION_SCHEMA = "ground-robotics-session.v1"


@dataclass(frozen=True)
class GroundRoboticsMarkupStore(
    GroundRoboticsPersistenceMixin,
    GroundRoboticsExportMixin,
    GroundRoboticsReviewMixin,
):
    root: Path
    session_id: str
    mcap_writer_backend: GroundRoboticsMcapWriterBackend | None = None

    @classmethod
    def at(
        cls,
        root: str | Path,
        *,
        session_id: str,
        mcap_writer_backend: GroundRoboticsMcapWriterBackend | None = None,
    ) -> "GroundRoboticsMarkupStore":
        normalized_session_id = str(session_id or "").strip()
        if not normalized_session_id:
            raise ValueError("Ground robotics store session_id is required.")
        return cls(
            root=Path(root),
            session_id=normalized_session_id,
            mcap_writer_backend=mcap_writer_backend,
        )

    def read_manifest(self) -> dict[str, Any]:
        path = self._manifest_path()
        if not path.exists():
            return {
                "schema_version": GROUND_ROBOTICS_SESSION_SCHEMA,
                "session_id": self.session_id,
                "cv_mode": "ground_robotics",
                "sources": [],
                "source_bundle_refs": [],
                "plans": [],
                "runs": [],
                "markup_refs_by_source": {},
            }
        manifest = _read_json_object(path)
        if str(manifest.get("schema_version") or "") != GROUND_ROBOTICS_SESSION_SCHEMA:
            raise ValueError(
                "Ground robotics session manifest has an unsupported schema_version."
            )
        if str(manifest.get("session_id") or "") != self.session_id:
            raise ValueError(
                "Ground robotics store session_id does not match the existing manifest."
            )
        return manifest

    def _ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "sources").mkdir(exist_ok=True)
        (self.root / "inputs").mkdir(exist_ok=True)
        (self.root / "telemetry").mkdir(exist_ok=True)
        (self.root / "calibration").mkdir(exist_ok=True)
        (self.root / "plans").mkdir(exist_ok=True)
        (self.root / "runs").mkdir(exist_ok=True)
        (self.root / "review").mkdir(exist_ok=True)
        (self.root / "exports").mkdir(exist_ok=True)
        (self.root / "collection").mkdir(exist_ok=True)

    def _manifest_path(self) -> Path:
        return self.root / "session_manifest.json"

    def _export_manifest_path(self) -> Path:
        return self.root / "exports" / "export_manifest.json"

    def _export_projection_manifest_path(self) -> Path:
        return self.root / "exports" / "projection_manifest.json"

    def _review_decisions_path(self) -> Path:
        return self.root / "review" / "decisions.jsonl"

    def _source_dir(self, source_id: str) -> Path:
        normalized = str(source_id or "").strip()
        if not normalized:
            raise ValueError("Ground robotics source_id is required.")
        return self.root / "sources" / _safe_filename(normalized)

    def _run_dir(self, run_id: str) -> Path:
        normalized = str(run_id or "").strip()
        if not normalized:
            raise ValueError("Ground robotics run_id is required.")
        return self.root / "runs" / _safe_filename(normalized)

    def _plan_path(self, plan_id: str) -> Path:
        normalized = str(plan_id or "").strip()
        if not normalized:
            raise ValueError("Ground robotics plan_id is required.")
        return self.root / "plans" / _safe_filename(f"{normalized}.json")

    def _markup_refs_ref_for_source(self, source_id: str) -> str:
        manifest = self.read_manifest()
        refs = dict(manifest.get("markup_refs_by_source", {}) or {})
        normalized = str(source_id or "").strip()
        ref = str(refs.get(normalized) or "").strip()
        if not ref:
            raise ValueError(
                f"Ground robotics store references unknown source_id {normalized!r}."
            )
        return ref

    def _source_bundle_ref_for_source(self, source_id: str) -> str:
        manifest = self.read_manifest()
        normalized = str(source_id or "").strip()
        for ref in list(manifest.get("source_bundle_refs") or []):
            ref_text = str(ref or "").strip()
            if not ref_text:
                continue
            try:
                payload = _read_json_object(self.root / ref_text)
            except ValueError:
                continue
            if str(payload.get("source_id") or "").strip() == normalized:
                return ref_text
        raise ValueError(
            f"Ground robotics store references unknown source bundle for source_id {normalized!r}."
        )

    def source_bundle_ref_for_source(self, source_id: str) -> str:
        """Return the manifest-backed ref without rebuilding it from an external id."""

        return self._source_bundle_ref_for_source(source_id)

    def _write_plan_for_run(
        self,
        run: GroundRoboticsCvRun,
        plan: GroundRobotCvPlan | None,
    ) -> str:
        plan_path = self._plan_path(run.plan_id)
        payload = plan.to_dict() if plan is not None else _minimal_plan_payload(run)
        if str(payload.get("plan_id") or "") != run.plan_id:
            raise ValueError(
                "Ground robotics persisted plan_id does not match run plan_id."
            )
        _validate_plan_sensor_bundle_for_run(payload, run)
        if plan_path.exists():
            existing = _read_json_object(plan_path)
            if existing != payload:
                raise FileExistsError(
                    f"Ground robotics plan {run.plan_id!r} already exists with "
                    "different content."
                )
        else:
            _write_json_atomic(plan_path, payload)
        return _relative(plan_path, self.root)

    def _write_source_bundle_for_run(
        self,
        run: GroundRoboticsCvRun,
        *,
        source_bundle: dict[str, Any] | None,
    ) -> str:
        payload = dict(source_bundle or {})
        payload.setdefault("schema_version", "ground-robotics-sensor-bundle.v1")
        payload.setdefault("cv_mode", "ground_robotics")
        payload.setdefault("source_id", run.source_id)
        if source_bundle is None:
            payload.setdefault("source_bundle_ref", run.source_bundle_ref)
            payload.setdefault("inputs", [dict(item) for item in run.inputs])
        if str(payload.get("source_id") or "") != run.source_id:
            raise ValueError(
                "Ground robotics source bundle source_id does not match run source_id."
            )
        return self._write_source_bundle_payload(
            source_id=run.source_id,
            payload=payload,
        )

    def _write_source_bundle_payload(
        self,
        *,
        source_id: str,
        payload: dict[str, Any],
    ) -> str:
        source_dir = self._source_dir(source_id)
        source_bundle_path = source_dir / "sensor_bundle.json"
        if source_bundle_path.exists():
            existing = _read_json_object(source_bundle_path)
            if existing != payload:
                raise FileExistsError(
                    "Ground robotics source bundle already exists with different "
                    f"content for source_id {source_id!r}."
                )
        else:
            _write_json_atomic(source_bundle_path, payload)
        return _relative(source_bundle_path, self.root)

    def _update_manifest(
        self,
        *,
        source_id: str,
        markup_refs_ref: str,
        source_bundle_ref: str = "",
        plan_ref: str = "",
        run_ref: str = "",
    ) -> None:
        current = self.read_manifest()
        source_ids = list(current.get("sources") or [])
        if source_id not in source_ids:
            source_ids.append(source_id)
        refs = dict(current.get("markup_refs_by_source", {}) or {})
        if str(markup_refs_ref or "").strip():
            refs[source_id] = markup_refs_ref
        source_bundle_refs = _append_unique(
            tuple(str(item) for item in list(current.get("source_bundle_refs") or [])),
            (source_bundle_ref,),
        )
        plan_refs = _append_unique(
            tuple(str(item) for item in list(current.get("plans") or [])),
            (plan_ref,),
        )
        run_refs = _append_unique(
            tuple(str(item) for item in list(current.get("runs") or [])),
            (run_ref,),
        )
        manifest = {
            "schema_version": GROUND_ROBOTICS_SESSION_SCHEMA,
            "session_id": self.session_id,
            "cv_mode": "ground_robotics",
            "sources": source_ids,
            "source_bundle_refs": list(source_bundle_refs),
            "plans": list(plan_refs),
            "runs": list(run_refs),
            "markup_refs_by_source": refs,
            "type_catalog_id": "ground_robotics",
        }
        _write_json_atomic(self._manifest_path(), manifest)

    def _validate_export_manifest_for_write(
        self,
        export: GroundRoboticsExportManifest,
    ) -> None:
        if export.session_id != self.session_id:
            raise ValueError(
                "Ground robotics export manifest session_id does not match "
                "the store session_id."
            )
        if export.type_catalog_id != "ground_robotics":
            raise ValueError(
                "Ground robotics export manifest type_catalog_id must be "
                "'ground_robotics'."
            )
        run_ref, run_payload = self._find_run_payload(export.run_id)
        if export.run_ref != run_ref:
            raise ValueError(
                "Ground robotics export manifest run_ref does not match persisted "
                "run_id."
            )
        expected_plan_ref = str(run_payload.get("plan_ref") or "").strip()
        if expected_plan_ref and export.plan_ref != expected_plan_ref:
            raise ValueError(
                "Ground robotics export manifest plan_ref does not match persisted "
                "run plan_ref."
            )
        if not export.markup_refs_ref:
            raise ValueError(
                "Ground robotics export manifest markup_refs_ref is required."
            )
        manifest = self.read_manifest()
        known_source_bundle_refs = {
            str(item or "").strip()
            for item in list(manifest.get("source_bundle_refs") or [])
            if str(item or "").strip()
        }
        if export.sensor_bundle_ref not in known_source_bundle_refs:
            raise ValueError(
                "Ground robotics export manifest sensor_bundle_ref is not known "
                "to the store session."
            )
        source_refs = {
            str(item or "").strip()
            for item in list(export.source_refs or ())
            if str(item or "").strip()
        }
        unknown_source_refs = sorted(source_refs - known_source_bundle_refs)
        if unknown_source_refs:
            raise ValueError(
                "Ground robotics export manifest source_refs are not known "
                "to the store session: " + ", ".join(unknown_source_refs) + "."
            )
        if export.sensor_bundle_ref not in source_refs:
            raise ValueError(
                "Ground robotics export manifest source_refs must include "
                "sensor_bundle_ref."
            )
        markup_refs_by_source = {
            str(source_id or "").strip(): str(ref or "").strip()
            for source_id, ref in dict(
                manifest.get("markup_refs_by_source", {}) or {}
            ).items()
            if str(source_id or "").strip() and str(ref or "").strip()
        }
        known_markup_refs = set(markup_refs_by_source.values())
        if export.markup_refs_ref not in known_markup_refs:
            raise ValueError(
                "Ground robotics export manifest markup_refs_ref is not known "
                "to the store session."
            )
        if not (self.root / export.markup_refs_ref).exists():
            raise ValueError(
                "Ground robotics export manifest markup_refs_ref does not exist."
            )
        if export.publishes_control:
            raise ValueError(
                "control_action_prohibited: Ground robotics export manifest "
                "must not publish control outputs."
            )
        control_artifact = _control_like_export_artifact(export.artifacts)
        if control_artifact is not None:
            raise ValueError(
                "control_action_prohibited: Ground robotics export manifest "
                f"contains a prohibited control-like artifact: {control_artifact}."
            )
        if export.review_required:
            export_source_id = next(
                (
                    source_id
                    for source_id, ref in markup_refs_by_source.items()
                    if ref == export.markup_refs_ref
                ),
                "",
            )
            accepted_decisions_by_id = {
                decision.decision_id: decision
                for decision in self.list_review_decisions()
                if decision.decision == "accepted"
            }
            requested_ids = _review_ids_from_export(export)
            if not requested_ids:
                raise ValueError(
                    "review_required: Ground robotics export manifest requires "
                    "accepted review decision refs before export."
                )
            missing = sorted(requested_ids - set(accepted_decisions_by_id))
            if missing:
                raise ValueError(
                    "review_required: Ground robotics export manifest references "
                    "missing or non-accepted review decisions: "
                    + ", ".join(missing)
                    + "."
                )
            wrong_source = sorted(
                decision_id
                for decision_id in requested_ids
                if accepted_decisions_by_id[decision_id].source_id != export_source_id
            )
            if wrong_source:
                raise ValueError(
                    "review_required: Ground robotics export manifest references "
                    "accepted review decisions for a different source_id: "
                    + ", ".join(wrong_source)
                    + "."
                )

    def _find_run_payload(self, run_id: str) -> tuple[str, dict[str, Any]]:
        expected = str(run_id or "").strip()
        if not expected:
            raise ValueError("Ground robotics run_id is required.")
        manifest = self.read_manifest()
        for run_ref in list(manifest.get("runs") or []):
            ref = str(run_ref or "").strip()
            if not ref:
                continue
            payload = _read_json_object(self.root / ref)
            if str(payload.get("run_id") or "") == expected:
                return ref, payload
        raise ValueError(
            f"Ground robotics store references unknown run_id {expected!r}."
        )
