import logging

from PySide6.QtWidgets import QWidget


class FocusHandler:
    """Decide whether an annotation may finish when its editor loses focus."""

    def __init__(self, widget: QWidget, settings_reader):
        self.widget = widget
        self.settings_reader = settings_reader
        self.logger = getattr(widget, "logger", logging.getLogger(__name__))
        self.auto_hide_on_focus_loss: bool = True
        self.focus_loss_scope: str = (
            "screen_selector_only"  # screen_selector_only | any
        )

    def _read_setting(self, key: str, default):
        getter = getattr(self.settings_reader, "get_setting", None)
        if callable(getter):
            return getter(key, default)
        getter = getattr(self.settings_reader, "get", None)
        if callable(getter):
            return getter(key, default)
        raise RuntimeError(
            f"Voice focus settings reader does not support get_setting/get: {type(self.settings_reader).__name__}"
        )

    # --- Behaviour settings ---
    def load_settings(self) -> None:
        try:
            value = self._read_setting("ui_behavior.auto_hide_on_focus_loss", True)
            self.auto_hide_on_focus_loss = bool(value)
            self.logger.debug("auto_hide_on_focus_loss=%s", self.auto_hide_on_focus_loss)
            scope_value = self._read_setting(
                "ui_behavior.focus_loss_scope", "screen_selector_only"
            )
            self.focus_loss_scope = str(scope_value)
            self.logger.debug("focus_loss_scope=%r", self.focus_loss_scope)
        except Exception as e:
            self.logger.warning("Failed to load focus loss settings: %s", e)
            self.auto_hide_on_focus_loss = True
            self.focus_loss_scope = "screen_selector_only"

    def should_finalize_annotation(self) -> bool:
        self.load_settings()
        if not self.auto_hide_on_focus_loss or self._is_in_settings_context():
            return False
        return self.focus_loss_scope == "any" or (
            self.focus_loss_scope == "screen_selector_only"
            and self._is_in_screen_selector_context()
        )

    def _is_in_settings_context(self) -> bool:
        parent = self.widget.parentWidget()
        while parent is not None:
            if (
                type(parent).__name__ in ("SettingsTab", "QTabWidget", "QDialog")
                or "settings" in parent.objectName().lower()
            ):
                return True
            parent = parent.parentWidget()
        return False

    def _is_in_screen_selector_context(self) -> bool:
        parent = self.widget.parentWidget()
        while parent is not None:
            if (
                "screen_selector" in type(parent).__module__
                or "screen_selector" in type(parent).__name__.lower()
                or "screen_selector" in parent.objectName().lower()
            ):
                return True
            parent = parent.parentWidget()
        return False
