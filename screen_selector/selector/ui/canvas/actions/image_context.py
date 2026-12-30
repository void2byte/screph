"""Image context.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from PySide6.QtGui import QPixmap

from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.selection_subject import (
    SelectionSubjectKind,
)
from screen_selector.shared.selection_context import SelectionContextToken
from screen_selector.shared.enums import InteractionMode

if TYPE_CHECKING:
    from screen_selector.selector.ui.canvas.controller import CanvasController

import logging

logger = logging.getLogger("screen_selector.selector.ui.canvas.controller")

from screen_selector.selector.ui.canvas.actions.selection import _active_subject


def set_base_image(controller: CanvasController, pixmap: QPixmap | None):
    from screen_selector.selector.ui.canvas.interaction.frames.translation import (
        cancel_selection_translation,
    )

    from screen_selector.selector.ui.canvas.interaction.frames.universal import (
        cancel_gesture,
    )

    controller.interaction_policy.reset()
    cancel_gesture(controller)
    cancel_selection_translation(controller)
    if controller.mode == InteractionMode.UNIVERSAL or controller._universal_creation_mode is not None:
        controller.cancel_region_draft()
        controller._universal_creation_mode = None
        controller._universal_create_over = False
    controller.clear_pointer_hover()
    controller.finalize_pending_geometry_edit(trigger="source_changed")
    controller._source_revision += 1
    if pixmap is None:
        logger.info(
            "CanvasController: base image cleared; geometry-only canvas is active."
        )
        controller.base_pixmap = None
    else:
        controller.base_pixmap = pixmap.copy()

    controller._sync_image_context_from_base_pixmap()
    controller._refresh_image_source_from_base_pixmap()
    controller._publish_current_image_source()


def set_image_source(controller: CanvasController, source: CanvasImageSource) -> None:
    """Publish an explicit source/context on the existing Canvas instance.

    Capture callers may keep using ``set_base_image``. Learning and other
    managed sources use this method so an old Capture context cannot leak
    into the newly selected image.
    """

    if not isinstance(source, CanvasImageSource):
        raise TypeError("source must be CanvasImageSource")
    if source.image.isNull():
        raise ValueError("source image must not be null")
    if not source.context.source_image_sha256:
        capture_context = controller.data_manager.build_capture_context(
            base_image=source.image
        )
        source = source.with_context(
            replace(
                source.context,
                source_image_sha256=capture_context["source_image_hash"],
            )
        )
    from screen_selector.selector.ui.canvas.interaction.frames.translation import (
        cancel_selection_translation,
    )

    from screen_selector.selector.ui.canvas.interaction.frames.universal import (
        cancel_gesture,
    )

    controller.interaction_policy.reset()
    cancel_gesture(controller)
    cancel_selection_translation(controller)
    if controller.mode == InteractionMode.UNIVERSAL or controller._universal_creation_mode is not None:
        controller.cancel_region_draft()
        controller._universal_creation_mode = None
        controller._universal_create_over = False
    controller.clear_pointer_hover()
    controller.finalize_pending_geometry_edit(trigger="source_changed")
    controller._source_revision += 1
    controller._context_revision += 1
    controller.image_source = source
    controller.image_context = source.context
    controller.base_pixmap = source.to_pixmap()
    controller._publish_current_image_source()


def publish_current_image_source(controller: CanvasController) -> None:
    if controller.view:
        clearer = getattr(controller.view, "clear_action_cv_candidate_overlay", None)
        if callable(clearer):
            clearer()
    controller.projection_hub.publish_source(
        controller.image_source,
        controller.image_context,
        source_revision=controller._source_revision,
        context_revision=controller._context_revision,
    )
    controller.source_image_changed.emit(controller.image_source)
    controller._drop_incompatible_selection_for_source()
    controller.update_view()


def geometry_source_revision_token(controller: CanvasController) -> str:
    context = controller.image_context
    source_identity = str(
        getattr(context, "source_image_sha256", "")
        or getattr(context, "source_screenshot_id", "")
        or getattr(context, "source_image_ref", "")
        or ""
    ).strip()
    if not source_identity:
        project_path = str(
            getattr(controller.main_window_logic, "current_project_path", "") or ""
        ).strip()
        if project_path:
            return project_path
        return (
            f"runtime-project:{controller._project_generation}"
            f"@source:{controller._source_revision}"
        )
    return source_identity


def build_selection_context_token(
    controller: CanvasController,
    element_id: str | None = None,
) -> SelectionContextToken:
    normalized_id = str(
        element_id
        if element_id is not None
        else (
            _active_subject(controller).id
            if _active_subject(controller).kind == SelectionSubjectKind.ELEMENT
            else ""
        )
        or ""
    )
    element = controller.elements_cache.get(normalized_id)
    geometry_revision = int(
        getattr(element, "geometry_revision", 0) if element is not None else 0
    )
    source = controller.image_source
    frame_manager = getattr(
        getattr(
            getattr(controller.main_window_logic, "screen_capture_widget", None),
            "model",
            None,
        ),
        "frame_manager",
        None,
    )
    if frame_manager is None:
        frame_manager = getattr(
            getattr(
                getattr(controller.main_window_logic, "screen_capture_widget", None),
                "controller",
                None,
            ),
            "frame_manager",
            None,
        )
    timeline_id = str(getattr(frame_manager, "timeline_id", "") or "")
    timeline_revision = int(getattr(frame_manager, "timeline_revision", 0) or 0)
    frame_index = int(getattr(frame_manager, "current_frame", -1) or 0)
    if frame_manager is None:
        frame_index = -1
    source_ref = str(getattr(source, "source_ref", "") or "")
    frame_ref = str(getattr(source, "frame_ref", "") or "")
    frame_count_getter = getattr(frame_manager, "get_frame_count", None)
    frame_count = (
        int(frame_count_getter())
        if callable(frame_count_getter)
        else int(getattr(frame_manager, "total_frames", 0) or 0)
    )
    preview_timeline = dict(
        getattr(getattr(source, "context", None), "metadata", {}).get(
            "preview_timeline_context", {}
        )
    )
    if preview_timeline:
        # Live preview preparation can lag behind acquisition. Authoring must
        # bind to the displayed pixels, not to the latest frame in the FIFO.
        timeline_id = str(preview_timeline["timeline_id"])
        timeline_revision = int(preview_timeline["timeline_revision"])
        frame_index = int(preview_timeline["frame_index"])
        frame_ref = str(preview_timeline["frame_ref"])
        # The picture is named by the source on Canvas, the same name CV gives its input. It is not the name in
        # the timeline once Canvas has gone to a saved object: the frame is then shown by its saved file.
        source_ref = source_ref or str(preview_timeline["source_ref"])
    elif frame_manager is not None and frame_count > 0 and frame_index >= 0:
        try:
            placement = frame_manager.timeline_mapping_service().resolve_placement(
                frame_index
            )
            source_frame_ref = placement.source_frame_ref
            asset_id = str(source_frame_ref.asset_id or "")
            asset_revision_id = str(source_frame_ref.asset_revision_id or "")
            source_ordinal = source_frame_ref.source_frame_ordinal
            frame_ref = (
                f"{asset_id}@{asset_revision_id}:"
                f"{'' if source_ordinal is None else int(source_ordinal)}"
            )
            if not source_ref:
                source_ref = f"{asset_id}@{asset_revision_id}"
        except LookupError:
            logger.error(
                "Current capture frame has no timeline placement: "
                "timeline=%s revision=%s frame=%s",
                timeline_id,
                timeline_revision,
                frame_index,
            )
        except Exception:
            logger.exception(
                "Failed to resolve canonical source-frame identity: "
                "timeline=%s revision=%s frame=%s",
                timeline_id,
                timeline_revision,
                frame_index,
            )
    project_path = str(controller.current_project_file_path or "").strip()
    project_ref = project_path or f"runtime-project:{controller._project_generation}"
    return SelectionContextToken(
        project_ref=project_ref,
        element_id=normalized_id,
        geometry_revision=geometry_revision,
        source_revision=controller.source_revision,
        source_ref=source_ref,
        frame_ref=frame_ref,
        timeline_id=timeline_id,
        timeline_revision=timeline_revision,
        frame_index=frame_index,
    )


def set_image_context_from_capture_context(
    controller: CanvasController, capture_context: dict | None
) -> None:
    from screen_selector.selector.ui.canvas.interaction.frames.universal import (
        cancel_gesture,
    )

    controller.interaction_policy.reset()
    cancel_gesture(controller)
    image_size = {}
    context_payload = dict(capture_context or {})
    if controller.has_source_image():
        image_size = {
            "w": int(controller.base_pixmap.width()),
            "h": int(controller.base_pixmap.height()),
        }
    else:
        context_payload.setdefault("source_mode", "geometry_only")
    controller.image_context = CanvasImageContext.from_capture_context(
        context_payload,
        image_size_px=image_size,
    )
    controller._context_revision += 1
    if controller.image_source is not None:
        controller.image_source = controller.image_source.with_context(
            controller.image_context
        )
    controller.projection_hub.publish_source(
        controller.image_source,
        controller.image_context,
        source_revision=controller._source_revision,
        context_revision=controller._context_revision,
    )
    if controller.image_source is not None:
        controller.source_image_changed.emit(controller.image_source)
    controller._drop_incompatible_selection_for_source()
    controller.update_view()


def sync_image_context_from_base_pixmap(controller: CanvasController) -> None:
    capture_context = {}
    try:
        if controller.data_manager and hasattr(
            controller.data_manager, "get_current_capture_context"
        ):
            capture_context = controller.data_manager.get_current_capture_context()
    except Exception:
        capture_context = {}
    if controller.has_source_image():
        if not _has_source_identity(
            CanvasImageContext.from_capture_context(capture_context)
        ):
            capture_context = controller.data_manager.build_capture_context(
                base_image=controller.base_pixmap.toImage()
            )
        controller.image_context = CanvasImageContext.from_image_size(
            width=int(controller.base_pixmap.width()),
            height=int(controller.base_pixmap.height()),
            capture_context=capture_context,
        )
    else:
        capture_context = dict(capture_context or {})
        capture_context.setdefault("source_mode", "geometry_only")
        controller.image_context = CanvasImageContext.from_capture_context(
            capture_context,
        )
    controller._context_revision += 1


def _has_source_identity(context: CanvasImageContext) -> bool:
    # File names and capture IDs can outlive their pixels. Pixel authoring and
    # deferred imports require a content identity on every installed image.
    return bool(context.source_image_sha256)


def refresh_image_source_from_base_pixmap(controller: CanvasController) -> None:
    if not controller.has_source_image():
        controller.image_source = None
        return
    metadata = dict(controller.image_context.metadata or {})
    frame_ref = str(
        metadata.get("frame_ref")
        or metadata.get("frame_id")
        or metadata.get("frame_number")
        or ""
    )
    try:
        controller.image_source = CanvasImageSource.from_pixmap(
            controller.base_pixmap,
            context=controller.image_context,
            source_ref=controller.image_context.source_image_ref,
            frame_ref=frame_ref,
        )
    except Exception:
        logger.exception("CanvasController: failed to create canonical image source")
        controller.image_source = None
