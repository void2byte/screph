"""Learning Workspace handoff for an exact candidate/promoted-model Preview."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from runtime.ml.model_target import ImageModelRuntimeRef


logger = logging.getLogger(__name__)
_WINDOW_ATTR = "_image_model_run_inspection_window"


def _clear_window(main_window: object, window: QWidget) -> None:
    if getattr(main_window, _WINDOW_ATTR, None) is window:
        setattr(main_window, _WINDOW_ATTR, None)


def open_image_model_run_inspection(
    *,
    runtime_ref: ImageModelRuntimeRef,
    configuration: Mapping[str, object],
    python_executable: str | Path,
    main_window: object,
    parent: QWidget | None,
):
    """Open model-bound Workbench and let the user resolve an exact source."""

    from runtime.workbench.composition import build_run_inspection_controller
    from runtime.workbench.ui import RunInspectionWindow
    from screen_selector.capture.application.source_resolver import (
        CaptureSourceResolver,
    )
    from runtime.ml.model_target import (
        MODEL_RUNTIME_TARGET_ID,
        image_model_runtime_configuration,
    )

    controller = None
    try:
        if not isinstance(runtime_ref, ImageModelRuntimeRef):
            raise TypeError("runtime_ref must be an ImageModelRuntimeRef")
        if not isinstance(configuration, Mapping):
            raise TypeError("configuration must be a mapping")
        expected = image_model_runtime_configuration(
            runtime_ref,
            device=str(configuration.get("device") or ""),
            confidence_threshold=configuration.get("confidence_threshold"),
        )
        if dict(configuration) != expected:
            raise RuntimeError(
                "Image model Runtime configuration differs from the exact ref"
            )
        program_mode_service = getattr(
            main_window,
            "program_mode_transition_service",
            None,
        )
        if program_mode_service is None:
            raise RuntimeError("ProgramMode transition service is unavailable")
        if getattr(program_mode_service, "projection_error", ""):
            raise RuntimeError(program_mode_service.projection_error)
        publish = getattr(program_mode_service, "publish_current_state", None)
        last_result = publish() if callable(publish) else getattr(program_mode_service, "last_result", None)
        program_mode = str(
            getattr(last_result, "effective_mode", "") or ""
        ).strip()
        if not program_mode:
            raise RuntimeError("Current exact ProgramMode is unresolved")

        capture_widget = getattr(main_window, "screen_capture_widget", None)
        provider_factory = getattr(capture_widget, "source_provider", None)
        controller = build_run_inspection_controller(
            program_mode=program_mode,
            project_id=runtime_ref.project_id,
            project_revision=runtime_ref.project_revision,
            settings_manager=getattr(main_window, "settings_manager", None),
            capture_source_provider=(
                provider_factory() if callable(provider_factory) else None
            ),
            image_model_runtime_ref=runtime_ref,
            image_model_configuration=expected,
            image_model_python_executable=python_executable,
        )
        controller.select_target(MODEL_RUNTIME_TARGET_ID)
        current_source_snapshot = getattr(
            capture_widget,
            "source_snapshot",
            None,
        )
        source_resolver = CaptureSourceResolver(
            current_source_snapshot=(
                current_source_snapshot
                if callable(current_source_snapshot)
                else None
            )
        )
        window = RunInspectionWindow(
            controller,
            parent=parent,
            settings_manager=getattr(main_window, "settings_manager", None),
            source_resolver=source_resolver,
        )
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
                        "Existing image-model inspection window rejected close"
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
                    "Failed to close rejected image-model Runtime controller"
                )
        logger.exception("Failed to open image model in Run and inspect")
        raise


__all__ = ["open_image_model_run_inspection"]
