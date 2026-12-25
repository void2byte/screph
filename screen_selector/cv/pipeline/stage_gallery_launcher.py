from __future__ import annotations

from ui_common import notifications

import logging
from typing import Any, Optional

from PySide6.QtCore import QCoreApplication, QSize, Qt
from PySide6.QtWidgets import QStyle, QToolButton, QWidget

from ui_common.assets import load_icon


logger = logging.getLogger(__name__)
_RUNTIME_WINDOW_ATTR = "_cv_trace_run_inspection_window"


def _clear_runtime_window(panel: Any, window: QWidget) -> None:
    if getattr(panel, _RUNTIME_WINDOW_ATTR, None) is window:
        setattr(panel, _RUNTIME_WINDOW_ATTR, None)


def configure_stage_gallery_button(button: QToolButton, *, tooltip: str) -> None:
    """Configure the compact launcher without importing the optional window."""

    button.setText("")
    button.setIcon(
        load_icon(
            "stage_gallery.svg",
            QStyle.StandardPixmap.SP_FileDialogDetailedView,
        )
    )
    button.setIconSize(QSize(18, 18))
    button.setFixedSize(28, 28)
    button.setAutoRaise(True)
    button.setToolTip(tooltip)
    button.setAccessibleName(tooltip)


def open_stage_run_inspection(
    *,
    panel: Any,
    parent: Optional[QWidget],
    source: str,
):
    """Open the frozen owner trace in Run and inspect without re-execution."""

    from runtime.workbench.composition import build_run_inspection_controller
    from runtime.workbench.ui import RunInspectionWindow
    from screen_selector.cv.pipeline.runtime_inspection_projection import (
        build_cv_runtime_trace_snapshot,
    )
    from screen_selector.cv.pipeline.runtime_target import CV_TRACE_TARGET_ID

    controller = None
    try:
        snapshot = build_cv_runtime_trace_snapshot(
            panel,
            expected_source=source,
        )
        main_window = getattr(panel, "mw", None)
        if main_window is None:
            raise RuntimeError("CV panel has no owning main window")
        program_mode_service = getattr(
            main_window,
            "program_mode_transition_service",
            None,
        )
        if program_mode_service is None:
            raise RuntimeError("ProgramMode transition service is unavailable")
        last_result = getattr(program_mode_service, "last_result", None)
        program_mode = str(
            getattr(last_result, "effective_mode", "") or ""
        ).strip()
        if not program_mode:
            raise RuntimeError("Current exact ProgramMode is unresolved")

        controller = build_run_inspection_controller(
            program_mode=program_mode,
            settings_manager=getattr(main_window, "settings_manager", None),
            cv_runtime_trace_snapshot=snapshot,
        )
        controller.select_target(CV_TRACE_TARGET_ID)
        controller.open_selected(configuration={})
        window = RunInspectionWindow(controller, parent=parent,
            settings_manager=getattr(main_window, "settings_manager", None))
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        previous = getattr(panel, _RUNTIME_WINDOW_ATTR, None)
        if previous is not None:
            try:
                closed = previous.close()
            except RuntimeError:
                pass
            else:
                if closed is False:
                    raise RuntimeError(
                        "Existing CV Runtime window rejected close"
                    )
        setattr(panel, _RUNTIME_WINDOW_ATTR, window)
        window.destroyed.connect(
            lambda *_args, bound_window=window: _clear_runtime_window(
                panel,
                bound_window,
            )
        )
        register_owned = getattr(panel, "register_owned_dialog", None)
        if callable(register_owned):
            register_owned(window)
        window.show()
        window.raise_()
        window.activateWindow()
        return window
    except Exception as exc:
        if controller is not None:
            try:
                controller.close()
            except Exception:
                logger.exception("Failed to close rejected CV Runtime controller")
        logger.exception("Failed to open frozen CV trace in Run and inspect")
        notifications.warning(
            parent,
            QCoreApplication.translate("StageGalleryLauncher", "Запуск и проверка"),
            str(exc),
        )
        return None


__all__ = ["configure_stage_gallery_button", "open_stage_run_inspection"]
