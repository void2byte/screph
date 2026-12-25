"""Learning Workspace handoff for one exact durable training run."""

from __future__ import annotations

from ui_common import notifications

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from runtime.ml.training_observer_target import TrainingRunObserverRef


logger = logging.getLogger(__name__)
_WINDOW_ATTR = "_training_run_run_inspection_window"


def _clear_window(main_window: object, window: QWidget) -> None:
    if getattr(main_window, _WINDOW_ATTR, None) is window:
        setattr(main_window, _WINDOW_ATTR, None)


def open_training_run_run_inspection(
    *,
    observer_ref: TrainingRunObserverRef,
    project_id: str,
    project_revision: str,
    main_window: object,
    parent: QWidget | None,
):
    """Open one exact run observer without taking ownership of training."""

    from runtime.workbench.composition import build_run_inspection_controller
    from runtime.workbench.ui import RunInspectionWindow
    from runtime.ml.training_observer_target import (
        TRAINING_OBSERVER_TARGET_ID,
    )

    controller = None
    try:
        if not isinstance(observer_ref, TrainingRunObserverRef):
            raise TypeError("observer_ref must be a TrainingRunObserverRef")
        normalized_project_id = str(project_id or "").strip()
        normalized_project_revision = str(project_revision or "").strip()
        if (
            normalized_project_id != observer_ref.project_id
            or normalized_project_revision != observer_ref.project_revision
        ):
            raise RuntimeError(
                "Training observer project binding differs from Runtime context"
            )
        program_mode_service = getattr(
            main_window,
            "program_mode_transition_service",
            None,
        )
        publish = getattr(program_mode_service, "publish_current_state", None)
        last_result = publish() if callable(publish) else getattr(program_mode_service, "last_result", None)
        program_mode = str(
            getattr(last_result, "effective_mode", "") or ""
        ).strip()
        if not program_mode:
            program_mode = "unresolved"

        controller = build_run_inspection_controller(
            program_mode=program_mode,
            project_id=normalized_project_id,
            project_revision=normalized_project_revision,
            settings_manager=getattr(main_window, "settings_manager", None),
            training_run_observer_ref=observer_ref,
        )
        controller.select_target(TRAINING_OBSERVER_TARGET_ID)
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
                        "Existing training inspection window rejected close"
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
                    "Failed to close rejected Training Runtime controller"
                )
        logger.exception("Failed to open training run in Run and inspect")
        notifications.warning(parent, "Run and inspect", str(exc))
        return None


__all__ = ["open_training_run_run_inspection"]
