"""Creation gesture owned by the universal Canvas tool.

The visible tool stays UNIVERSAL. A chosen CreationSpec is latched at the
first press, so a polygon or magnetic path keeps its owner across clicks.
"""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from screen_selector.selector.application.creation_tools import (
    FEATURE_CREATION_INTERACTION_MODES,
    CreationSpec,
)
from screen_selector.shared.enums import InteractionMode


def active_mode(controller):
    mode = getattr(controller, "_universal_creation_mode", None)
    if mode is None:
        return None
    if any(
        getattr(child, "region_draft", None) is not None
        for child in (controller.element_controller, controller.feature_controller)
    ):
        return mode
    controller._universal_creation_mode = None
    return None


def _owner(controller, mode):
    return (
        controller.feature_controller
        if mode in FEATURE_CREATION_INTERACTION_MODES
        else controller.element_controller
    )


def creation_available(controller, spec: CreationSpec) -> bool:
    """Preview the same destination-layer guard used when creation starts."""
    from .events import _layer_locked, _layer_visible

    layer = "features" if spec.mode in FEATURE_CREATION_INTERACTION_MODES else "annotations"
    return _layer_visible(controller, layer) and not _layer_locked(controller, layer)


def start(controller, event, *, spec=None) -> bool:
    spec = spec or getattr(controller, "_universal_creation_spec", None)
    if not isinstance(spec, CreationSpec):
        return False
    mode = active_mode(controller) or spec.mode
    layer = "features" if mode in FEATURE_CREATION_INTERACTION_MODES else "annotations"
    from .events import _layer_locked, _layer_visible, _report_locked_layer

    if not _layer_visible(controller, layer):
        return False
    if _layer_locked(controller, layer):
        _report_locked_layer(controller, layer)
        return True
    controller._universal_create_over = False
    controller._universal_creation_mode = mode
    controller.main_window_logic.ui_manager.auto_finalize_if_pending()
    _owner(controller, mode).handle_mouse_press(event, mode)
    controller.update_view()
    return True


def move(controller, event) -> bool:
    mode = active_mode(controller)
    if mode is None:
        return False
    _owner(controller, mode).handle_mouse_move(event, mode)
    return True


def release(controller, event) -> bool:
    mode = active_mode(controller)
    if mode is None:
        return False
    _owner(controller, mode).handle_mouse_release(event, mode)
    if active_mode(controller) is None:
        session = controller.interaction_session
        if session is not None:
            session.finish_gesture(session.active_pane_id, kind="region_draft")
    controller.update_view()
    return True


def set_spec(controller, spec: CreationSpec) -> None:
    if not isinstance(spec, CreationSpec):
        raise TypeError("universal creation requires a CreationSpec")
    if active_mode(controller) is not None:
        raise RuntimeError("finish or cancel the active creation gesture first")
    controller._universal_creation_spec = spec
    controller.update_view()


def set_create_over(controller, armed: bool) -> None:
    controller._universal_create_over = bool(armed)
    controller._universal_resize_hover = None
    if armed:
        controller.main_window_logic.update_status_bar(
            QCoreApplication.translate(
                "CanvasUniversalCreation",
                "Следующий жест создаст рамку поверх существующей.",
            )
        )
    controller._update_cursor_shape(controller.current_mouse_pos)
    controller.update_view()
