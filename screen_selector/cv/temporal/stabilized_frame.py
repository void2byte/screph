"""On-demand stabilized-frame rendering from source pixels and persisted transforms."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.cv.artifacts_2d import FrameTransform2D
from screen_selector.cv.result_store.temporal_store import RunFreshnessStatus
from vision.cv_algorithms.sparse_motion import warp_with_forward_transform

from .contracts import TemporalObservation


@dataclass(frozen=True, slots=True)
class StabilizedFrameRenderResult:
    image: np.ndarray
    state: str
    stabilized: bool
    source_frame_ref: SourceFrameRef
    correction_transform: FrameTransform2D | None
    valid_rect: dict[str, float] | None
    issue_code: str = ""
    badge: str = ""
    read_only: bool = True
    sampleability: str = "not_sampleable"


class StabilizedFrameRenderer:
    def render(
        self,
        image: np.ndarray,
        observation: TemporalObservation,
        *,
        expected_source_frame_ref: SourceFrameRef | None = None,
    ) -> StabilizedFrameRenderResult:
        source = np.asarray(image)
        if source.size == 0 or source.ndim not in (2, 3):
            raise ValueError("Stabilized frame source image is invalid")
        if observation.output_kind != "uav_stabilization_transform":
            raise ValueError("Observation is not a UAV stabilization transform")
        if (
            expected_source_frame_ref is not None
            and observation.source_frame_ref != expected_source_frame_ref
        ):
            raise ValueError("stabilized_frame_selection_stale")
        payload = dict(observation.payload)
        state = str(payload.get("state") or "invalid")
        if state == "invalid":
            issue = dict(payload.get("issue") or {})
            code = str(issue.get("code") or "invalid_stabilization")
            return StabilizedFrameRenderResult(
                source.copy(), state, False, observation.source_frame_ref, None, None,
                issue_code=code, badge=f"Not stabilized: {code}",
            )
        raw_transform = payload.get("correction_transform")
        if not isinstance(raw_transform, dict):
            raise ValueError("stabilized_frame_correction_missing")
        transform = FrameTransform2D.from_data(raw_transform)
        if not transform.valid or transform.direction != "source_to_target":
            raise ValueError("stabilized_frame_correction_invalid")
        if transform.source_frame_ref != observation.source_frame_ref.to_dict():
            raise ValueError("stabilized_frame_transform_identity_mismatch")
        expected_size = (source.shape[1], source.shape[0])
        if transform.source_size != expected_size:
            raise ValueError("stabilized_frame_source_geometry_mismatch")
        rendered = warp_with_forward_transform(
            source, transform, transform.target_size, border_mode="constant"
        )
        valid_rect = payload.get("valid_rect")
        return StabilizedFrameRenderResult(
            rendered,
            state,
            True,
            observation.source_frame_ref,
            transform,
            None if not isinstance(valid_rect, dict) else {
                key: float(valid_rect[key]) for key in ("x", "y", "width", "height")
            },
            badge="Warm-up" if state == "warmup" else "Stabilized",
        )


class StabilizedFrameResolver:
    def __init__(
        self,
        query_service,
        frame_loader: Callable[[SourceFrameRef], np.ndarray],
        *,
        renderer: StabilizedFrameRenderer | None = None,
    ) -> None:
        self._query = query_service
        self._frame_loader = frame_loader
        self._renderer = renderer or StabilizedFrameRenderer()

    def resolve(
        self,
        run_id: str,
        source_frame_ref: SourceFrameRef,
        *,
        current_revisions: dict[str, str],
    ) -> StabilizedFrameRenderResult:
        freshness = self._query.evaluate_freshness(run_id, current_revisions)
        if freshness is not RunFreshnessStatus.CURRENT:
            raise ValueError(f"stabilized_frame_run_{freshness.value}")
        observations = tuple(
            item for item in self._query.query_frame(run_id, source_frame_ref)
            if item.output_kind == "uav_stabilization_transform"
        )
        if len(observations) != 1:
            raise ValueError("stabilized_frame_observation_missing_or_ambiguous")
        image = self._frame_loader(source_frame_ref)
        if not isinstance(image, np.ndarray):
            raise ValueError("stabilized_frame_source_unavailable")
        return self._renderer.render(
            image, observations[0], expected_source_frame_ref=source_frame_ref
        )


__all__ = [
    "StabilizedFrameRenderResult",
    "StabilizedFrameRenderer",
    "StabilizedFrameResolver",
]
