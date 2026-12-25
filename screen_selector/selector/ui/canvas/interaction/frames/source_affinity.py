"""Shared frame-edit guard: pixel geometry belongs to its source."""

from PySide6.QtCore import QCoreApplication


def source_affinity(controller, item) -> str:
    from screen_selector.selector.application.authoring.availability import (
        canvas_source_affinity,
    )

    return canvas_source_affinity(controller, item)


def require_geometry_source(controller, items) -> bool:
    # Detached domain editors have no raster surface. Once a real source is
    # installed, unknown provenance must also be resolved before a pixel edit.
    if getattr(controller, "image_source", None) is None:
        return True
    if all(source_affinity(controller, item) == "current" for item in items):
        return True
    message = QCoreApplication.translate(
        "CanvasAuthoring",
        "Чтобы изменить геометрию, откройте исходное изображение области.",
    )
    report_block(controller, message)
    return False


def report_block(controller, message):
    owner = getattr(controller, "main_window_logic", None)
    callback = getattr(owner, "update_status_bar", None)
    if callable(callback):
        callback(message)
    else:
        status = getattr(owner, "statusBar", None)
        if callable(status):
            status().showMessage(message, 8000)
    controller.last_authoring_block_reason = message
