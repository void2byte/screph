"""Route the main CV ROI panel to the active canvas presentation material."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import hashlib
import json
import logging
import re
from typing import Any, Mapping

import cv2
import numpy as np
from PySide6.QtCore import QObject, QRect, QRectF, Signal
from PySide6.QtGui import QImage

from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.result_store.execution_recipe import CVExecutionRecipeGraph
from screen_selector.cv.result_store.execution_recipe import CVRecipeInputSource
from screen_selector.cv.utils.roi import qimage_to_numpy_bgr
from screen_selector.selector.application.canvas.presentations.pixel_source_resolver import (
    CanvasPixelLayer,
    CanvasPixelSourceResolver,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationKind,
    CanvasPresentationSampleability,
    CanvasPresentationStatus,
)
from screen_selector.selector.domain.canvas_duplicate_settings import (
    CanvasCropSourceMode,
)
from screen_selector.selector.domain.selection_area import (
    is_geometry_only_selection_area,
)
from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1
from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.shared.selection_context import SelectionContextToken

logger = logging.getLogger(__name__)


ROI_INPUT_TOKEN_SCHEMA_VERSION = "canvas-roi-input.v1"
_STABLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")


def _source_split_group_id_or_empty(value: object) -> str:
    if value in (None, ""):
        return ""
    if type(value) is not str or _STABLE_ID_RE.fullmatch(value) is None:
        raise ValueError("Canvas source_split_group_id must be a stable identifier")
    return value


def _capture_timeline_placement_or_none(source_context: object) -> dict[str, Any] | None:
    metadata = getattr(source_context, "metadata", None)
    candidate = (
        dict(metadata).get("capture_timeline_placement")
        if isinstance(metadata, Mapping)
        else None
    )
    if not isinstance(candidate, Mapping):
        return None
    source_ref = candidate.get("source_frame_ref")
    try:
        placement = {
            "timeline_id": str(candidate["timeline_id"]).strip(),
            "timeline_revision": int(candidate["timeline_revision"]),
            "clip_id": str(candidate["clip_id"]).strip(),
            "timeline_frame_index": int(candidate["timeline_frame_index"]),
            "source_frame_ref": {
                "asset_id": str(source_ref["asset_id"]).strip(),
                "asset_revision_id": str(source_ref["asset_revision_id"]).strip(),
                **{
                    key: source_ref[key]
                    for key in (
                        "source_frame_ordinal",
                        "pts_ns",
                        "duration_ns",
                        "member_revision_id",
                    )
                    if key in source_ref
                },
            },
        }
    except (KeyError, TypeError, ValueError):
        return None
    if (
        not placement["timeline_id"]
        or not placement["clip_id"]
        or placement["timeline_revision"] < 0
        or placement["timeline_frame_index"] < 0
        or not placement["source_frame_ref"]["asset_id"]
        or not placement["source_frame_ref"]["asset_revision_id"]
    ):
        return None
    return placement


@dataclass(frozen=True, slots=True)
class RoiInputToken:
    """Pixel identity for one active, sampleable presentation material.

    Descriptor ``content_revision`` and processing draft revision are deliberately
    absent: neither changes the applied pixels.  Material/applied revisions do.
    """

    canonical_source_ref: str
    source_revision: int
    context_revision: int
    pane_id: str
    presentation_id: str
    presentation_kind: str
    material_revision: int
    applied_pipeline_revision: int
    execution_recipe_hash: str
    material_kind: str
    pixel_format: str
    geometry: tuple[int, int]
    material_space: str
    mapping_ref: str = "identity"
    canonical_source_sha256: str = ""
    canonical_source_split_group_id: str = ""
    schema_version: str = ROI_INPUT_TOKEN_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not self.canonical_source_ref:
            raise ValueError("ROI input token requires canonical_source_ref")
        if not self.pane_id or not self.presentation_id:
            raise ValueError("ROI input token requires pane and presentation identity")
        if (
            min(
                int(self.source_revision),
                int(self.context_revision),
                int(self.material_revision),
                int(self.applied_pipeline_revision),
            )
            < 0
        ):
            raise ValueError("ROI input revisions must be non-negative")
        if len(tuple(self.geometry)) != 2 or min(int(v) for v in self.geometry) <= 0:
            raise ValueError("ROI input geometry must be positive width/height")
        object.__setattr__(
            self,
            "canonical_source_split_group_id",
            _source_split_group_id_or_empty(self.canonical_source_split_group_id),
        )

    @property
    def derived(self) -> bool:
        return self.presentation_kind == CanvasPresentationKind.PROCESSED_RASTER.value

    @property
    def stable_key(self) -> str:
        return "|".join(
            str(value)
            for value in (
                self.canonical_source_ref,
                self.source_revision,
                self.context_revision,
                self.pane_id,
                self.presentation_id,
                self.presentation_kind,
                self.material_revision,
                self.applied_pipeline_revision,
                self.execution_recipe_hash,
                self.material_kind,
                self.pixel_format,
                self.geometry[0],
                self.geometry[1],
                self.material_space,
                self.mapping_ref,
                self.canonical_source_split_group_id,
            )
        )

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["geometry"] = list(self.geometry)
        return payload

    @classmethod
    def from_value(cls, value: object) -> "RoiInputToken | None":
        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping) or not value:
            return None
        data = dict(value)
        data["geometry"] = tuple(data.get("geometry", ()))
        return cls(**data)


@dataclass(frozen=True, slots=True)
class RoiSourceDescriptor:
    available: bool
    pane_id: str = ""
    presentation_id: str = ""
    presentation_label: str = ""
    token: RoiInputToken | None = None
    code: str = ""
    message: str = ""


class CanvasRoiSourceRouter(QObject):
    """Resolve main-panel inputs from the exact material of the active pane."""

    input_changed = Signal(object)

    _SUPPORTED_KINDS = {
        CanvasPresentationKind.SOURCE,
        CanvasPresentationKind.PROCESSED_RASTER,
    }
    _SUPPORTED_PIXEL_FORMATS = {
        "bgr8",
        "rgb8",
        "rgba8",
        "bgra8",
        "gray8",
        "u8",
    }

    def __init__(
        self,
        *,
        main_window: Any,
        workspace: Any,
        presentation_controller: Any,
        pixel_source_resolver=None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._main_window = main_window
        self._workspace = workspace
        self._presentations = presentation_controller
        self._pixel_sources = pixel_source_resolver or CanvasPixelSourceResolver(
            source_provider=lambda: getattr(
                getattr(self._main_window, "canvas_controller", None),
                "image_source",
                None,
            ),
            frame_provider=presentation_controller.frame,
        )
        self._panel = None
        self._descriptor = RoiSourceDescriptor(False, code="not_bound")
        self._stable_key = ""

        workspace.active_pane_changed.connect(lambda _pane: self.refresh())
        workspace.layout_changed.connect(lambda _layout: self.refresh())
        workspace_committed = getattr(workspace, "workspace_committed", None)
        if workspace_committed is not None:
            workspace_committed.connect(lambda _envelope: self.refresh())
        crop_mode_changed = getattr(workspace, "crop_source_mode_changed", None)
        if crop_mode_changed is not None:
            crop_mode_changed.connect(lambda *_args: self.refresh())
        presentation_controller.assignment_changed.connect(
            lambda _pane_id, _presentation_id: self.refresh()
        )
        presentation_controller.frame_changed.connect(
            lambda _presentation_id, _frame: self.refresh()
        )
        presentation_controller.presentation_updated.connect(
            lambda _spec: self.refresh()
        )
        presentation_controller.presentation_removed.connect(
            lambda _presentation_id: self.refresh()
        )
        canvas = getattr(main_window, "canvas_controller", None)
        selection_changed = getattr(canvas, "selection_subject_changed", None)
        if selection_changed is not None:
            selection_changed.connect(self._on_selection_subject_changed)

    @property
    def descriptor(self) -> RoiSourceDescriptor:
        return self._descriptor

    def bind_panel(self, panel: Any) -> None:
        self._panel = panel
        panel.roi_source_router = self
        refresh_point_prompt_policy = getattr(
            panel,
            "refresh_point_prompt_policy",
            None,
        )
        if callable(refresh_point_prompt_policy) and not bool(
            getattr(panel, "_point_prompt_policy_router_connected", False)
        ):
            self.input_changed.connect(refresh_point_prompt_policy)
            panel._point_prompt_policy_router_connected = True
        request_auto_recalculate = getattr(
            panel,
            "request_auto_recalculate_result",
            None,
        )
        if callable(request_auto_recalculate) and not bool(
            getattr(panel, "_auto_recalculate_router_connected", False)
        ):
            self.input_changed.connect(request_auto_recalculate)
            panel._auto_recalculate_router_connected = True
        self.refresh(initial=True)
        if callable(refresh_point_prompt_policy):
            refresh_point_prompt_policy()

    def refresh(self, *, initial: bool = False) -> RoiSourceDescriptor:
        previous = self._descriptor
        descriptor = self._resolve_descriptor()
        new_key = (
            descriptor.token.stable_key
            if descriptor.token is not None
            else (
                f"blocked:{descriptor.pane_id}:{descriptor.presentation_id}:{descriptor.code}"
            )
        )
        changed = new_key != self._stable_key
        self._descriptor = descriptor
        self._update_panel_status(descriptor)
        if changed:
            self._stable_key = new_key
            if not initial:
                self._invalidate_previous_input(previous)
            self.input_changed.emit(descriptor)
        return descriptor

    def selection_context_token(self, panel: Any) -> SelectionContextToken:
        base = self._canonical_selection_context(panel)
        token = self._descriptor.token
        if token is None or not token.derived:
            return base
        return replace(
            base,
            frame_ref=(
                f"presentation:{token.presentation_id}:"
                f"material:{token.material_revision}:"
                f"applied:{token.applied_pipeline_revision}:pane:{token.pane_id}"
            ),
        )

    def capture_selected_roi(self, panel: Any) -> CVPanelInputSnapshot | None:
        descriptor = self.refresh()
        if not descriptor.available or descriptor.token is None:
            self._set_panel_error(panel, descriptor.code, descriptor.message)
            return None
        element = self._selected_element()
        if element is None:
            self._set_panel_error(
                panel,
                "selected_element_missing",
                "Select an image-backed canvas element before running ROI CV.",
            )
            return None
        if is_geometry_only_selection_area(element):
            self._set_panel_error(
                panel,
                "selection_area_geometry_only",
                "CV ROI cannot be cropped from a geometry-only selection area.",
            )
            return None
        geometry = getattr(element, "geometry_v1", None)
        rect = QRect(element.x1, element.y1, element.width, element.height)
        properties = getattr(element, "properties", {}) or {}
        stroke_width = 1.0
        if isinstance(properties, Mapping):
            try:
                stroke_width = max(
                    1.0,
                    float(properties.get("geometry_stroke_width_px", 1.0) or 1.0),
                )
            except (TypeError, ValueError):
                stroke_width = 1.0
        return self._snapshot_for_rect(
            panel,
            descriptor,
            rect,
            geometry=geometry if isinstance(geometry, GeometryV1) else None,
            geometry_stroke_width=stroke_width,
        )

    def capture_active_region_draft(
        self,
        panel: Any,
    ) -> CVPanelInputSnapshot | None:
        descriptor = self.refresh()
        if not descriptor.available or descriptor.token is None:
            self._set_panel_error(panel, descriptor.code, descriptor.message)
            return None
        canvas = getattr(self._main_window, "canvas_controller", None)
        draft = None
        owner_controller = None
        for controller_name in ("element_controller", "feature_controller"):
            candidate = getattr(canvas, controller_name, None)
            current = getattr(candidate, "region_draft", None)
            if current is not None:
                draft = current
                owner_controller = candidate
                break
        if draft is None or owner_controller is None:
            self._set_panel_error(
                panel,
                "active_region_draft_missing",
                "Draw an active transient region before using point-prompt ROI scope.",
            )
            return None
        from screen_selector.selector.ui.canvas.interaction.creation_support import (
            region_draft_is_current,
        )

        if not region_draft_is_current(owner_controller, draft):
            self._set_panel_error(
                panel,
                "active_region_draft_stale",
                "The transient region no longer belongs to the active pane/source.",
            )
            return None
        bounds = draft.bounds
        if bounds is None:
            self._set_panel_error(
                panel,
                "active_region_draft_empty",
                "The transient region has no sampleable bounds.",
            )
            return None
        snapshot = self._snapshot_for_rect(
            panel,
            descriptor,
            QRectF(
                bounds.left,
                bounds.top,
                bounds.width,
                bounds.height,
            ),
        )
        if snapshot is None:
            return None
        return replace(
            snapshot,
            scope_token={
                "kind": "region_draft",
                "draft_id": draft.draft_id,
                "draft_revision": draft.revision,
                "pane_id": draft.context.owner.pane_id,
                "interaction_lease_id": draft.context.owner.interaction_lease_id,
                "source_revision_token": draft.context.source_revision_token,
            },
        )

    def capture_full_image(self, panel: Any) -> CVPanelInputSnapshot | None:
        descriptor = self.refresh()
        token = descriptor.token
        if (
            not descriptor.available
            or token is None
            or token.presentation_kind != CanvasPresentationKind.SOURCE.value
            or str(getattr(self._workspace, "layout_mode", ""))
            != str(getattr(self._workspace, "SINGLE_LAYOUT", "single"))
        ):
            self._set_panel_error(
                panel,
                "full_image_requires_single_source",
                "Full-image CV is available only in the single Source presentation.",
            )
            return None
        width, height = token.geometry
        return self._snapshot_for_rect(
            panel,
            descriptor,
            QRectF(0.0, 0.0, float(width), float(height)),
        )

    def capture_full_material(self, panel: Any) -> CVPanelInputSnapshot | None:
        """Inspect the complete ROI source without changing the main CV scope.

        Unlike full-image execution, inspection may use the exact IMAGE of an
        eligible processed pane. Descriptor validation still rejects thumbnails,
        masks, stale material and unsupported mappings without Source fallback.
        """
        descriptor = self.refresh()
        if not descriptor.available or descriptor.token is None:
            self._set_panel_error(panel, descriptor.code, descriptor.message)
            return None
        width, height = descriptor.token.geometry
        return self._snapshot_for_rect(
            panel, descriptor, QRectF(0.0, 0.0, float(width), float(height)),
        )

    def _resolve_descriptor(self) -> RoiSourceDescriptor:
        crop_source_mode = CanvasCropSourceMode.normalize(
            getattr(
                self._workspace,
                "crop_source_mode",
                CanvasCropSourceMode.ACTIVE_PANE.value,
            )
        )
        if crop_source_mode is CanvasCropSourceMode.CANONICAL_SOURCE:
            pane_id = str(
                getattr(self._workspace, "PRIMARY_PANE_ID", "primary") or "primary"
            )
            presentation_id = str(
                getattr(self._presentations, "SOURCE_PRESENTATION_ID", "source")
                or "source"
            )
        else:
            pane = self._workspace.active_pane()
            pane_id = str(getattr(pane, "pane_id", "") or "")
            presentation_id = str(self._presentations.assignment(pane_id) or "")
        spec = self._presentations.spec(presentation_id)
        frame = self._presentations.frame(presentation_id)
        label = str(getattr(spec, "label", presentation_id) or presentation_id)

        def blocked(code: str, message: str) -> RoiSourceDescriptor:
            return RoiSourceDescriptor(
                False,
                pane_id=pane_id,
                presentation_id=presentation_id,
                presentation_label=label,
                code=code,
                message=message,
            )

        if not pane_id or spec is None or frame is None:
            return blocked(
                "presentation_unavailable",
                "The active canvas presentation is unavailable.",
            )
        if spec.kind not in self._SUPPORTED_KINDS:
            return blocked(
                "presentation_not_roi_sampleable",
                "ROI CV accepts only Source or a processed IMAGE presentation; "
                "display, mask and comparison views are not pixel inputs.",
            )
        if frame.status is not CanvasPresentationStatus.READY:
            return blocked(
                "presentation_not_ready",
                f"The active presentation is {frame.status.value}; ROI CV is blocked.",
            )
        if (
            frame.sampleability is not CanvasPresentationSampleability.EXACT_IMAGE
            or str(frame.material_kind or "").lower() != "image"
            or frame.material_payload is None
        ):
            return blocked(
                "presentation_exact_image_required",
                "The active presentation does not expose an exact IMAGE material.",
            )
        material_resolution = self._pixel_sources.resolve(
            CanvasPixelLayer.MATERIAL,
            presentation_id=presentation_id,
        )
        if not material_resolution.available:
            return blocked(
                material_resolution.error_code or "presentation_material_unavailable",
                material_resolution.error_message
                or "The active presentation material is unavailable.",
            )
        source_frame = self._presentations.frame(
            self._presentations.SOURCE_PRESENTATION_ID
        )
        if (
            source_frame is None
            or source_frame.status is not CanvasPresentationStatus.READY
        ):
            return blocked(
                "canonical_source_unavailable",
                "The canonical source material is unavailable.",
            )
        if (
            tuple(frame.geometry) != tuple(source_frame.geometry)
            or str(spec.mapping_ref or "") != "identity"
            or str(spec.source_space or "") != str(spec.presentation_space or "")
            or str(frame.material_space or "") != str(source_frame.material_space or "")
        ):
            return blocked(
                "presentation_mapping_unsupported",
                "ROI CV currently requires identity mapping and exact source geometry.",
            )
        pixel_format = str(frame.pixel_format or "").lower()
        if pixel_format not in self._SUPPORTED_PIXEL_FORMATS:
            return blocked(
                "presentation_pixel_format_unsupported",
                f"Unsupported ROI pixel format: {pixel_format or 'unknown'}.",
            )

        ancestor = dict(frame.execution_recipe or {})
        recipe_hash = str(frame.execution_recipe_hash or "")
        applied_revision = int(frame.applied_pipeline_revision or 0)
        if spec.kind is CanvasPresentationKind.PROCESSED_RASTER:
            if not ancestor or not recipe_hash or applied_revision <= 0:
                return blocked(
                    "presentation_recipe_unavailable",
                    "Processed pixels have no immutable applied recipe lineage.",
                )
            try:
                recipe = CVExecutionRecipeGraph.from_dict(ancestor)
            except (TypeError, ValueError, KeyError, json.JSONDecodeError):
                return blocked(
                    "presentation_recipe_invalid",
                    "The applied presentation recipe is invalid.",
                )
            if recipe.recipe_hash != recipe_hash:
                return blocked(
                    "presentation_recipe_hash_mismatch",
                    "The applied presentation recipe does not match its material.",
                )
            if any(
                item.source is not CVRecipeInputSource.CANONICAL_SOURCE
                for item in recipe.inputs
            ):
                return blocked(
                    "presentation_recipe_not_self_contained",
                    "Nested presentation lineage is not yet self-contained; "
                    "ROI CV will not emit a partially reproducible recipe.",
                )

        canvas_controller = getattr(self._main_window, "canvas_controller", None)
        image_source = getattr(
            canvas_controller,
            "image_source",
            None,
        )
        source_context = getattr(image_source, "context", None)
        canonical_source_sha256 = _canonical_sha256_or_empty(
            getattr(source_context, "source_image_sha256", "")
        )
        canonical_source_ref = str(
            spec.canonical_source_ref
            or getattr(image_source, "source_ref", "")
            or getattr(source_context, "source_image_ref", "")
            or getattr(canvas_controller, "source_fingerprint", "")
            or canonical_source_sha256
            or ""
        ).strip()
        if not canonical_source_ref:
            return blocked(
                "canonical_source_identity_unavailable",
                "ROI processing requires a stable source reference or SHA-256.",
            )
        try:
            canonical_source_split_group_id = _source_split_group_id_or_empty(
                dict(getattr(source_context, "metadata", {}) or {}).get(
                    "source_split_group_id"
                )
            )
        except ValueError as exc:
            return blocked("source_split_group_invalid", str(exc))
        token = RoiInputToken(
            canonical_source_ref=canonical_source_ref,
            source_revision=int(frame.source_revision),
            context_revision=int(frame.context_revision),
            pane_id=pane_id,
            presentation_id=presentation_id,
            presentation_kind=spec.kind.value,
            material_revision=int(frame.material_revision),
            applied_pipeline_revision=applied_revision,
            execution_recipe_hash=recipe_hash,
            material_kind="image",
            pixel_format=pixel_format,
            geometry=tuple(int(value) for value in frame.geometry),
            material_space=str(frame.material_space or ""),
            mapping_ref=str(spec.mapping_ref or ""),
            canonical_source_sha256=canonical_source_sha256,
            canonical_source_split_group_id=canonical_source_split_group_id,
        )
        return RoiSourceDescriptor(
            True,
            pane_id=pane_id,
            presentation_id=presentation_id,
            presentation_label=label,
            token=token,
        )

    def _snapshot_for_rect(
        self,
        panel: Any,
        descriptor: RoiSourceDescriptor,
        rect: Any,
        *,
        geometry: GeometryV1 | None = None,
        geometry_stroke_width: float = 1.0,
    ) -> CVPanelInputSnapshot | None:
        token = descriptor.token
        frame = self._presentations.frame(descriptor.presentation_id)
        if token is None or frame is None or rect is None:
            self._set_panel_error(
                panel, "roi_geometry_missing", "ROI geometry is unavailable."
            )
            return None
        if self._resolve_descriptor().token != token:
            self._set_panel_error(
                panel,
                "presentation_input_changed",
                "The active presentation changed while capturing ROI pixels.",
            )
            return None
        material_resolution = self._pixel_sources.resolve(
            CanvasPixelLayer.MATERIAL,
            presentation_id=descriptor.presentation_id,
        )
        if (
            not material_resolution.available
            or material_resolution.material_revision != token.material_revision
        ):
            self._set_panel_error(
                panel,
                material_resolution.error_code or "presentation_input_changed",
                material_resolution.error_message
                or "The active presentation material changed while capturing ROI pixels.",
            )
            return None
        crop_rect = (
            QRectF(rect)
            .toAlignedRect()
            .intersected(QRect(0, 0, token.geometry[0], token.geometry[1]))
        )
        if crop_rect.isEmpty():
            self._set_panel_error(
                panel, "roi_outside_image", "ROI does not intersect the image."
            )
            return None
        try:
            material = self._material_to_bgr(
                material_resolution.payload,
                token.pixel_format,
                expected_geometry=token.geometry,
            )
        except (TypeError, ValueError, RuntimeError) as exc:
            self._set_panel_error(panel, "presentation_material_invalid", str(exc))
            return None
        x, y, width, height = (
            crop_rect.x(),
            crop_rect.y(),
            crop_rect.width(),
            crop_rect.height(),
        )
        roi = np.ascontiguousarray(material[y : y + height, x : x + width]).copy()
        if roi.size <= 0:
            self._set_panel_error(panel, "roi_pixels_empty", "ROI pixels are empty.")
            return None
        roi_shape_mask = None
        geometry_payload: dict[str, Any] = {}
        if geometry is not None:
            try:
                mask_rows = geometry.rasterize(
                    width,
                    height,
                    offset=(float(x), float(y)),
                    stroke_width=float(geometry_stroke_width),
                )
                roi_shape_mask = np.frombuffer(b"".join(mask_rows), dtype=np.uint8).reshape(height, width)
            except (TypeError, ValueError) as exc:
                self._set_panel_error(panel, "roi_geometry_invalid", str(exc))
                return None
            if not np.any(roi_shape_mask):
                self._set_panel_error(
                    panel,
                    "roi_geometry_empty",
                    "The selected geometry does not cover any source pixels.",
                )
                return None
            roi_shape_mask = np.where(roi_shape_mask > 0, 255, 0).astype(np.uint8)
            if geometry.kind is not GeometryKind.RECT:
                roi = np.where(roi_shape_mask[:, :, None] > 0, roi, 0).astype(
                    roi.dtype,
                    copy=False,
                )
            geometry_payload = geometry.to_payload()
        setattr(panel, "last_roi_error", {})
        ancestor = dict(frame.execution_recipe or {}) if token.derived else {}
        selection_context = self._canonical_selection_context(panel).to_dict()
        roi_token = token.to_dict()
        canvas_controller = getattr(self._main_window, "canvas_controller", None)
        image_source = getattr(canvas_controller, "image_source", None)
        capture_timeline_placement = _capture_timeline_placement_or_none(
            getattr(image_source, "context", None)
        )
        if capture_timeline_placement is not None:
            roi_token["capture_timeline_placement"] = capture_timeline_placement
        roi_token.update(
            {
                "roi_window_px": {
                    "x": int(x),
                    "y": int(y),
                    "w": int(width),
                    "h": int(height),
                },
                "selection_context": selection_context,
            }
        )
        if geometry_payload:
            roi_token["selection_geometry"] = geometry_payload
        if roi_shape_mask is not None:
            roi_token["roi_shape_mask_sha256"] = (
                "sha256:" + hashlib.sha256(roi_shape_mask.tobytes()).hexdigest()
            )
        return CVPanelInputSnapshot(
            image=roi,
            rect=(float(x), float(y), float(width), float(height)),
            canonical_source_ref=token.canonical_source_ref,
            source_revision=token.source_revision,
            context_revision=token.context_revision,
            data_kind="image",
            presentation_id=token.presentation_id if token.derived else "",
            material_revision=token.material_revision if token.derived else 0,
            applied_pipeline_revision=(
                token.applied_pipeline_revision if token.derived else 0
            ),
            pane_id=token.pane_id,
            roi_input_token=roi_token,
            ancestor_execution_recipe=ancestor,
            canonical_source_sha256=token.canonical_source_sha256,
            selection_geometry=geometry_payload,
            roi_shape_mask=roi_shape_mask,
        )

    @staticmethod
    def _material_to_bgr(
        payload: Any,
        pixel_format: str,
        *,
        expected_geometry: tuple[int, int],
    ) -> np.ndarray:
        if isinstance(payload, QImage):
            image = qimage_to_numpy_bgr(payload)
        else:
            array = np.asarray(payload)
            if array.dtype != np.uint8:
                raise ValueError("ROI material currently requires uint8 pixels.")
            if pixel_format in {"gray8", "u8"} and array.ndim == 2:
                image = cv2.cvtColor(array, cv2.COLOR_GRAY2BGR)
            elif pixel_format == "bgr8" and array.ndim == 3 and array.shape[2] == 3:
                image = array
            elif pixel_format == "rgb8" and array.ndim == 3 and array.shape[2] == 3:
                image = cv2.cvtColor(array, cv2.COLOR_RGB2BGR)
            elif pixel_format == "rgba8" and array.ndim == 3 and array.shape[2] == 4:
                image = cv2.cvtColor(array, cv2.COLOR_RGBA2BGR)
            elif pixel_format == "bgra8" and array.ndim == 3 and array.shape[2] == 4:
                image = cv2.cvtColor(array, cv2.COLOR_BGRA2BGR)
            else:
                raise ValueError(
                    f"ROI material geometry does not match pixel format {pixel_format}."
                )
        if image.shape[:2] != (expected_geometry[1], expected_geometry[0]):
            raise ValueError("ROI material pixels do not match declared geometry.")
        return np.ascontiguousarray(image)

    def _selected_element(self) -> Any | None:
        selected_id = self._selected_element_id()
        return self._element_by_id(selected_id)

    def _element_by_id(self, element_id: str) -> Any | None:
        canvas = getattr(self._main_window, "canvas_controller", None)
        elements = getattr(canvas, "elements_cache", None)
        if isinstance(elements, dict) and element_id in elements:
            return elements[element_id]
        manager = getattr(self._main_window, "selection_manager", None)
        getter = getattr(manager, "get_element_by_id", None)
        return getter(element_id) if element_id and callable(getter) else None

    def _selected_element_id(self) -> str:
        canvas = getattr(self._main_window, "canvas_controller", None)
        subject = getattr(canvas, "selection_subject", None)
        if getattr(subject, "kind", None) == SelectionSubjectKind.ELEMENT:
            selected_id = str(getattr(subject, "id", "") or "").strip()
            if selected_id:
                return selected_id
        return ""

    def _on_selection_subject_changed(self, subject: Any) -> None:
        if getattr(subject, "kind", None) != SelectionSubjectKind.ELEMENT:
            return
        element_id = str(getattr(subject, "id", "") or "").strip()
        element = self._element_by_id(element_id)
        if element is None or is_geometry_only_selection_area(element):
            return
        canvas = getattr(self._main_window, "canvas_controller", None)
        remember = getattr(canvas, "remember_roi_element", None)
        if callable(remember):
            remember(element_id)

    def _canonical_selection_context(self, panel: Any) -> SelectionContextToken:
        canvas = getattr(getattr(panel, "mw", None), "canvas_controller", None)
        builder = getattr(canvas, "build_selection_context_token", None)
        selected = self._selected_element_id()
        if is_geometry_only_selection_area(self._selected_element()):
            # Structural containers organize markup but do not own pixels.
            # They must never become a CV ROI context merely because they are
            # the active Selector subject.
            selected = ""
        try:
            value = builder(selected) if callable(builder) else {"element_id": selected}
        except Exception:
            logger.exception(
                "Failed to build canonical selection context for ROI router"
            )
            value = {"element_id": selected}
        return SelectionContextToken.from_value(value)

    def _invalidate_previous_input(self, previous: RoiSourceDescriptor) -> None:
        panel = self._panel
        if panel is None:
            return
        trials = getattr(panel, "frame_trials", None)
        if trials is not None and trials.pinned:
            trials.source_changed()
            return
        ports = getattr(panel, "context_ports", None)
        jobs = getattr(ports, "jobs", None)
        if jobs is not None and bool(getattr(jobs, "is_running", False)):
            request = getattr(jobs, "active_request", None)
            original_owner = (getattr(request, "persistence_admission", None) is not None
                              or callable(getattr(request, "revision_check", None)))
            if not original_owner:
                jobs.cancel("Active ROI presentation material changed.")
        try:
            from screen_selector.cv.history import mark_context_stale

            mark_context_stale(panel, "source_changed")
        except Exception:
            logger.debug("Failed to mark main ROI preview stale", exc_info=True)
        result_token = getattr(panel, "_last_roi_input_token", None)
        token_to_clear = (
            result_token
            if isinstance(result_token, dict) and result_token
            else previous.token
        )
        if token_to_clear is not None:
            try:
                from screen_selector.cv.widgets.overlay import clear_overlay_for_token

                clear_overlay_for_token(panel, token_to_clear)
            except Exception:
                logger.debug(
                    "Failed to clear previous presentation overlay", exc_info=True
                )

    def _blocked_display_message(self, descriptor: RoiSourceDescriptor) -> str:
        if descriptor.code == "presentation_unavailable":
            return self.tr("The active canvas presentation is unavailable.")
        if descriptor.code == "presentation_not_ready":
            frame = self._presentations.frame(descriptor.presentation_id)
            status = getattr(frame, "status", CanvasPresentationStatus.UNAVAILABLE)
            labels = {
                CanvasPresentationStatus.LOADING: self.tr("loading"),
                CanvasPresentationStatus.READY: self.tr("ready"),
                CanvasPresentationStatus.STALE: self.tr("stale"),
                CanvasPresentationStatus.INVALID: self.tr("invalid"),
                CanvasPresentationStatus.ERROR: self.tr("error"),
                CanvasPresentationStatus.UNAVAILABLE: self.tr("unavailable"),
            }
            return self.tr("The active presentation is {status}; ROI CV is blocked.").format(
                status=labels[status]
            )
        return descriptor.message or descriptor.code

    def retranslate_ui(self) -> None:
        """Refresh only displayed text; do not resolve or invalidate CV input."""
        self._update_status_label(self._descriptor)

    def _update_status_label(self, descriptor: RoiSourceDescriptor) -> None:
        panel = self._panel
        if panel is None:
            return
        label = getattr(panel, "roi_source_status_label", None)
        if label is not None:
            trials = getattr(panel, "frame_trials", None)
            if trials is not None and trials.pinned:
                label.setText(self.tr("Проверка на кадрах · исходное изображение Canvas"))
                label.setProperty("blocked", False)
            elif descriptor.available and descriptor.token is not None:
                token = descriptor.token
                revision = (
                    f" · material r{token.material_revision}" if token.derived else ""
                )
                label.setText(
                    f"ROI: {descriptor.pane_id} · {descriptor.presentation_label}{revision}"
                )
                label.setProperty("blocked", False)
            else:
                label.setText(
                    self.tr("ROI blocked: {0}").format(
                        self._blocked_display_message(descriptor)
                    )
                )
                label.setProperty("blocked", True)
            label.setVisible(True)
            label.style().unpolish(label)
            label.style().polish(label)

    def _update_panel_status(self, descriptor: RoiSourceDescriptor) -> None:
        panel = self._panel
        if panel is None:
            return
        trials = getattr(panel, "frame_trials", None)
        if trials is not None and trials.pinned:
            # The pin owns an explicit canonical input, even while an inspection
            # pane is active. Pane routing must not rewrite its shared draft.
            canvas = getattr(self._main_window, "canvas_controller", None)
            source = getattr(canvas, "image_source", None)
            available = source is not None and not source.image.isNull()
            self._update_status_label(descriptor)
            if not panel.context_ports.jobs.is_running:
                panel.apply_now_btn.setEnabled(available)
            panel.apply_to_full_image_chk.setEnabled(available)
            return
        self._update_status_label(descriptor)
        for name in ("apply_btn", "apply_now_btn"):
            button = getattr(panel, name, None)
            if button is not None and not bool(
                getattr(getattr(panel, "context_ports", None), "jobs", None)
                and getattr(panel.context_ports.jobs, "is_running", False)
            ):
                button.setEnabled(descriptor.available)
        full_image = getattr(panel, "apply_to_full_image_chk", None)
        if full_image is not None:
            token = descriptor.token
            full_allowed = bool(
                descriptor.available
                and token is not None
                and token.presentation_kind == CanvasPresentationKind.SOURCE.value
                and str(getattr(self._workspace, "layout_mode", ""))
                == str(getattr(self._workspace, "SINGLE_LAYOUT", "single"))
            )
            if not full_allowed and bool(full_image.isChecked()):
                full_image.setChecked(False)
            full_image.setEnabled(full_allowed)

    @staticmethod
    def _set_panel_error(panel: Any, code: str, message: str) -> None:
        setattr(
            panel,
            "last_roi_error",
            {
                "code": str(code or "presentation_roi_unavailable"),
                "message": str(
                    message or "The active presentation cannot provide ROI pixels."
                ),
                "severity": "error",
            },
        )


__all__ = [
    "CanvasRoiSourceRouter",
    "ROI_INPUT_TOKEN_SCHEMA_VERSION",
    "RoiInputToken",
    "RoiSourceDescriptor",
]


def _canonical_sha256_or_empty(value: object) -> str:
    normalized = str(value or "").strip().lower()
    if normalized.startswith("sha256:"):
        digest = normalized[7:]
    else:
        digest = normalized
    if len(digest) != 64 or any(
        character not in "0123456789abcdef" for character in digest
    ):
        return ""
    return f"sha256:{digest}"
