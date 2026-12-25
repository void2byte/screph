from __future__ import annotations

from typing import Any

from .store_artifacts import (
    _write_json_atomic,
    _read_json_object,
    _relative,
)
from .domain.markup import GroundRoboticsMarkupRefPackage
from .domain.markup import map_ground_robotics_evidence_to_markup_refs
from .domain.plans import GroundRobotCvPlan
from .domain.runs import GroundRoboticsCvRun
from .store_contracts import (
    GroundRoboticsStoredMarkupPackage,
    GroundRoboticsStoredRun,
)
from .store_helpers import (
    _coerce_plan,
    _contains_raw_sensor_payload,
    _evidence_payload_for_markup,
    _materialize_run_artifacts,
    _root_relative_run_ref,
    _write_jsonl_atomic,
)


class GroundRoboticsPersistenceMixin:
    def persist_markup_refs(
        self,
        package: GroundRoboticsMarkupRefPackage,
    ) -> GroundRoboticsStoredMarkupPackage:
        if not isinstance(package, GroundRoboticsMarkupRefPackage):
            raise TypeError(
                "Ground robotics store requires a GroundRoboticsMarkupRefPackage."
            )
        self._ensure()
        source_dir = self._source_dir(package.source_id)
        markup_refs_path = source_dir / "artifacts" / "markup_refs.json"
        if markup_refs_path.exists():
            existing = GroundRoboticsMarkupRefPackage.from_dict(
                _read_json_object(markup_refs_path)
            )
            if existing.to_dict() != package.to_dict():
                raise FileExistsError(
                    "Ground robotics markup_refs already exist with different content "
                    f"for source_id {package.source_id!r}."
                )
        else:
            _write_json_atomic(markup_refs_path, package.to_dict())
        markup_refs_ref = _relative(markup_refs_path, self.root)
        self._update_manifest(
            source_id=package.source_id, markup_refs_ref=markup_refs_ref
        )
        return GroundRoboticsStoredMarkupPackage(
            source_id=package.source_id,
            markup_refs_ref=markup_refs_ref,
        )

    def read_markup_refs(self, *, source_id: str) -> GroundRoboticsMarkupRefPackage:
        """Read the requested source, never retarget through a stale manifest."""
        expected_source_id = str(source_id or "").strip()
        package_ref = self._markup_refs_ref_for_source(source_id)
        package = GroundRoboticsMarkupRefPackage.from_dict(
            _read_json_object(self.root / package_ref)
        )
        if not expected_source_id or package.source_id != expected_source_id:
            raise ValueError(
                "Ground robotics markup refs source_id does not match requested source_id: "
                f"requested={expected_source_id!r}, stored={package.source_id!r}."
            )
        return package

    def persist_sensor_context_evidence(
        self,
        *,
        source_id: str,
        sensor_context: dict[str, Any],
    ) -> str:
        normalized_source_id = str(source_id or "").strip()
        if not normalized_source_id:
            raise ValueError("Ground robotics sensor context source_id is required.")
        payload = dict(sensor_context or {})
        payload.setdefault("schema_version", "ground-robotics-sensor-bundle.v1")
        payload.setdefault("cv_mode", "ground_robotics")
        payload.setdefault("source_id", normalized_source_id)
        if str(payload.get("cv_mode") or "") != "ground_robotics":
            raise ValueError(
                "Ground robotics sensor context cv_mode must be ground_robotics."
            )
        if str(payload.get("source_id") or "") != normalized_source_id:
            raise ValueError(
                "Ground robotics sensor context source_id does not match requested source_id."
            )
        if _contains_raw_sensor_payload(payload):
            raise ValueError(
                "raw_sensor_payload_prohibited: Ground robotics sensor context "
                "evidence must contain refs/metadata, not raw sensor payloads."
            )
        self._ensure()
        ref = self._write_source_bundle_payload(
            source_id=normalized_source_id,
            payload=payload,
        )
        self._update_manifest(
            source_id=normalized_source_id,
            markup_refs_ref="",
            source_bundle_ref=ref,
        )
        return ref

    def read_sensor_context_evidence(self, *, source_id: str) -> dict[str, Any]:
        normalized_source_id = str(source_id or "").strip()
        if not normalized_source_id:
            raise ValueError("Ground robotics sensor context source_id is required.")
        ref = self._source_bundle_ref_for_source(normalized_source_id)
        return _read_json_object(self.root / ref)

    def list_sensor_context_evidence(self) -> tuple[dict[str, Any], ...]:
        manifest = self.read_manifest()
        rows: list[dict[str, Any]] = []
        for ref in list(manifest.get("source_bundle_refs") or []):
            ref_text = str(ref or "").strip()
            if not ref_text:
                continue
            payload = _read_json_object(self.root / ref_text)
            source_id = str(payload.get("source_id") or "").strip()
            if not source_id:
                continue
            rows.append(
                {
                    "source_id": source_id,
                    "sensor_bundle_ref": ref_text,
                    "schema_version": str(payload.get("schema_version") or ""),
                    "source_kind": str(payload.get("source_kind") or ""),
                    "stream_count": len(list(payload.get("streams") or [])),
                }
            )
        return tuple(rows)

    def latest_sensor_context_evidence(self) -> tuple[str, str, dict[str, Any]]:
        manifest = self.read_manifest()
        refs = [
            str(item or "").strip()
            for item in list(manifest.get("source_bundle_refs") or [])
            if str(item or "").strip()
        ]
        for ref in reversed(refs):
            payload = _read_json_object(self.root / ref)
            source_id = str(payload.get("source_id") or "").strip()
            if source_id:
                return source_id, ref, payload
        raise ValueError(
            "Ground robotics store has no persisted sensor context evidence."
        )

    def persist_run(
        self,
        run: GroundRoboticsCvRun | dict[str, Any],
        *,
        plan: GroundRobotCvPlan | dict[str, Any] | None = None,
        source_bundle: dict[str, Any] | None = None,
    ) -> GroundRoboticsStoredRun:
        resolved_run = (
            run
            if isinstance(run, GroundRoboticsCvRun)
            else GroundRoboticsCvRun.from_dict(dict(run))
        )
        resolved_plan = _coerce_plan(plan)
        self._ensure()
        run_dir = self._run_dir(resolved_run.run_id)
        if run_dir.exists():
            raise FileExistsError(
                f"Ground robotics run {resolved_run.run_id!r} already exists."
            )

        plan_ref = self._write_plan_for_run(resolved_run, resolved_plan)
        source_bundle_ref = self._write_source_bundle_for_run(
            resolved_run,
            source_bundle=source_bundle,
        )
        temporary_run_dir = run_dir.with_name(f".{run_dir.name}.tmp")
        if temporary_run_dir.exists():
            raise RuntimeError(
                f"Ground robotics run staging directory already exists: {temporary_run_dir}"
            )
        artifacts_dir = temporary_run_dir / "artifacts"
        overlays_dir = temporary_run_dir / "overlays"
        exports_dir = temporary_run_dir / "exports"
        artifacts_dir.mkdir(parents=True)
        overlays_dir.mkdir()
        exports_dir.mkdir()

        trace_path = temporary_run_dir / "trace.json"
        diagnostics_path = temporary_run_dir / "diagnostics.jsonl"
        sync_groups_path = temporary_run_dir / "sync_groups.jsonl"
        run_path = temporary_run_dir / "run.json"

        artifact_refs = _materialize_run_artifacts(
            resolved_run,
            artifacts_dir=artifacts_dir,
            run_root=temporary_run_dir,
        )
        artifact_refs.update(resolved_run.artifact_refs)
        markup_refs = map_ground_robotics_evidence_to_markup_refs(
            _evidence_payload_for_markup(resolved_run.outputs),
            source_id=resolved_run.source_id,
            artifact_refs=artifact_refs,
        )
        markup_refs_path = artifacts_dir / "markup_refs.json"
        _write_json_atomic(markup_refs_path, markup_refs.to_dict())
        artifact_refs["markup_refs"] = _relative(markup_refs_path, temporary_run_dir)

        _write_json_atomic(
            trace_path,
            {
                "schema_version": "ground-robotics-cv-run-trace.v1",
                "cv_mode": "ground_robotics",
                "run_id": resolved_run.run_id,
                "plan_id": resolved_run.plan_id,
                "status": resolved_run.status,
                "started_at": resolved_run.started_at,
                "finished_at": resolved_run.finished_at,
                "traces": [dict(item) for item in resolved_run.traces],
            },
        )
        _write_jsonl_atomic(
            diagnostics_path,
            [dict(item) for item in resolved_run.diagnostics],
        )
        _write_jsonl_atomic(
            sync_groups_path,
            [dict(item) for item in resolved_run.sync_groups],
        )
        artifact_refs.update(
            {
                "trace": _relative(trace_path, temporary_run_dir),
                "diagnostics": _relative(diagnostics_path, temporary_run_dir),
                "sync_groups": _relative(sync_groups_path, temporary_run_dir),
            }
        )
        run_payload = resolved_run.to_dict()
        run_payload.update(
            {
                "plan_ref": plan_ref,
                "source_bundle_ref": source_bundle_ref,
                "artifact_refs": artifact_refs,
            }
        )
        _write_json_atomic(run_path, run_payload)
        temporary_run_dir.replace(run_dir)

        run_ref = _relative(run_dir / "run.json", self.root)
        root_artifact_refs = {
            key: _root_relative_run_ref(value, run_ref=run_ref, root=self.root)
            for key, value in artifact_refs.items()
            if value
        }
        markup_refs_ref = root_artifact_refs["markup_refs"]
        self._update_manifest(
            source_id=resolved_run.source_id,
            markup_refs_ref=markup_refs_ref,
            source_bundle_ref=source_bundle_ref,
            plan_ref=plan_ref,
            run_ref=run_ref,
        )
        return GroundRoboticsStoredRun(
            run_ref=run_ref,
            plan_ref=plan_ref,
            source_bundle_ref=source_bundle_ref,
            trace_ref=root_artifact_refs["trace"],
            diagnostics_ref=root_artifact_refs["diagnostics"],
            sync_groups_ref=root_artifact_refs["sync_groups"],
            markup_refs_ref=markup_refs_ref,
        )

    def list_runs(self) -> tuple[dict[str, Any], ...]:
        manifest = self.read_manifest()
        return tuple(
            _read_json_object(self.root / run_ref)
            for run_ref in list(manifest.get("runs") or [])
            if str(run_ref or "").strip()
        )

    def read_run(self, *, run_id: str) -> dict[str, Any]:
        expected = str(run_id or "").strip()
        if not expected:
            raise ValueError("Ground robotics run_id is required.")
        for payload in self.list_runs():
            if str(payload.get("run_id") or "") == expected:
                return payload
        raise ValueError(
            f"Ground robotics store references unknown run_id {expected!r}."
        )
