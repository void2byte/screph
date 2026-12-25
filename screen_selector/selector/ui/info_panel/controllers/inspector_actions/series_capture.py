"""Series capture.

The controller argument owns state, widgets and QObject lifetime.
"""

from __future__ import annotations

from ui_common import notifications

import os
from typing import TYPE_CHECKING

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QPixmap

from screen_selector.selector.application.image_series_annotation_targets import (
    ensure_image_series_annotation_target_id,
)
from screen_selector.selector.domain.canvas_duplicate_settings import (
    CanvasCropSourceMode,
)
from screen_selector.selector.domain.models import ImageAnnotationEntry, ScreenElement
from screen_selector.selector.domain.selection_area import (
    is_geometry_only_selection_area,
)

if TYPE_CHECKING:
    from ..info_panel_controller import InfoPanelController

import logging

logger = logging.getLogger(
    "screen_selector.selector.ui.info_panel.controllers.info_panel_controller"
)


def on_add_current_view_to_series(controller: InfoPanelController):
    element_id = str(controller.current_selected_element_id or "")
    if not element_id or controller.main_window is None:
        logger.warning(
            "Cannot add CV result to image series: no selected element or main window."
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Ошибка"),
            QCoreApplication.translate("InfoPanelController", "Не выбран элемент."),
        )
        return

    element = controller.selection_manager.get_element_by_id(element_id)
    if element is None:
        logger.warning(
            "Cannot add CV result to image series: element %s is unavailable.",
            element_id,
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Ошибка"),
            QCoreApplication.translate(
                "InfoPanelController", "Элемент {element_id} не найден."
            ).format(element_id=element_id),
        )
        return
    if is_geometry_only_selection_area(element):
        notifications.warning(
            controller.view,
            QCoreApplication.translate(
                "InfoPanelController", "Нужен реальный источник изображения"
            ),
            QCoreApplication.translate(
                "InfoPanelController",
                "Текущая selection area является geometry-only контейнером. "
                "Добавляйте изображения к дочерним элементам.",
            ),
        )
        return

    cv_panel = getattr(controller.main_window, "cv_panel_widget", None)
    if cv_panel is None:
        cv_panel = getattr(controller.main_window, "cv_panel", None)
    apply_current_view = getattr(cv_panel, "apply", None)
    if not callable(apply_current_view):
        logger.warning(
            "Cannot capture current view for element %s: CV panel is unavailable.",
            element_id,
        )
        notifications.warning(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Панель компьютерного зрения недоступна"),
            QCoreApplication.translate(
                "InfoPanelController", "Не удалось запустить обработку текущего вида."
            ),
        )
        return

    initial_entry = next(
        (
            entry
            for entry in element.image_series
            if str(getattr(entry, "annotation", "") or "") == "0"
            and dict(getattr(entry, "cv_metadata", {}) or {}).get("series_entry_role")
            == INITIAL_UNPROCESSED_SERIES_ROLE
        ),
        None,
    )
    existing_annotations = {
        str(getattr(entry, "annotation", "") or "")
        for entry in element.image_series
        if str(getattr(entry, "annotation", "") or "").isdigit()
    }
    replace_image_path = ""
    if initial_entry is not None:
        annotation_text = "0"
        replace_image_path = str(getattr(initial_entry, "image_path", "") or "")
    else:
        next_annotation_num = 1
        while str(next_annotation_num) in existing_annotations:
            next_annotation_num += 1
        annotation_text = str(next_annotation_num)

    apply_kwargs = {
        "force_save": True,
        "show_warning_dialogs": True,
        "series_target_element_id": element_id,
        "series_annotation": annotation_text,
    }
    if replace_image_path:
        apply_kwargs["series_replace_image_path"] = replace_image_path

    try:
        apply_current_view(
            **apply_kwargs,
        )
    except Exception as exc:
        logger.exception(
            "Failed to start current-view CV capture for element %s.",
            element_id,
        )
        notifications.critical(
            controller.view,
            QCoreApplication.translate("InfoPanelController", "Критическая ошибка"),
            QCoreApplication.translate(
                "InfoPanelController", "Произошла ошибка: {error}"
            ).format(error=exc),
        )
        return

    logger.info(
        "Started current-view CV capture for element %s with annotation %s.",
        element_id,
        annotation_text,
    )


def entry_resolved_path(
    controller: InfoPanelController, entry: ImageAnnotationEntry
) -> str:
    raw_path = ""
    target_ref = str(getattr(entry, "artifact_ref", "") or "").strip()
    target_kind = str(getattr(entry, "output_kind", "") or "").strip().lower()
    for asset in list(getattr(entry, "assets", []) or []):
        if not isinstance(asset, dict):
            continue
        role = str(asset.get("role") or "").strip().lower()
        kind = str(asset.get("kind") or "").strip().lower()
        ref = str(asset.get("artifact_ref") or asset.get("ref") or "").strip()
        if (target_ref and ref == target_ref) or (target_kind and kind == target_kind):
            raw_path = str(asset.get("path") or "").strip()
            if raw_path:
                break
        if role == "image_series" or kind == "element_view":
            raw_path = str(asset.get("path") or "").strip()
            break
        if not raw_path:
            raw_path = str(asset.get("path") or "").strip()
    if not raw_path:
        raw_path = getattr(entry, "image_path", "") or ""
    return controller._resolve_image_series_path(raw_path)


def entry_artifact_refs(entry: ImageAnnotationEntry) -> set[str]:
    refs = {str(getattr(entry, "artifact_ref", "") or "").strip()}
    for asset in list(getattr(entry, "assets", []) or []):
        if not isinstance(asset, dict):
            continue
        refs.add(str(asset.get("artifact_ref") or asset.get("ref") or "").strip())
    return {ref for ref in refs if ref}


def all_elements(controller: InfoPanelController) -> list[ScreenElement]:
    elements = getattr(controller.selection_manager, "elements", None)
    if isinstance(elements, dict):
        return [
            element
            for element in elements.values()
            if isinstance(element, ScreenElement)
        ]
    getter = getattr(controller.selection_manager, "get_all_elements_flat", None)
    if callable(getter):
        try:
            return [
                element
                for element in list(getter() or [])
                if isinstance(element, ScreenElement)
            ]
        except Exception:
            return []
    return []


def release_frame_capture_element(
    owner: InfoPanelController, element_id: str, *, reason: str
) -> bool:
    controller = getattr(
        owner.main_window,
        "frame_bound_series_capture_controller",
        None,
    )
    release = getattr(controller, "release_element", None)
    if not callable(release):
        logger.error("InfoPanelController: frame-bound release API is unavailable.")
        return False
    return bool(release(element_id, reason=reason))


def release_frame_bound_image_entry(
    owner: InfoPanelController,
    element: ScreenElement,
    entry: ImageAnnotationEntry,
) -> bool:
    annotation_target_id = ensure_image_series_annotation_target_id(
        element.id,
        entry,
    )
    controller = getattr(
        owner.main_window,
        "frame_bound_series_capture_controller",
        None,
    )
    release = getattr(controller, "release_image_series_entry", None)
    if not callable(release):
        logger.error(
            "InfoPanelController: frame-bound image-entry release API "
            "is unavailable."
        )
        return False
    released = bool(release(element.id, annotation_target_id))
    if not released:
        logger.error(
            "InfoPanelController: frame-bound index cleanup failed for "
            "element=%s entry=%s.",
            element.id,
            annotation_target_id,
        )
    return released


def resolve_image_series_path(controller: InfoPanelController, image_path: str) -> str:
    if not image_path:
        return image_path
    try:
        norm = os.path.normpath(image_path)
    except Exception:
        norm = image_path
    if os.path.isabs(norm) and os.path.exists(norm):
        return norm

    project_path = getattr(
        getattr(controller.main_window, "canvas_controller", None),
        "current_project_file_path",
        None,
    )
    project_dir = None
    if project_path and os.path.exists(project_path):
        from screen_selector.selector.persistence.project_location import resolve_project_location
        try:
            project_dir = str(resolve_project_location(project_path).source_root)
        except (OSError, ValueError) as error:
            logger.warning("Could not resolve image-series project source: %s", error)

    rel_candidate = None
    if project_dir and not os.path.isabs(norm):
        rel_candidate = os.path.normpath(os.path.join(project_dir, norm))
        if os.path.exists(rel_candidate):
            return rel_candidate

    session_dir = getattr(
        getattr(controller.main_window, "screenshot_manager", None),
        "session_data_path",
        None,
    )
    session_candidate = None
    if session_dir and not os.path.isabs(norm):
        session_candidate = os.path.normpath(os.path.join(session_dir, norm))
        if os.path.exists(session_candidate):
            return session_candidate
    if session_dir:
        candidate = os.path.normpath(os.path.join(session_dir, os.path.basename(norm)))
        if os.path.exists(candidate):
            return candidate

    return rel_candidate or session_candidate or norm


def initial_view_capture_source(controller: InfoPanelController):
    """Resolve selection pixels according to the duplicate workspace setting."""

    presentations = getattr(
        controller.main_window,
        "canvas_presentation_controller",
        None,
    )
    workspace = getattr(controller.main_window, "canvas_workspace", None)
    capture_for_pane = getattr(
        presentations,
        "presentation_capture_for_pane",
        None,
    )
    source_mode = CanvasCropSourceMode.normalize(
        getattr(
            workspace,
            "crop_source_mode",
            CanvasCropSourceMode.ACTIVE_PANE.value,
        )
    )
    if source_mode is CanvasCropSourceMode.CANONICAL_SOURCE:
        capture_source = getattr(
            presentations,
            "canonical_source_capture",
            None,
        )
        capture = capture_source() if callable(capture_source) else None
        if capture is None:
            return None, {}, "canonical-source:unavailable"
        pixmap = QPixmap.fromImage(capture.image)
        if pixmap.isNull():
            return None, {}, "canonical-source:null"
        return pixmap, {}, "canonical-source"
    active_pane = getattr(workspace, "active_pane", None)
    if callable(capture_for_pane) and callable(active_pane):
        pane = active_pane()
        pane_id = str(getattr(pane, "pane_id", "") or "")
        capture = capture_for_pane(pane_id)
        if capture is None:
            return None, {}, f"presentation:{pane_id}:unavailable"
        pixmap = QPixmap.fromImage(capture.image)
        if pixmap.isNull():
            return None, {}, f"presentation:{pane_id}:null"
        metadata_getter = getattr(capture, "cv_metadata", None)
        metadata = metadata_getter() if callable(metadata_getter) else {}
        return (
            pixmap,
            dict(metadata or {}),
            (
                f"presentation:{capture.presentation_id}:"
                f"material:{capture.material_revision}:"
                f"display:{capture.display_mode}"
            ),
        )

    canvas = getattr(controller.main_window, "canvas_controller", None)
    view = getattr(canvas, "view", None)
    pixmap = getattr(view, "base_pixmap", None)
    return pixmap, {}, "legacy:canonical-source"


def add_initial_view_for_element_if_needed(
    controller: InfoPanelController, element_id: str
):
    if not element_id:
        logger.debug(
            "add_initial_view_for_element_if_needed: Attempt to add an initial view for a None ID."
        )
        return

    element = controller.selection_manager.get_element_by_id(element_id)
    if not element:
        logger.warning(
            f"add_initial_view_for_element_if_needed: Element with ID {element_id} not found."
        )
        return
    if is_geometry_only_selection_area(element):
        logger.warning(
            "add_initial_view_for_element_if_needed: initial image view is forbidden for geometry-only selection area %s.",
            element_id,
        )
        return

    # Check whether there is already a "zero" view (or any other numeric view)
    has_initial_view = any(
        entry.annotation == "0" or entry.annotation.isdigit()
        for entry in element.image_series
    )

    if not has_initial_view:
        logger.debug(f"Attempt to add initial view '0' for element {element_id}")
        # Capturing the element image
        (
            current_canvas_pixmap,
            capture_metadata,
            capture_source,
        ) = controller._initial_view_capture_source()
        if not current_canvas_pixmap or current_canvas_pixmap.isNull():
            logger.warning(
                "Failed to get the image of the active canvas presentation "
                "to create the initial view of element %s; source=%s. "
                "Fallback to the canonical source is forbidden.",
                element_id,
                capture_source,
            )
            return

        cropped_image_path = (
            controller.main_window.screenshot_manager.capture_element_view(
                element,
                filename_prefix="initial_view",
                source_pixmap=current_canvas_pixmap,
            )
        )
        if cropped_image_path:
            from screen_selector.cv.results.cv_saver import (
                append_image_to_element_series,
            )

            capture_metadata = {
                **capture_metadata,
                "primary_output_path": cropped_image_path,
                "series_entry_role": INITIAL_UNPROCESSED_SERIES_ROLE,
            }
            append_image_to_element_series(
                controller.main_window,
                element,
                cropped_image_path,
                "0",
                "element_initial_view",
                cv_metadata=capture_metadata,
                select_element_id=element.id,
            )
            if controller.current_selected_element_id == element.id:
                controller._update_view_for_selected_element(element.id)
            logger.info(
                "Initial view '0' added for element %s from %s.",
                element.id,
                capture_source,
            )
        else:
            logger.warning(
                f"Failed to create the initial view for element {element_id}, capture_element_view returned None."
            )


INITIAL_UNPROCESSED_SERIES_ROLE = "initial_unprocessed"
