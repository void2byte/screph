from __future__ import annotations

import json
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
    _artifact_key,
    _geojson_feature,
    _geotiff_raster_content,
    _json_artifact,
    _kml_content,
    _label_trust,
    _ml_aoi_catalog_payload,
    _ml_aoi_split_ratios,
    _safe_artifact_key,
    _stac_label_catalog_payload,
    _stac_static_catalog_payload,
    _with_artifact,
)
from .step_helpers import (
    failure_result as _failure,
    geo_transform as _geo_transform,
    uav_payload as _uav_payload,
)


class UavExportGeojsonStep(UavDevExportStep):
    name = "_UavExportGeojson"
    display_name = "Export GeoJSON"
    step_type = "export_geojson"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("elements", CVDataKind.ELEMENTS, "Geo observations"),)
    output_ports = (CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "GeoJSON"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "geojson_observations"),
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
        observations = list(uav.get("geo_observations") or [])
        if not observations:
            return _failure(
                self.step_type,
                "export_geojson requires geo_observations from project_to_ground.",
                code="geo_transform_missing",
            )
        artifact_key = str(params.get("artifact_key", "geojson_observations") or "")
        review_required = bool(params.get("review_required", True))
        collection = {
            "type": "FeatureCollection",
            "features": [_geojson_feature(item) for item in observations],
        }
        content = json.dumps(collection, ensure_ascii=False, allow_nan=False)
        artifact = {
            "artifact_role": "uav_geojson",
            "format": "geojson",
            "media_type": "application/geo+json",
            "content": content,
            "review_required": review_required,
            "feature_count": len(collection["features"]),
        }
        artifacts = dict(uav.get("artifacts", {}) or {})
        artifacts[artifact_key] = artifact
        uav["artifacts"] = artifacts
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={
                "uav.export_geojson.feature_count": len(collection["features"]),
                "uav.export_geojson.review_required": review_required,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavExportMlAoiCatalogStep(UavDevExportStep):
    name = "_UavExportMlAoiCatalog"
    display_name = "Export ML AOI Catalog"
    step_type = "export_ml_aoi_catalog"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (
        CVInputPort("elements", CVDataKind.ELEMENTS, "Geo observations and labels"),
    )
    output_ports = (CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "ML AOI catalog"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "ml_aoi_catalog"),
            ParamDef("catalog_id", "Catalog id", "str", "screph-uav-ml-aoi-catalog"),
            ParamDef("train_ratio", "Train ratio", "float", 0.7),
            ParamDef("validate_ratio", "Validate ratio", "float", 0.2),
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
        observations = [
            dict(item)
            for item in list(uav.get("geo_observations") or [])
            if isinstance(item, dict)
        ]
        detections = [
            dict(item)
            for item in list(uav.get("detections") or [])
            if isinstance(item, dict)
        ]
        if not observations:
            return _failure(
                self.step_type,
                "export_ml_aoi_catalog requires geo_observations from project_to_ground.",
                code="geo_transform_missing",
            )
        if not detections:
            return _failure(
                self.step_type,
                "export_ml_aoi_catalog requires image-space detections.",
                code="uav_evidence_missing",
            )
        artifact_key = _artifact_key(params, "artifact_key", "ml_aoi_catalog")
        catalog_id = _safe_artifact_key(
            str(params.get("catalog_id", "screph-uav-ml-aoi-catalog") or "")
        )
        review_required = bool(params.get("review_required", True))
        try:
            split_ratios = _ml_aoi_split_ratios(params)
            payload = _ml_aoi_catalog_payload(
                uav,
                observations=observations,
                detections=detections,
                catalog_id=catalog_id,
                split_ratios=split_ratios,
                review_required=review_required,
            )
        except ValueError as exc:
            return _failure(
                self.step_type,
                f"export_ml_aoi_catalog could not serialize AOI metadata: {exc}",
                code="invalid_uav_action_contract",
            )
        artifact = _json_artifact(
            role="uav_ml_aoi_catalog",
            content=payload,
            review_required=review_required,
        )
        artifact["dataset_format"] = "ml_aoi_catalog"
        artifact["aoi_count"] = len(payload["aois"])
        artifact["split_counts"] = dict(payload["summary"]["split_counts"])
        artifact["training_performed_by_screph"] = False
        uav = _with_artifact(uav, artifact_key, artifact)
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={
                "uav.export_ml_aoi_catalog.aoi_count": len(payload["aois"]),
                "uav.export_ml_aoi_catalog.review_required": review_required,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavExportStacLabelCatalogStep(UavDevExportStep):
    name = "_UavExportStacLabelCatalog"
    display_name = "Export STAC Label Catalog"
    step_type = "export_stac_label_catalog"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (
        CVInputPort("elements", CVDataKind.ELEMENTS, "Geo observations and labels"),
    )
    output_ports = (
        CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "STAC label catalog"),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "stac_label_catalog"),
            ParamDef("catalog_id", "Catalog id", "str", "screph-uav-label-catalog"),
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
        observations = [
            dict(item)
            for item in list(uav.get("geo_observations") or [])
            if isinstance(item, dict)
        ]
        detections = [
            dict(item)
            for item in list(uav.get("detections") or [])
            if isinstance(item, dict)
        ]
        if not observations:
            return _failure(
                self.step_type,
                "export_stac_label_catalog requires geo_observations from project_to_ground.",
                code="geo_transform_missing",
            )
        if not detections:
            return _failure(
                self.step_type,
                "export_stac_label_catalog requires image-space detections.",
                code="uav_evidence_missing",
            )
        label_trust = _label_trust(params.get("label_trust", "unreviewed"))
        if label_trust is None:
            return _failure(
                self.step_type,
                "export_stac_label_catalog label_trust must be 'unreviewed' or 'reviewed'.",
                code="invalid_uav_action_contract",
            )
        artifact_key = _artifact_key(params, "artifact_key", "stac_label_catalog")
        catalog_id = _safe_artifact_key(
            str(params.get("catalog_id", "screph-uav-label-catalog") or "")
        )
        review_required = bool(params.get("review_required", True))
        try:
            payload = _stac_label_catalog_payload(
                uav,
                observations=observations,
                detections=detections,
                catalog_id=catalog_id,
                label_trust=label_trust,
                review_required=review_required,
            )
        except ValueError as exc:
            return _failure(
                self.step_type,
                f"export_stac_label_catalog could not serialize labels: {exc}",
                code="invalid_uav_action_contract",
            )
        artifact = _json_artifact(
            role="uav_stac_label_catalog",
            content=payload,
            review_required=review_required,
        )
        artifact["dataset_format"] = "stac_label_catalog"
        artifact["label_trust"] = label_trust
        artifact["item_count"] = len(payload["items"])
        artifact["label_asset_count"] = sum(
            len(item.get("assets", {})) for item in payload["items"]
        )
        artifact["training_performed_by_screph"] = False
        uav = _with_artifact(uav, artifact_key, artifact)
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={
                "uav.export_stac_label_catalog.item_count": len(payload["items"]),
                "uav.export_stac_label_catalog.label_asset_count": artifact[
                    "label_asset_count"
                ],
                "uav.export_stac_label_catalog.label_trust": label_trust,
                "uav.export_stac_label_catalog.review_required": review_required,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavExportStacStaticCatalogStep(UavDevExportStep):
    name = "_UavExportStacStaticCatalog"
    display_name = "Export STAC Static Catalog"
    step_type = "export_stac_static_catalog"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("elements", CVDataKind.ELEMENTS, "Geo observations"),)
    output_ports = (CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "STAC catalog"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "stac_static_catalog"),
            ParamDef("catalog_id", "Catalog id", "str", "screph-uav-static-catalog"),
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
        observations = [
            dict(item)
            for item in list(uav.get("geo_observations") or [])
            if isinstance(item, dict)
        ]
        if not observations:
            return _failure(
                self.step_type,
                "export_stac_static_catalog requires geo_observations from project_to_ground.",
                code="geo_transform_missing",
            )
        artifact_key = _artifact_key(params, "artifact_key", "stac_static_catalog")
        catalog_id = _safe_artifact_key(
            str(params.get("catalog_id", "screph-uav-static-catalog") or "")
        )
        review_required = bool(params.get("review_required", True))
        try:
            payload = _stac_static_catalog_payload(
                uav,
                observations=observations,
                catalog_id=catalog_id,
                review_required=review_required,
            )
        except ValueError as exc:
            return _failure(
                self.step_type,
                f"export_stac_static_catalog could not serialize geo observations: {exc}",
                code="invalid_uav_action_contract",
            )
        artifact = _json_artifact(
            role="uav_stac_static_catalog",
            content=payload,
            review_required=review_required,
        )
        artifact["dataset_format"] = "stac_static_catalog"
        artifact["item_count"] = len(payload["items"])
        artifact["collection_count"] = 1
        artifact["training_performed_by_screph"] = False
        uav = _with_artifact(uav, artifact_key, artifact)
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={
                "uav.export_stac_static_catalog.item_count": len(payload["items"]),
                "uav.export_stac_static_catalog.review_required": review_required,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavExportCogRasterStep(UavDevExportStep):
    name = "_UavExportCogRaster"
    display_name = "Export COG Raster"
    step_type = "export_cog_raster"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    # The export reads the validated UAV segment aggregate and frame shape;
    # it does not consume the pipeline mask channel.
    input_ports = ()
    output_ports = (
        CVOutputPort(
            "artifacts", CVDataKind.ARTIFACTS, "Cloud Optimized GeoTIFF raster"
        ),
    )

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "cog_raster"),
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
        transform = _geo_transform(uav)
        if not transform:
            return _failure(
                self.step_type,
                "export_cog_raster requires an explicit geo transform.",
                code="geo_transform_missing",
            )
        segments = [
            dict(item)
            for item in list(uav.get("segments") or [])
            if isinstance(item, dict)
        ]
        if not segments:
            return _failure(
                self.step_type,
                "export_cog_raster requires segments or masks from segment_regions.",
                code="uav_evidence_missing",
            )
        frame = dict(uav.get("frame", {}) or {})
        shape = frame.get("shape")
        if not isinstance(shape, (list, tuple)) or len(shape) < 2:
            return _failure(
                self.step_type,
                "export_cog_raster requires frame shape metadata.",
                code="invalid_uav_action_contract",
            )
        return _failure(
            self.step_type,
            (
                "export_cog_raster requires a real Cloud Optimized GeoTIFF writer "
                "(GDAL/rasterio with tiled output and overviews). "
                "The current runtime can export GeoTIFF rasters but will not label "
                "a plain TIFF as COG."
            ),
            code="uav_export_dependency_missing",
            details={
                "missing_dependency": "cog_writer",
                "accepted_backends": ["GDAL", "rasterio"],
                "fallback_step_type": "export_geotiff_raster",
            },
        )


class UavExportGeotiffRasterStep(UavDevExportStep):
    name = "_UavExportGeotiffRaster"
    display_name = "Export GeoTIFF Raster"
    step_type = "export_geotiff_raster"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    # The export reads the validated UAV segment aggregate and frame shape;
    # it does not consume the pipeline mask channel.
    input_ports = ()
    output_ports = (CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "GeoTIFF raster"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "geotiff_raster"),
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
        transform = _geo_transform(uav)
        if not transform:
            return _failure(
                self.step_type,
                "export_geotiff_raster requires an explicit geo transform.",
                code="geo_transform_missing",
            )
        segments = [
            dict(item)
            for item in list(uav.get("segments") or [])
            if isinstance(item, dict)
        ]
        if not segments:
            return _failure(
                self.step_type,
                "export_geotiff_raster requires segments or masks from segment_regions.",
                code="uav_evidence_missing",
            )
        frame = dict(uav.get("frame", {}) or {})
        shape = frame.get("shape")
        if not isinstance(shape, (list, tuple)) or len(shape) < 2:
            return _failure(
                self.step_type,
                "export_geotiff_raster requires frame shape metadata.",
                code="invalid_uav_action_contract",
            )
        artifact_key = _artifact_key(params, "artifact_key", "geotiff_raster")
        review_required = bool(params.get("review_required", True))
        try:
            content, raster_summary = _geotiff_raster_content(
                segments=segments,
                transform=transform,
                shape=shape,
            )
        except ValueError as exc:
            return _failure(
                self.step_type,
                f"export_geotiff_raster could not serialize raster: {exc}",
                code="invalid_uav_action_contract",
            )
        artifact = {
            "artifact_role": "uav_geotiff_raster",
            "format": "tif",
            "media_type": "image/tiff",
            "encoding": "base64",
            "content": content,
            "review_required": review_required,
            "dataset_format": "geotiff_raster",
            "raster_summary": raster_summary,
            "training_performed_by_screph": False,
        }
        uav = _with_artifact(uav, artifact_key, artifact)
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={
                "uav.export_geotiff_raster.segment_count": len(segments),
                "uav.export_geotiff_raster.review_required": review_required,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )


class UavExportKmlStep(UavDevExportStep):
    name = "_UavExportKml"
    display_name = "Export KML"
    step_type = "export_kml"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    terminal_in_pipeline = True
    node_family = CVNodeFamily.GENERAL
    input_ports = (CVInputPort("elements", CVDataKind.ELEMENTS, "Geo observations"),)
    output_ports = (CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "KML"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef("artifact_key", "Artifact key", "str", "kml_observations"),
            ParamDef("document_name", "Document name", "str", "UAV observations"),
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
        observations = list(uav.get("geo_observations") or [])
        if not observations:
            return _failure(
                self.step_type,
                "export_kml requires geo_observations from project_to_ground.",
                code="geo_transform_missing",
            )
        artifact_key = _artifact_key(params, "artifact_key", "kml_observations")
        review_required = bool(params.get("review_required", True))
        document_name = str(
            params.get("document_name", "UAV observations") or ""
        ).strip()
        try:
            content = _kml_content(
                observations,
                document_name=document_name or "UAV observations",
            )
        except Exception as exc:
            return _failure(
                self.step_type,
                f"export_kml could not serialize geo_observations: {exc}",
                code="invalid_uav_action_contract",
            )
        artifact = {
            "artifact_role": "uav_kml",
            "format": "kml",
            "media_type": "application/vnd.google-earth.kml+xml",
            "content": content,
            "review_required": review_required,
            "feature_count": len(observations),
        }
        uav = _with_artifact(uav, artifact_key, artifact)
        return CVResult(
            artifacts={artifact_key: artifact},
            data={"uav": uav},
            metrics={
                "uav.export_kml.feature_count": len(observations),
                "uav.export_kml.review_required": review_required,
            },
            status=CVResultStatus.OK,
            preserve_derived_payloads=True,
        )
