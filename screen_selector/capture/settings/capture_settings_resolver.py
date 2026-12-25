"""Helpers for resolving the active capture settings instance."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication, QWidget

from ..domain.capture_settings import CaptureSettings


def resolve_capture_settings(
    *,
    parent: QWidget | None = None,
    settings_manager=None,
) -> CaptureSettings:
    """Return the active capture settings object when a capture widget is alive."""
    resolved = _find_capture_settings_from_parent(parent)
    if resolved is not None:
        return resolved

    app = QApplication.instance()
    if app is not None:
        for widget in app.topLevelWidgets():
            resolved = _find_capture_settings_from_object(widget)
            if resolved is not None:
                return resolved

    return CaptureSettings(settings_manager=settings_manager)


def _find_capture_settings_from_parent(parent: QWidget | None) -> CaptureSettings | None:
    widget = parent
    while widget is not None:
        resolved = _find_capture_settings_from_object(widget)
        if resolved is not None:
            return resolved
        widget = widget.parentWidget()
    return None


def _find_capture_settings_from_object(obj: object | None) -> CaptureSettings | None:
    if obj is None:
        return None

    direct_settings = getattr(obj, "capture_settings", None)
    if isinstance(direct_settings, CaptureSettings):
        return direct_settings

    model = getattr(obj, "model", None)
    model_settings = getattr(model, "capture_settings", None)
    if isinstance(model_settings, CaptureSettings):
        return model_settings

    controller = getattr(obj, "controller", None)
    controller_model = getattr(controller, "model", None)
    controller_settings = getattr(controller_model, "capture_settings", None)
    if isinstance(controller_settings, CaptureSettings):
        return controller_settings

    capture_widget = getattr(obj, "screen_capture_widget", None)
    if capture_widget is not None and capture_widget is not obj:
        return _find_capture_settings_from_object(capture_widget)

    return None


def capture_controller_for_settings(settings: CaptureSettings):
    """Resolve the actual controller owner of this particular settings object."""
    owner = settings.parent()
    while owner is not None:
        if getattr(getattr(owner, "model", None), "capture_settings", None) is settings:
            return owner
        owner = owner.parent()
    return None


def window_capture_session_for_settings(settings: CaptureSettings):
    owner = capture_controller_for_settings(settings)
    return getattr(owner, "window_capture_session", None)
