"""Sequence-to-Canvas presentation adapter.

Spatial results use the public ``CanvasProjectionHub`` overlay port. An
optional injected presenter may switch the application-owned Canvas layout for
two-frame inspection; this adapter still neither reads frames nor touches a
Canvas widget. Only bounded immutable workspace snapshots are accepted.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import logging
import math
from typing import Any

from ..contracts import (
    SequenceFramePairRef,
    SequenceObservationProjection,
    SequencePresentationStatus,
    SequenceTimelineSampleRef,
    SequenceWindowRef,
    SequenceWorkspaceSnapshot,
)
from screph_process.messages import translate


sequence_logger = logging.getLogger("screen_selector.cv.sequence_runtime")


@dataclass(frozen=True, slots=True)
class SequenceCanvasPresentationResult:
    """Outcome of one snapshot projection into the shared Canvas overlay seam."""

    status: str
    published: bool = False
    region_count: int = 0
    reason: str = ""


class SequenceCanvasPresentationAdapter:
    """Project bounded spatial sequence results onto the existing Canvas."""

    OVERLAY_ID = "temporal_cv"

    def __init__(
        self,
        canvas_projection_hub: object | None,
        *,
        dual_view_presenter: object | None = None,
    ) -> None:
        self._hub = canvas_projection_hub
        self._dual_view_presenter = dual_view_presenter
        self._dual_view_enabled = False
        self._dual_view_signature: tuple[object, ...] | None = None
        self._dual_view_error = ""
        self._last_signature: str | None = None
        self._last_result = SequenceCanvasPresentationResult("unbound")
        self._last_diagnostic: tuple[object, ...] | None = None

    @property
    def last_result(self) -> SequenceCanvasPresentationResult:
        return self._last_result

    @property
    def supports_dual_view(self) -> bool:
        return bool(
            callable(getattr(self._dual_view_presenter, "show", None))
            and callable(getattr(self._dual_view_presenter, "restore", None))
        )

    @property
    def dual_view_enabled(self) -> bool:
        return self._dual_view_enabled

    @property
    def dual_view_error(self) -> str:
        return self._dual_view_error

    def set_dual_view_enabled(
        self,
        enabled: bool,
        snapshot: SequenceWorkspaceSnapshot | None = None,
    ) -> bool:
        enabled = bool(enabled)
        if enabled and not self.supports_dual_view:
            self._dual_view_error = translate("CVMessages", "Двойной экран Canvas недоступен.")
            return False
        self._dual_view_enabled = enabled
        self._dual_view_signature = None
        if not enabled:
            return self.restore_single_view()
        return self._sync_dual_view(snapshot)

    def restore_single_view(self) -> bool:
        self._dual_view_signature = None
        self._dual_view_error = ""
        if not self.supports_dual_view:
            return True
        try:
            self._dual_view_presenter.restore()
        except Exception as exc:
            self._dual_view_error = str(exc)
            sequence_logger.warning(
                "Sequence Canvas dual view restore failed: error_type=%s error=%s",
                type(exc).__name__,
                str(exc).replace("\n", " ")[:512],
            )
            return False
        return True

    def apply_snapshot(
        self,
        snapshot: SequenceWorkspaceSnapshot | None,
    ) -> SequenceCanvasPresentationResult:
        """Publish one bounded snapshot, or clear the old overlay safely."""

        if self._dual_view_enabled:
            self._sync_dual_view(snapshot)
        if snapshot is None:
            return self.clear(reason="sequence snapshot is unavailable")
        presentation = snapshot.presentation
        if presentation is None:
            return self.clear(reason="sequence presentation is unavailable")
        if presentation.status in {
            SequencePresentationStatus.LOADING,
            SequencePresentationStatus.UNAVAILABLE,
            SequencePresentationStatus.FAILED,
            SequencePresentationStatus.EMPTY,
            SequencePresentationStatus.STALE,
        }:
            return self.clear(
                reason=(
                    f"sequence presentation status is "
                    f"{presentation.status.value}"
                )
            )
        if self._hub is None:
            return self._remember(
                SequenceCanvasPresentationResult(
                    "unavailable",
                    reason="Canvas projection hub is unavailable.",
                )
            )

        regions: list[dict[str, Any]] = []
        vectors: list[dict[str, Any]] = []
        for observation in presentation.active_observations:
            if not self._geometry_matches_canvas(
                observation.spatial_geometry,
                observation,
            ):
                continue
            observation_regions, observation_vectors = _spatial_geometry(
                observation
            )
            regions.extend(observation_regions)
            vectors.extend(observation_vectors)

        source_revision, context_revision = self._current_revisions()
        if source_revision is None or context_revision is None:
            return self.clear(
                reason="Canvas projection revisions are unavailable."
            )

        payload = {
            "regions": regions,
            "vectors": vectors,
            "trajectories": [],
            "ghosts": [],
            "badges": [
                {
                    "label": "sequence",
                    "state": (
                        f"{snapshot.selected_run_id} · "
                        f"frame {presentation.anchor_frame}"
                    ),
                }
            ],
            "color": "#38bdf8",
            "opacity": 0.92,
            "outline_only": True,
            "context_digest": presentation.context_digest,
            "run_id": presentation.run_id,
            "anchor_frame": presentation.anchor_frame,
            "viewport": (
                presentation.viewport_start,
                presentation.viewport_end,
            ),
        }
        signature = _stable_signature(payload, source_revision, context_revision)
        if signature == self._last_signature:
            return self._last_result

        publisher = getattr(self._hub, "publish_named_overlay", None)
        if not callable(publisher):
            return self.clear(reason="Canvas overlay publish seam is unavailable.")
        try:
            published = bool(
                publisher(
                    self.OVERLAY_ID,
                    payload,
                    scope="canonical",
                    source_revision=source_revision,
                    context_revision=context_revision,
                )
            )
        except Exception as exc:
            return self.clear(reason=f"Canvas overlay publish failed: {exc}")
        if not published:
            return self.clear(
                reason=(
                    "Canvas rejected the sequence overlay because its source "
                    "or context revision is stale."
                )
            )

        return self._remember(
            SequenceCanvasPresentationResult(
                "published" if regions or vectors else "no_geometry",
                published=True,
                region_count=len(regions),
                reason=(
                    ""
                    if regions or vectors
                    else "Active observations contain no supported spatial geometry."
                ),
            ),
            signature=signature,
        )

    def clear(
        self,
        *,
        reason: str = "",
        restore_layout: bool = False,
    ) -> SequenceCanvasPresentationResult:
        """Clear only the canonical temporal overlay owned by this adapter."""

        self._last_signature = None
        if restore_layout and self._dual_view_enabled:
            self.restore_single_view()
        if self._hub is None:
            return self._remember(
                SequenceCanvasPresentationResult("unavailable", reason=reason)
            )
        clearer = getattr(self._hub, "clear_named_overlay", None)
        source_revision, context_revision = self._current_revisions()
        if (
            not callable(clearer)
            or source_revision is None
            or context_revision is None
        ):
            return self._remember(
                SequenceCanvasPresentationResult("cleared", reason=reason)
            )
        try:
            clearer(
                self.OVERLAY_ID,
                scope="canonical",
                source_revision=source_revision,
                context_revision=context_revision,
            )
        except Exception as exc:
            return self._remember(
                SequenceCanvasPresentationResult(
                    "error",
                    reason=f"Canvas overlay clear failed: {exc}",
                )
            )
        return self._remember(
            SequenceCanvasPresentationResult("cleared", reason=reason)
        )

    def _sync_dual_view(
        self,
        snapshot: SequenceWorkspaceSnapshot | None,
    ) -> bool:
        frames = _dual_view_frames(snapshot)
        if frames is None or snapshot is None:
            self._dual_view_error = translate(
                "CVMessages",
                "Для двойного экрана нужны минимум два кадра.",
            )
            return False
        first_frame, second_frame, anchor_frame = frames
        source_revision, context_revision = self._current_revisions()
        signature = (
            snapshot.context.timeline_id,
            snapshot.context.timeline_revision,
            first_frame,
            second_frame,
            anchor_frame,
            source_revision,
            context_revision,
        )
        if signature == self._dual_view_signature:
            return not self._dual_view_error
        self._dual_view_signature = signature
        try:
            self._dual_view_presenter.show(
                frames=(first_frame, second_frame),
                anchor_frame=anchor_frame,
                timeline_id=snapshot.context.timeline_id,
                timeline_revision=snapshot.context.timeline_revision,
            )
        except Exception as exc:
            self._dual_view_signature = None
            self._dual_view_error = str(exc)
            sequence_logger.warning(
                "Sequence Canvas dual view failed: frames=%s-%s anchor=%s "
                "error_type=%s error=%s",
                first_frame,
                second_frame,
                anchor_frame,
                type(exc).__name__,
                str(exc).replace("\n", " ")[:512],
            )
            return False
        self._dual_view_error = ""
        sequence_logger.info(
            "Sequence Canvas dual view opened: frames=%s-%s anchor=%s",
            first_frame,
            second_frame,
            anchor_frame,
        )
        return True

    def _current_revisions(self) -> tuple[int | None, int | None]:
        try:
            source = int(getattr(self._hub, "source_revision"))
            context = int(getattr(self._hub, "context_revision"))
        except (TypeError, ValueError, AttributeError):
            return None, None
        if source < 0 or context < 0:
            return None, None
        return source, context

    def _geometry_matches_canvas(
        self,
        geometry: Mapping[str, Any],
        observation: SequenceObservationProjection,
    ) -> bool:
        if not isinstance(geometry, Mapping):
            return False
        space = str(
            geometry.get("coordinate_space")
            or geometry.get("space")
            or ""
        ).strip().lower()
        if space in {"canvas_image", "canvas_logical_px", "image_px"}:
            return True
        if space not in {"source_image_px", "screenshot_raw_px"}:
            return False
        if not self._source_frame_matches_canvas(observation):
            return False
        contract = geometry.get("contract")
        if not isinstance(contract, Mapping):
            contract = geometry
        source_size = _size_pair(contract.get("image_size_px"))
        context = getattr(self._hub, "current_source_context", None)
        canvas_size = _size_pair(
            getattr(context, "raw_size_px", None)
            if context is not None
            else None
        )
        return bool(
            source_size is not None
            and canvas_size is not None
            and source_size == canvas_size
        )

    def _source_frame_matches_canvas(
        self,
        observation: SequenceObservationProjection,
    ) -> bool:
        source = getattr(self._hub, "current_source", None)
        frame_ref = str(getattr(source, "frame_ref", "") or "").strip()
        source_ref = str(getattr(source, "source_ref", "") or "").strip()
        ref = observation.source_frame_ref
        expected_source = f"{ref.asset_id}@{ref.asset_revision_id}"
        expected_frame = (
            f"{expected_source}:"
            f"{'' if ref.source_frame_ordinal is None else int(ref.source_frame_ordinal)}"
        )
        if frame_ref:
            return frame_ref == expected_frame
        if source_ref:
            return (
                source_ref == expected_source
                and ref.source_frame_ordinal in {None, 0}
            )
        return False

    def _remember(
        self,
        result: SequenceCanvasPresentationResult,
        *,
        signature: str | None = None,
    ) -> SequenceCanvasPresentationResult:
        diagnostic = (
            result.status,
            result.published,
            result.region_count,
            result.reason,
        )
        if diagnostic != self._last_diagnostic:
            sequence_logger.log(
                logging.WARNING
                if result.status in {"error", "unavailable"}
                else logging.INFO,
                "Sequence Canvas projection resolved: status=%s "
                "published=%s regions=%s reason=%s",
                result.status,
                result.published,
                result.region_count,
                str(result.reason or "none").replace("\n", " ")[:512],
            )
            self._last_diagnostic = diagnostic
        self._last_result = result
        self._last_signature = signature
        return result


def _stable_signature(
    payload: Mapping[str, Any],
    source_revision: int,
    context_revision: int,
) -> str:
    return json.dumps(
        {
            "source_revision": source_revision,
            "context_revision": context_revision,
            "payload": payload,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _dual_view_frames(
    snapshot: SequenceWorkspaceSnapshot | None,
) -> tuple[int, int, int] | None:
    if snapshot is None or snapshot.context.scope is None:
        return None
    active = snapshot.active_input
    input_ref = active.input_ref if active is not None else None
    if isinstance(input_ref, SequenceFramePairRef):
        first = input_ref.reference.timeline_frame_index
        second = input_ref.target.timeline_frame_index
        return first, second, input_ref.anchor.timeline_frame_index
    if isinstance(input_ref, SequenceWindowRef):
        anchor = input_ref.anchor.timeline_frame_index
        other = input_ref.first.timeline_frame_index
        if other == anchor:
            other = input_ref.last.timeline_frame_index
        if other != anchor:
            return min(other, anchor), max(other, anchor), anchor
    if isinstance(input_ref, SequenceTimelineSampleRef):
        anchor = input_ref.timeline_frame_index
    else:
        anchor = snapshot.context.scope.anchor_frame
    scope = snapshot.context.scope
    other = anchor - 1 if anchor > scope.start_frame else anchor + 1
    if other > scope.end_frame:
        return None
    return min(other, anchor), max(other, anchor), anchor


def _spatial_geometry(
    observation: SequenceObservationProjection,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract only the typed geometry projection, never arbitrary preview."""

    payload = observation.spatial_geometry
    if not isinstance(payload, Mapping):
        return [], []
    coordinate_space = str(
        payload.get("coordinate_space")
        or payload.get("space")
        or ""
    ).strip().lower()
    if coordinate_space not in {
        "canvas_image",
        "canvas_logical_px",
        "image_px",
        "source_image_px",
        "screenshot_raw_px",
    }:
        return [], []

    if str(payload.get("kind") or "") == "overlay":
        regions = []
        for item in payload.get("regions") or ():
            if not isinstance(item, Mapping):
                continue
            bbox = _bbox(item)
            raw_outline = item.get("outline")
            outline = _outline(item)
            if bbox is None and outline is None:
                continue
            if raw_outline not in (None, (), []) and outline is None:
                continue
            if bbox is None and _bbox_from_outline(outline) is None:
                continue
            region = {
                **(
                    bbox
                    if bbox is not None
                    else _bbox_from_outline(outline)
                    or {}
                ),
                "track_id": str(
                    item.get("track_id")
                    or observation.entity_ref
                    or ""
                ),
                "label": str(
                    item.get("label")
                    or item.get("track_id")
                    or observation.entity_ref
                    or observation.output_kind
                ),
                "state": str(
                    item.get("state")
                    or observation.state
                    or "tracked"
                ),
                "confidence": (
                    item.get("confidence")
                    if item.get("confidence") is not None
                    else observation.confidence
                ),
            }
            if outline is not None:
                region["outline"] = outline
            regions.append(region)
        vectors = [
            vector
            for item in payload.get("vectors") or ()
            if isinstance(item, Mapping)
            for vector in (_vector(item),)
            if vector is not None
        ]
        return regions, vectors

    bbox = _bbox(payload)
    outline = _outline(payload)
    vector = _vector(payload)
    if bbox is None and outline is None and vector is None:
        return [], []
    if (
        payload.get("outline") not in (None, (), [])
        and outline is None
    ):
        return [], []
    if bbox is None and outline is not None and _bbox_from_outline(outline) is None:
        return [], []

    region = None
    if bbox is not None or outline is not None:
        region = {
            **(
                bbox
                if bbox is not None
                else _bbox_from_outline(outline)
                or {}
            ),
            "track_id": observation.entity_ref,
            "label": observation.entity_ref or observation.output_kind,
            "state": observation.state or "tracked",
            "confidence": observation.confidence,
        }
        if outline is not None:
            region["outline"] = outline
    return (
        [region] if region is not None else [],
        [vector] if vector is not None else [],
    )


