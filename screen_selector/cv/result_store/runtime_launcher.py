"""Selector UI handoff for exact Temporal Result Store evidence."""

from __future__ import annotations

from ui_common import notifications

import logging

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QWidget

from .runtime_evidence_contracts import TemporalRunEvidenceRef


logger = logging.getLogger(__name__)
_WINDOW_ATTR = "_temporal_result_run_inspection_window"


def _clear_window(main_window: object, window: QWidget) -> None:
    if getattr(main_window, _WINDOW_ATTR, None) is window:
        setattr(main_window, _WINDOW_ATTR, None)


def open_temporal_result_run_inspection(
    *,
    evidence_ref: TemporalRunEvidenceRef,
    main_window: object,
    parent: QWidget | None,
):
    """Open one exact durable run; never launch the Temporal Runner."""

    from runtime.workbench.composition import build_run_inspection_controller
    from runtime.workbench.ui import RunInspectionWindow
    from screen_selector.cv.result_store.runtime_target import (
        TEMPORAL_RESULT_TARGET_ID,
    )

    controller = None
    try:
        if not isinstance(evidence_ref, TemporalRunEvidenceRef):
            raise TypeError("evidence_ref must be a TemporalRunEvidenceRef")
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
            temporal_run_evidence_ref=evidence_ref,
        )
        controller.select_target(TEMPORAL_RESULT_TARGET_ID)
        controller.open_selected(configuration={})
        window = RunInspectionWindow(controller, parent=parent,
            settings_manager=getattr(main_window, "settings_manager", None))
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        previous = getattr(main_window, _WINDOW_ATTR, None)
        if previous is not None:
            try:
                closed = previous.close()
            except RuntimeError:
                pass
            else:
                if closed is False:
                    raise RuntimeError(
                        "Existing Temporal Runtime window rejected close"
                    )
        setattr(main_window, _WINDOW_ATTR, window)
        window.destroyed.connect(
            lambda *_args, bound_window=window: _clear_window(
                main_window,
                bound_window,
            )
        )
        window.show()
        window.raise_()
        window.activateWindow()
        return window
    except Exception as exc:
        if controller is not None:
            try:
                controller.close()
            except Exception:
                logger.exception(
                    "Failed to close rejected Temporal Runtime controller"
                )
        logger.exception("Failed to open Temporal result in Run and inspect")
        notifications.warning(
            parent,
            QCoreApplication.translate("TemporalRuntimeLauncher", "Запуск и проверка"),
            str(exc),
        )
        return None


__all__ = ["open_temporal_result_run_inspection"]
