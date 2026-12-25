from __future__ import annotations

from typing import Any, Dict, Tuple

import numpy as np

from ...methods.core.nodes import (
    TypedCVMethod,
)
from ...methods.core.schema import ParamDef
from ...methods.core.schema_helpers import defaults_from_schema
from ...methods.core.types import (
    CVDataKind,
    CVNodeFamily,
    CVOutputPort,
    CVResult,
    CVResultStatus,
)
from ..domain.markup import map_uav_run_to_markup_refs
from ..domain.runs import UavCvRun
from .algorithm_helpers import (
    _text_param,
)
from .step_helpers import (
    failure_result as _failure,
    uav_payload as _uav_payload,
)


class UavMapToMarkupStep(TypedCVMethod):
    name = "_UavMapToMarkup"
    display_name = "Map UAV Evidence To Markup"
    step_type = "map_to_markup"
    category = "uav"
    pipeline_only = True
    supports_ui = False
    node_family = CVNodeFamily.GENERAL
    input_ports = ()
    output_ports = (CVOutputPort("artifacts", CVDataKind.ARTIFACTS, "Markup refs"),)

    def get_params_schema(self, panel) -> Tuple[ParamDef, ...]:
        return (
            ParamDef(
                "detections_ref",
                "Detections artifact ref",
                "str",
                "artifacts/detections.jsonl",
            ),
            ParamDef(
                "segments_ref",
                "Segments artifact ref",
                "str",
                "artifacts/segments.jsonl",
            ),
            ParamDef(
                "tracks_ref", "Tracks artifact ref", "str", "artifacts/tracks.jsonl"
            ),
            ParamDef(
                "changes_ref", "Changes artifact ref", "str", "artifacts/changes.jsonl"
            ),
            ParamDef(
                "geo_observations_ref",
                "Geo observations artifact ref",
                "str",
                "artifacts/geo_observations.jsonl",
            ),
            ParamDef(
                "quality_metrics_ref",
                "Quality metrics artifact ref",
                "str",
                "artifacts/quality_metrics.jsonl",
            ),
            ParamDef("fail_on_empty", "Fail on empty", "bool", False),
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
                "map_to_markup requires UAV state from previous UAV steps.",
                code="uav_state_missing",
            )
        run_id = str(uav.get("run_id") or "").strip()
        plan_id = str(uav.get("plan_id") or "").strip()
        action_id = str(uav.get("action_id") or "").strip()
        if not run_id or not plan_id or not action_id:
            return _failure(
                self.step_type,
                "map_to_markup requires run_id, plan_id and action_id in UAV state.",
                code="uav_markup_context_missing",
                details={
                    "run_id": run_id,
                    "plan_id": plan_id,
                    "action_id": action_id,
                },
            )

        artifact_refs = {
            "detections": _text_param(params, "detections_ref"),
            "segments": _text_param(params, "segments_ref"),
            "tracks": _text_param(params, "tracks_ref"),
            "changes": _text_param(params, "changes_ref"),
            "geo_observations": _text_param(params, "geo_observations_ref"),
            "quality_metrics": _text_param(params, "quality_metrics_ref"),
        }
        transient_run = UavCvRun(
            run_id=run_id,
            plan_id=plan_id,
            status="draft",
            outputs={
                action_id: {
                    "data": {
                        "uav": uav,
                    }
                }
            },
        )
        try:
            package = map_uav_run_to_markup_refs(
                transient_run,
                artifact_refs={
                    key: value for key, value in artifact_refs.items() if value
                },
            )
        except Exception as exc:
            return _failure(
                self.step_type,
                f"map_to_markup failed to build UAV markup refs: {exc}",
                code="uav_markup_mapping_failed",
            )

        payload = package.to_dict()
        uav["markup_refs"] = payload
        candidate_count = int(payload.get("summary", {}).get("candidate_count") or 0)
        if candidate_count <= 0 and bool(params.get("fail_on_empty", False)):
            return _failure(
                self.step_type,
                "map_to_markup produced no markup candidates.",
                code="uav_markup_candidates_empty",
            )
        return CVResult(
            data={
                "uav": uav,
                "markup_refs": payload,
            },
            artifacts={
                "markup_refs": payload,
            },
            metrics={
                "uav.map_to_markup.candidate_count": candidate_count,
                "uav.map_to_markup.type_catalog_id": payload.get("type_catalog_id", ""),
            },
            status=CVResultStatus.OK if candidate_count else CVResultStatus.OK_EMPTY,
            preserve_derived_payloads=True,
        )


__all__ = [
    "UavMapToMarkupStep",
]