def _bbox(payload: Mapping[str, Any]) -> dict[str, float] | None:
    candidate = payload.get("bbox") or payload.get("box") or payload.get("rect")
    if isinstance(candidate, Mapping):
        values = (
            candidate.get("x"),
            candidate.get("y"),
            candidate.get("width", candidate.get("w")),
            candidate.get("height", candidate.get("h")),
        )
    elif isinstance(candidate, (list, tuple)) and len(candidate) >= 4:
        values = candidate[:4]
    elif all(key in payload for key in ("x", "y", "width", "height")):
        values = (
            payload["x"],
            payload["y"],
            payload["width"],
            payload["height"],
        )
    else:
        return None
    try:
        x, y, width, height = (float(value) for value in values)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(value) for value in (x, y, width, height)):
        return None
    if width <= 0 or height <= 0:
        return None
    return {"x": x, "y": y, "width": width, "height": height}


def _outline(payload: Mapping[str, Any]) -> list[list[float]] | None:
    value = payload.get("outline") or payload.get("polygon")
    if not isinstance(value, (list, tuple)) or not (3 <= len(value) <= 128):
        return None
    points: list[list[float]] = []
    for point in value:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            return None
        try:
            x, y = float(point[0]), float(point[1])
        except (TypeError, ValueError):
            return None
        if not math.isfinite(x) or not math.isfinite(y):
            return None
        points.append([x, y])
    return points


def _bbox_from_outline(
    outline: list[list[float]] | None,
) -> dict[str, float] | None:
    if not outline:
        return None
    xs = [point[0] for point in outline]
    ys = [point[1] for point in outline]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if x1 <= x0 or y1 <= y0:
        return None
    return {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0}


def _vector(payload: Mapping[str, Any]) -> dict[str, float] | None:
    if not all(key in payload for key in ("x", "y", "dx", "dy")):
        return None
    try:
        x, y, dx, dy = (float(payload[key]) for key in ("x", "y", "dx", "dy"))
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(value) for value in (x, y, dx, dy)):
        return None
    if abs(dx) <= 0.0 and abs(dy) <= 0.0:
        return None
    return {"x": x, "y": y, "dx": dx, "dy": dy}


def _size_pair(value: object) -> tuple[int, int] | None:
    if not isinstance(value, Mapping):
        return None
    try:
        width = int(value.get("width", value.get("w", 0)))
        height = int(value.get("height", value.get("h", 0)))
    except (TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    return width, height
