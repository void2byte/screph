from __future__ import annotations

from typing import Any, Dict, Tuple

import numpy as np

from ...methods.core.nodes import TypedCVMethod
from ...methods.core.schema import ParamDef
from ...methods.core.schema_helpers import defaults_from_schema
from ...methods.core.types import (
    CVDataKind,
    CVInputPort,
    CVNodeFamily,
    CVOutputPort,
    CVResult,
    CVResultStatus,
)
from .export_base import UavDevExportStep
from .export_payloads import (
    _artifact_key,
    _csv_content,
    _detection_rows,
    _geo_observation_rows,
    _json_artifact,
    _quality_report_payload,
    _safe_artifact_key,
    _track_rows,
    _uav_summary,
    _with_artifact,
)
from .step_helpers import (
    failure_result as _failure,
    quality_rows as _quality_rows,
    uav_payload as _uav_payload,
)


class UavExportCsvTablesStep(UavDevExportStep):
    name = "_UavExportCsvTables"
    display_name = "Export CSV Tables"
    step_type = "export_csv_tables"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("metrics", CVDataKind.METRICS, "UAV evidence"),)
    output_ports = (CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "CSV tables"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_prefix", "Artifact prefix", "str", "uav"),
            ParamDef("include_empty_tables", "Include empty tables", "bool", False),
            ParamDef("review_required", "Review required", "bool", True),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save: bool = False) -> CVResult:
        return self.run_as_step(roi_img, params, {}, panel=panel)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        uav = _uav_payload(state)
        include_empty = bool(params.get("include_empty_tables", False))
        review_required = bool(params.get("review_required", True))
        prefix = _safe_artifact_key(str(params.get("artifact_prefix", "uav") or "uav"))
        table_specs = {
            "detections": _detection_rows(uav),
            "tracks": _track_rows(uav),
            "geo_observations": _geo_observation_rows(uav),
            "quality_metrics": _quality_rows(uav),
        }
        artifacts: dict[str, dict[str, Any]] = {}
        for table_name, rows in table_specs.items():
            if not rows and not include_empty:
                continue
            artifact_key = f"{prefix}_{table_name}_csv"
            content = _csv_content(rows)
            artifacts[artifact_key] = {
                "artifact_role": f"uav_{table_name}_csv",
                "format": "csv",
                "media_type": "text/csv",
                "content": content,
                "review_required": review_required,
                "row_count": len(rows),
                "table": table_name,
            }
        if not artifacts:
            return _failure(
                self.step_type,
                "export_csv_tables requires detections, tracks, geo_observations, or quality rows.",
                code="uav_evidence_missing",
            )
        for key, artifact in artifacts.items():
            uav = _with_artifact(uav, key, artifact)
        return CVResult(
            artifacts=artifacts,
            data={"uav": uav},
            metrics={
                "uav.export_csv_tables.table_count": len(artifacts),
                "uav.export_csv_tables.review_required": review_required,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavEmitResultStep(TypedCVMethod):
    name = "_UavEmitResult"
    display_name = "Emit UAV Result"
    step_type = "emit_result"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("metrics", CVDataKind.METRICS, "UAV result"),)
    output_ports = (CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "Result artifact"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (ParamDef("result_key", "Result key", "str", "uav_result"),)

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save: bool = False) -> CVResult:
        return self.run_as_step(roi_img, params, {}, panel=panel)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        key = str(params.get("result_key", "uav_result") or "uav_result")
        uav = _uav_payload(state)
        return CVResult(
            artifacts={key: uav},
            data={"uav": uav},
            metrics={"uav.emit_result.key": key},
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavExportQualityReportStep(UavDevExportStep):
    name = "_UavExportQualityReport"
    display_name = "Export Quality Report"
    step_type = "export_quality_report"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("metrics", CVDataKind.METRICS, "Frame quality"),)
    output_ports = (CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "Quality report"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "quality_report"),
            ParamDef("review_required", "Review required", "bool", False),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save: bool = False) -> CVResult:
        return self.run_as_step(roi_img, params, {}, panel=panel)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        uav = _uav_payload(state)
        quality_rows = _quality_rows(uav)
        if not quality_rows:
            return _failure(
                self.step_type,
                "export_quality_report requires quality rows from quality_check.",
                code="uav_evidence_missing",
            )
        artifact_key = _artifact_key(params, "artifact_key", "quality_report")
        review_required = bool(params.get("review_required", False))
        report = _quality_report_payload(
            uav,
            quality_rows=quality_rows,
            review_required=review_required,
        )
        artifact = _json_artifact(
            role="uav_quality_report",
            content=report,
            review_required=review_required,
        )
        artifact["row_count"] = len(quality_rows)
        artifact["passed_count"] = report["summary"]["passed"]
        artifact["failed_count"] = report["summary"]["failed"]
        uav = _with_artifact(uav, artifact_key, artifact)
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={
                "uav.export_quality_report.row_count": len(quality_rows),
                "uav.export_quality_report.passed": report["summary"]["passed"],
                "uav.export_quality_report.failed": report["summary"]["failed"],
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavExportRunManifestStep(UavDevExportStep):
    name = "_UavExportRunManifest"
    display_name = "Export Run Manifest"
    step_type = "export_run_manifest"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("metrics", CVDataKind.METRICS, "UAV run state"),)
    output_ports = (CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "Run manifest"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "run_manifest"),
            ParamDef("review_required", "Review required", "bool", True),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save: bool = False) -> CVResult:
        return self.run_as_step(roi_img, params, {}, panel=panel)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        uav = _uav_payload(state)
        if not uav:
            return _failure(
                self.step_type,
                "export_run_manifest requires UAV runtime state.",
                code="uav_context_missing",
            )
        artifact_key = _artifact_key(params, "artifact_key", "run_manifest")
        review_required = bool(params.get("review_required", True))
        manifest = {
            "schema_version": "uav-terminal-run-manifest.v1",
            "cv_mode": "uav",
            "mission_id": str(uav.get("mission_id") or ""),
            "plan_id": str(uav.get("plan_id") or ""),
            "run_id": str(uav.get("run_id") or ""),
            "action_id": str(uav.get("action_id") or ""),
            "action_type": str(uav.get("action_type") or ""),
            "source_bundle": dict(uav.get("source_bundle", {}) or {}),
            "frame": dict(uav.get("frame", {}) or {}),
            "summary": _uav_summary(uav),
            "artifact_keys": sorted(dict(uav.get("artifacts", {}) or {}).keys()),
            "review_required": review_required,
            "terminal_side_effect": "export_run_manifest",
        }
        artifact = _json_artifact(
            role="uav_run_manifest",
            content=manifest,
            review_required=review_required,
        )
        uav = _with_artifact(uav, artifact_key, artifact)
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={"uav.export_run_manifest.artifact_key": artifact_key},
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavExportTerminalReportStep(UavDevExportStep):
    name = "_UavExportTerminalReport"
    display_name = "Export Terminal Report"
    step_type = "export_terminal_report"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("metrics", CVDataKind.METRICS, "UAV evidence"),)
    output_ports = (CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "Terminal report"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "terminal_report"),
            ParamDef("review_required", "Review required", "bool", True),
        )

    def get_default_params(self, panel) -> Dict[str, Any]:
        return defaults_from_schema(self.get_params_schema(panel))

    def run(self, panel, roi_img, params, *, force_save: bool = False) -> CVResult:
        return self.run_as_step(roi_img, params, {}, panel=panel)

    def run_as_step(
        self,
        img: np.ndarray,
        params: Dict[str, Any],
        state: Dict[str, Any],
        *,
        panel=None,
    ) -> CVResult:
        uav = _uav_payload(state)
        summary = _uav_summary(uav)
        if not any(
            summary[key]
            for key in ("detections", "tracks", "geo_observations", "quality_rows")
        ):
            return _failure(
                self.step_type,
                "export_terminal_report requires UAV evidence rows.",
                code="uav_evidence_missing",
            )
        artifact_key = _artifact_key(params, "artifact_key", "terminal_report")
        review_required = bool(params.get("review_required", True))
        report = {
            "schema_version": "uav-terminal-report.v1",
            "cv_mode": "uav",
            "mission_id": str(uav.get("mission_id") or ""),
            "plan_id": str(uav.get("plan_id") or ""),
            "run_id": str(uav.get("run_id") or ""),
            "action_id": str(uav.get("action_id") or ""),
            "summary": summary,
            "review_required": review_required,
            "terminal_side_effect": "export_terminal_report",
        }
        artifact = _json_artifact(
            role="uav_terminal_report",
            content=report,
            review_required=review_required,
        )
        uav = _with_artifact(uav, artifact_key, artifact)
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={
                "uav.export_terminal_report.detections": summary["detections"],
                "uav.export_terminal_report.geo_observations": summary[
                    "geo_observations"
                ],
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )
