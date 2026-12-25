from __future__ import annotations

from typing import Any, Dict, Tuple

import numpy as np

from ...methods.core.schema import Choice, ParamDef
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
    _VISDRONE_CATEGORY_IDS,
    _artifact_key,
    _coco_dataset_payload,
    _dota_obb_content,
    _json_artifact,
    _label_trust,
    _motchallenge_content,
    _visdrone_det_content,
    _visdrone_mot_content,
    _with_artifact,
)
from .step_helpers import (
    failure_result as _failure,
    frame_index_ref as _frame_index_ref,
    uav_payload as _uav_payload,
)


class UavExportCocoDatasetStep(UavDevExportStep):
    name = "_UavExportCocoDataset"
    display_name = "Export COCO Dataset"
    step_type = "export_coco_dataset"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (
        CVInputPort("detections", CVDataKind.DETECTIONS, "Image detections"),
    )
    output_ports = (CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "COCO dataset"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "coco_dataset"),
            ParamDef(
                "label_trust",
                "Label trust",
                "choice",
                "unreviewed",
                choices=(
                    Choice("unreviewed", "Unreviewed"),
                    Choice("reviewed", "Reviewed"),
                ),
            ),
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
        detections = [
            dict(item)
            for item in list(uav.get("detections") or [])
            if isinstance(item, dict)
        ]
        if not detections:
            return _failure(
                self.step_type,
                "export_coco_dataset requires reviewed or unreviewed image-space detections.",
                code="uav_evidence_missing",
            )
        label_trust = _label_trust(params.get("label_trust", "unreviewed"))
        if label_trust is None:
            return _failure(
                self.step_type,
                "export_coco_dataset label_trust must be 'unreviewed' or 'reviewed'.",
                code="invalid_uav_action_contract",
            )
        artifact_key = _artifact_key(params, "artifact_key", "coco_dataset")
        review_required = bool(params.get("review_required", True))
        payload = _coco_dataset_payload(
            uav,
            detections=detections,
            label_trust=label_trust,
            review_required=review_required,
        )
        artifact = _json_artifact(
            role="uav_coco_dataset",
            content=payload,
            review_required=review_required,
        )
        artifact["dataset_format"] = "coco"
        artifact["label_trust"] = label_trust
        artifact["annotation_count"] = len(payload["annotations"])
        artifact["image_count"] = len(payload["images"])
        uav = _with_artifact(uav, artifact_key, artifact)
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={
                "uav.export_coco_dataset.annotation_count": len(payload["annotations"]),
                "uav.export_coco_dataset.label_trust": label_trust,
                "uav.export_coco_dataset.review_required": review_required,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavExportVisdroneMotStep(UavDevExportStep):
    name = "_UavExportVisdroneMot"
    display_name = "Export VisDrone MOT"
    step_type = "export_visdrone_mot"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("elements", CVDataKind.ELEMENTS, "2D AABB tracks"),)
    output_ports = (
        CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "VisDrone MOT txt"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "visdrone_mot"),
            ParamDef(
                "label_trust",
                "Label trust",
                "choice",
                "unreviewed",
                choices=(
                    Choice("unreviewed", "Unreviewed"),
                    Choice("reviewed", "Reviewed"),
                ),
            ),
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
        tracks = [
            dict(item)
            for item in list(uav.get("tracks") or [])
            if isinstance(item, dict)
        ]
        detections = [
            dict(item)
            for item in list(uav.get("detections") or [])
            if isinstance(item, dict)
        ]
        if not tracks:
            return _failure(
                self.step_type,
                "export_visdrone_mot requires 2D tracks from track_objects.",
                code="uav_evidence_missing",
            )
        if not detections:
            return _failure(
                self.step_type,
                "export_visdrone_mot requires matching detections with AABB boxes.",
                code="uav_evidence_missing",
            )
        label_trust = _label_trust(params.get("label_trust", "unreviewed"))
        if label_trust is None:
            return _failure(
                self.step_type,
                "export_visdrone_mot label_trust must be 'unreviewed' or 'reviewed'.",
                code="invalid_uav_action_contract",
            )
        artifact_key = _artifact_key(params, "artifact_key", "visdrone_mot")
        review_required = bool(params.get("review_required", True))
        try:
            content, row_count = _visdrone_mot_content(
                uav, tracks=tracks, detections=detections
            )
        except ValueError as exc:
            return _failure(
                self.step_type,
                f"export_visdrone_mot could not serialize tracks: {exc}",
                code="invalid_uav_action_contract",
            )
        artifact = {
            "artifact_role": "uav_visdrone_mot",
            "format": "txt",
            "media_type": "text/plain",
            "content": content,
            "review_required": review_required,
            "dataset_format": "visdrone_mot",
            "label_trust": label_trust,
            "row_count": row_count,
            "frame_index_ref": _frame_index_ref(uav),
            "category_map": dict(_VISDRONE_CATEGORY_IDS),
            "training_performed_by_screph": False,
        }
        uav = _with_artifact(uav, artifact_key, artifact)
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={
                "uav.export_visdrone_mot.row_count": row_count,
                "uav.export_visdrone_mot.label_trust": label_trust,
                "uav.export_visdrone_mot.review_required": review_required,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavExportVisdroneDetStep(UavDevExportStep):
    name = "_UavExportVisdroneDet"
    display_name = "Export VisDrone DET"
    step_type = "export_visdrone_det"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (
        CVInputPort("detections", CVDataKind.DETECTIONS, "Image detections"),
    )
    output_ports = (
        CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "VisDrone DET txt"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "visdrone_det"),
            ParamDef(
                "label_trust",
                "Label trust",
                "choice",
                "unreviewed",
                choices=(
                    Choice("unreviewed", "Unreviewed"),
                    Choice("reviewed", "Reviewed"),
                ),
            ),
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
        detections = [
            dict(item)
            for item in list(uav.get("detections") or [])
            if isinstance(item, dict)
        ]
        if not detections:
            return _failure(
                self.step_type,
                "export_visdrone_det requires reviewed or unreviewed image-space detections.",
                code="uav_evidence_missing",
            )
        label_trust = _label_trust(params.get("label_trust", "unreviewed"))
        if label_trust is None:
            return _failure(
                self.step_type,
                "export_visdrone_det label_trust must be 'unreviewed' or 'reviewed'.",
                code="invalid_uav_action_contract",
            )
        artifact_key = _artifact_key(params, "artifact_key", "visdrone_det")
        review_required = bool(params.get("review_required", True))
        try:
            content, row_count = _visdrone_det_content(detections)
        except ValueError as exc:
            return _failure(
                self.step_type,
                f"export_visdrone_det could not serialize detections: {exc}",
                code="invalid_uav_action_contract",
            )
        artifact = {
            "artifact_role": "uav_visdrone_det",
            "format": "txt",
            "media_type": "text/plain",
            "content": content,
            "review_required": review_required,
            "dataset_format": "visdrone_det",
            "label_trust": label_trust,
            "row_count": row_count,
            "category_map": dict(_VISDRONE_CATEGORY_IDS),
            "training_performed_by_screph": False,
        }
        uav = _with_artifact(uav, artifact_key, artifact)
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={
                "uav.export_visdrone_det.row_count": row_count,
                "uav.export_visdrone_det.label_trust": label_trust,
                "uav.export_visdrone_det.review_required": review_required,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavExportDotaObbStep(UavDevExportStep):
    name = "_UavExportDotaObb"
    display_name = "Export DOTA OBB"
    step_type = "export_dota_obb"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (
        CVInputPort("detections", CVDataKind.DETECTIONS, "Image detections"),
    )
    output_ports = (CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "DOTA label txt"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "dota_obb"),
            ParamDef(
                "label_trust",
                "Label trust",
                "choice",
                "unreviewed",
                choices=(
                    Choice("unreviewed", "Unreviewed"),
                    Choice("reviewed", "Reviewed"),
                ),
            ),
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
        detections = [
            dict(item)
            for item in list(uav.get("detections") or [])
            if isinstance(item, dict)
        ]
        if not detections:
            return _failure(
                self.step_type,
                "export_dota_obb requires reviewed or unreviewed image-space detections.",
                code="uav_evidence_missing",
            )
        label_trust = _label_trust(params.get("label_trust", "unreviewed"))
        if label_trust is None:
            return _failure(
                self.step_type,
                "export_dota_obb label_trust must be 'unreviewed' or 'reviewed'.",
                code="invalid_uav_action_contract",
            )
        artifact_key = _artifact_key(params, "artifact_key", "dota_obb")
        review_required = bool(params.get("review_required", True))
        try:
            content, row_count = _dota_obb_content(detections)
        except ValueError as exc:
            return _failure(
                self.step_type,
                f"export_dota_obb could not serialize detections: {exc}",
                code="invalid_uav_action_contract",
            )
        artifact = {
            "artifact_role": "uav_dota_obb",
            "format": "txt",
            "media_type": "text/plain",
            "content": content,
            "review_required": review_required,
            "dataset_format": "dota_obb",
            "label_trust": label_trust,
            "row_count": row_count,
            "geometry_source": "aabb_bbox_as_obb",
            "training_performed_by_screph": False,
        }
        uav = _with_artifact(uav, artifact_key, artifact)
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={
                "uav.export_dota_obb.row_count": row_count,
                "uav.export_dota_obb.label_trust": label_trust,
                "uav.export_dota_obb.review_required": review_required,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavExportMotchallengeTracksStep(UavDevExportStep):
    name = "_UavExportMotchallengeTracks"
    display_name = "Export MOTChallenge Tracks"
    step_type = "export_motchallenge_tracks"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("elements", CVDataKind.ELEMENTS, "2D AABB tracks"),)
    output_ports = (
        CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "MOTChallenge txt"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "motchallenge_tracks"),
            ParamDef(
                "label_trust",
                "Label trust",
                "choice",
                "unreviewed",
                choices=(
                    Choice("unreviewed", "Unreviewed"),
                    Choice("reviewed", "Reviewed"),
                ),
            ),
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
        tracks = [
            dict(item)
            for item in list(uav.get("tracks") or [])
            if isinstance(item, dict)
        ]
        detections = [
            dict(item)
            for item in list(uav.get("detections") or [])
            if isinstance(item, dict)
        ]
        if not tracks:
            return _failure(
                self.step_type,
                "export_motchallenge_tracks requires 2D tracks from track_objects.",
                code="uav_evidence_missing",
            )
        if not detections:
            return _failure(
                self.step_type,
                "export_motchallenge_tracks requires matching detections with AABB boxes.",
                code="uav_evidence_missing",
            )
        label_trust = _label_trust(params.get("label_trust", "unreviewed"))
        if label_trust is None:
            return _failure(
                self.step_type,
                "export_motchallenge_tracks label_trust must be 'unreviewed' or 'reviewed'.",
                code="invalid_uav_action_contract",
            )
        artifact_key = _artifact_key(params, "artifact_key", "motchallenge_tracks")
        review_required = bool(params.get("review_required", True))
        try:
            content, row_count = _motchallenge_content(
                uav, tracks=tracks, detections=detections
            )
        except ValueError as exc:
            return _failure(
                self.step_type,
                f"export_motchallenge_tracks could not serialize tracks: {exc}",
                code="invalid_uav_action_contract",
            )
        artifact = {
            "artifact_role": "uav_motchallenge_tracks",
            "format": "txt",
            "media_type": "text/plain",
            "content": content,
            "review_required": review_required,
            "dataset_format": "motchallenge",
            "label_trust": label_trust,
            "row_count": row_count,
            "frame_index_ref": _frame_index_ref(uav),
            "training_performed_by_screph": False,
        }
        uav = _with_artifact(uav, artifact_key, artifact)
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={
                "uav.export_motchallenge_tracks.row_count": row_count,
                "uav.export_motchallenge_tracks.label_trust": label_trust,
                "uav.export_motchallenge_tracks.review_required": review_required,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )
