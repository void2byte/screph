from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.domain.selection_area import (
    is_geometry_only_selection_area,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SourceImageGuardResult:
    ok: bool
    pixmap: Any = None
    code: str = ""
    message: str = ""


def require_real_source_image(
    panel: object,
    *,
    operation: str = "",
    check_selected_area: bool = True,
    show_dialog: bool = False,
) -> SourceImageGuardResult:
    """Return a non-null canvas source pixmap or an explicit diagnostic."""
    if check_selected_area:
        selected = _selected_element(panel)
        if is_geometry_only_selection_area(selected):
            message = QCoreApplication.translate(
                "CVSourceImageGuard",
                "Операции CV нужны реальные пиксели; выбранная selection area является geometry-only."
            )
            return _blocked(
                panel,
                code="selection_area_geometry_only",
                message=message,
                operation=operation,
                show_dialog=show_dialog,
            )

    canvas_controller = getattr(getattr(panel, "mw", None), "canvas_controller", None)
    if canvas_controller is not None:
        has_source = getattr(canvas_controller, "has_source_image", None)
        if callable(has_source) and not bool(has_source()):
            message = QCoreApplication.translate(
                "CVSourceImageGuard",
                "Операции CV нужны реальные пиксели; у холста нет исходного изображения."
            )
            return _blocked(
                panel,
                code="source_image_missing",
                message=message,
                operation=operation,
                show_dialog=show_dialog,
            )

    canvas_view = getattr(getattr(panel, "mw", None), "canvas_view", None)
    pixmap = getattr(canvas_view, "base_pixmap", None)
    if pixmap is None or pixmap.isNull():
        message = QCoreApplication.translate(
            "CVSourceImageGuard",
            "Операции CV нужны реальные пиксели; base_pixmap пуст."
        )
        return _blocked(
            panel,
            code="source_image_missing",
            message=message,
            operation=operation,
            show_dialog=show_dialog,
        )
    return SourceImageGuardResult(ok=True, pixmap=pixmap)


def real_source_pixmap(
    panel: object,
    *,
    operation: str = "",
    check_selected_area: bool = True,
    show_dialog: bool = False,
) -> Any | None:
    result = require_real_source_image(
        panel,
        operation=operation,
        check_selected_area=check_selected_area,
        show_dialog=show_dialog,
    )
    return result.pixmap if result.ok else None


def _blocked(
    panel: object,
    *,
    code: str,
    message: str,
    operation: str,
    show_dialog: bool,
) -> SourceImageGuardResult:
    payload = {"code": code, "message": message, "operation": str(operation or "")}
    try:
        setattr(panel, "last_source_image_error", payload)
        existing_roi_error = getattr(panel, "last_roi_error", None)
        if not isinstance(existing_roi_error, dict) or not existing_roi_error.get("code"):
            setattr(panel, "last_roi_error", payload)
    except Exception:
        pass
    logger.warning(
        "CV source image guard blocked operation=%s code=%s message=%s",
        operation,
        code,
        message,
    )
    if show_dialog:
        try:
            from ui_common import notifications
            notifications.warning(
                panel,
                QCoreApplication.translate(
                    "CVSourceImageGuard",
                    "Нужен источник изображения",
                ),
                message,
            )
        except Exception:
            logger.debug("CV source image guard dialog failed", exc_info=True)
    return SourceImageGuardResult(ok=False, code=code, message=message)


def _selected_element(panel: object) -> object | None:
    mw = getattr(panel, "mw", None)
    selection_manager = getattr(mw, "selection_manager", None)
    canvas_controller = getattr(mw, "canvas_controller", None)
    subject = getattr(canvas_controller, "selection_subject", None)
    selected_id = str(getattr(subject, "id", "") or "")
    if not selected_id:
        return None
    getter = getattr(selection_manager, "get_element_by_id", None)
    if callable(getter):
        try:
            return getter(selected_id)
        except Exception:
            logger.debug("CV source image guard failed to resolve selected element", exc_info=True)
    elements_map = getattr(getattr(mw, "canvas_controller", None), "elements_map", {})
    return elements_map.get(selected_id) if isinstance(elements_map, dict) else None
