from __future__ import annotations

from PySide6.QtCore import Signal

from gui.base_tab import BaseTab
from screen_selector.capture.settings.capture_settings_editor import (
    CaptureSettingsEditorWidget,
)
from screen_selector.capture.settings.capture_settings_resolver import (
    resolve_capture_settings,
)


class CaptureSettingsTab(BaseTab):
    """Main-window wrapper around the shared capture settings editor."""

    settings_changed = Signal()
    storage_settings_requested = Signal()
    SOURCE_TYPES = CaptureSettingsEditorWidget.SOURCE_TYPES
    BACKENDS = CaptureSettingsEditorWidget.BACKENDS

    def __init__(self, settings_manager=None, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self.capture_settings = resolve_capture_settings(
            parent=self,
            settings_manager=settings_manager,
        )
        self.editor = CaptureSettingsEditorWidget(
            self.capture_settings,
            self,
            settings_manager=settings_manager,
            auto_apply=True,
        )
        self.layout.addWidget(self.editor)
        self.editor.settings_changed.connect(lambda _payload: self.settings_changed.emit())
        self.editor.storage_settings_requested.connect(self.storage_settings_requested.emit)
        self._install_editor_aliases()

    def _install_editor_aliases(self) -> None:
        for name in CaptureSettingsEditorWidget.ALIASED_WIDGET_NAMES:
            setattr(self, name, getattr(self.editor, name))

    def load_settings(self) -> None:
        self.editor.capture_settings = self.capture_settings
        self.editor.load_settings()
        self._install_editor_aliases()

    def _save_settings(self, *args) -> None:
        del args
        self.editor.capture_settings = self.capture_settings
        self.editor.apply_settings()

    def _on_source_type_changed(self, *args) -> None:
        del args
        self.editor._on_source_type_changed()

    def _on_user_actions_enabled_toggled(self, enabled: bool) -> None:
        del enabled
        self.editor._on_user_actions_changed()

    def _sync_user_actions_controls(self) -> None:
        self.editor._sync_user_actions_controls()

    def _sync_source_dependent_controls(self) -> None:
        self.editor._sync_source_dependent_controls()

    def retranslate_ui(self) -> None:
        self.editor.retranslate_ui()
