from __future__ import annotations

from typing import Any, Dict, List

from screen_selector.selector.domain.features import ImagePrimitiveFeature
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.persistence.serializers import (
    FEATURE_SCHEMA_VERSION,
    image_primitive_feature_to_dict,
    project_image_primitive_feature_dict,
)


class FeatureOutputProjectionBuilder:
    """Builds explicit feature export/projection views from canonical runtime data."""

    def __init__(self, *, canvas_controller) -> None:
        self.canvas_controller = canvas_controller

    def build(
        self,
        *,
        output_profile: Dict[str, Any] | None = None,
        capture_context: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        profile = dict(output_profile or {})
        context = dict(capture_context or {})
        source_payload = self.feature_source_from_capture_context(context)

        projected_features: List[Dict[str, Any]] = []
        features_map = getattr(self.canvas_controller, "features_map", None)
        if isinstance(features_map, dict):
            for feature_obj in features_map.values():
                if not isinstance(feature_obj, ImagePrimitiveFeature):
                    continue
                projected_features.append(
                    self.build_for_feature(
                        feature_obj,
                        output_profile=profile,
                        capture_context=context,
                        source_payload=source_payload,
                    )
                )

        payload: Dict[str, Any] = {
            "schema_version": FEATURE_SCHEMA_VERSION,
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "feature_schema_version_numeric": 2,
            "projection_kind": "feature_output",
            "feature_output_profile": dict(profile),
            "coordinate_contract": self.coordinate_contract(context),
            "capture_context": dict(context),
            "image_features": projected_features,
        }
        return payload

    @staticmethod
    def build_for_feature(
        feature_obj: ImagePrimitiveFeature | None,
        *,
        output_profile: Dict[str, Any] | None = None,
        capture_context: Dict[str, Any] | None = None,
        source_payload: Dict[str, str] | None = None,
    ) -> Dict[str, Any]:
        if not isinstance(feature_obj, ImagePrimitiveFeature):
            return {}
        feature_data = image_primitive_feature_to_dict(feature_obj)
        context = dict(capture_context or {})
        # Coordinate presentation may use the requested context. Provenance
        # still belongs to this feature, including when another frame is open.
        if source_payload and "source" not in feature_data:
            feature_data["source"] = dict(source_payload)
        return project_image_primitive_feature_dict(
            feature_data,
            dict(output_profile or {}),
            context,
        )

    @staticmethod
    def feature_source_from_capture_context(
        capture_context: Dict[str, Any] | None,
    ) -> Dict[str, str]:
        context = dict(capture_context or {})
        screenshot_id = str(
            context.get("source_screenshot_id")
            or context.get("screenshot_id")
            or ""
        )
        source_hash = str(
            context.get("source_image_hash")
            or context.get("source_image_sha256")
            or ""
        )
        source_ref = str(
            context.get("source_image_ref")
            or context.get("base_screenshot_path")
            or ""
        )
        source_image_id = str(context.get("primary_source_image_id") or "").strip()
        raw_sources = context.get("source_images")
        if not source_image_id and isinstance(raw_sources, list) and raw_sources:
            first_source = raw_sources[0]
            if isinstance(first_source, dict):
                source_image_id = str(first_source.get("id") or "").strip()
        if not any((screenshot_id, source_hash, source_ref)):
            return {}
        return {
            "source_image_id": source_image_id,
            "screenshot_id": screenshot_id,
            "source_image_sha256": source_hash,
            "source_image_ref": source_ref,
        }

    @staticmethod
    def coordinate_contract(capture_context: Dict[str, Any] | None) -> Dict[str, Any]:
        return CanvasImageContext.from_capture_context(
            capture_context,
        ).coordinate_contract()
