#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Dialog wrapper around the shared capture settings editor."""

from __future__ import annotations

from ui_common import notifications

import logging
import sys

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
)

from ..domain.capture_settings import CaptureSettings
from .capture_settings_editor import CaptureSettingsEditorWidget
from .capture_settings_resolver import resolve_capture_settings

logger = logging.getLogger(__name__)


class AdvancedSettingsWindow(QDialog):
    """Advanced capture settings dialog used from the selector capture panel."""

    settings_applied = Signal(dict)
    settings_saved = Signal(dict)
    storage_settings_requested = Signal()

    def __init__(
        self,
        capture_settings: CaptureSettings | None = None,
        parent=None,
        *,
        settings_manager=None,
    ):
        super().__init__(parent)
        self.capture_settings = capture_settings or resolve_capture_settings(
            parent=parent,
            settings_manager=settings_manager,
        )

        self.setWindowTitle(self.tr("Расширенные настройки"))
        self.setMinimumSize(700, 520)
        self.resize(780, 620)

        self.layout = QVBoxLayout(self)
        self.tab_widget = QTabWidget(self)
        self.layout.addWidget(self.tab_widget)

        self.editor = CaptureSettingsEditorWidget(
            self.capture_settings,
            self,
            settings_manager=settings_manager,
            auto_apply=False,
        )
        tab_index = self.tab_widget.addTab(self.editor, self.tr("Захват"))
        self.tab_widget.setTabToolTip(
            tab_index,
            self.tr("Полный набор настроек захвата."),
        )

        self.current_settings = self.editor.current_settings
        self.has_unsaved_changes = False
        self._install_editor_aliases()
        self._create_buttons()
        self.editor.dirty_changed.connect(self._on_editor_dirty_changed)
        self.editor.settings_changed.connect(self._on_editor_settings_changed)
        self.editor.storage_settings_requested.connect(self.storage_settings_requested.emit)
        self._update_buttons_state()

        from .agent_projection import CaptureSettingsProjection

        # Capture the pristine baseline before this dialog can accept edits.
        self._agent_projection = CaptureSettingsProjection(self)
        self._projection_was_closed = False

    def _install_editor_aliases(self) -> None:
        for name in CaptureSettingsEditorWidget.ALIASED_WIDGET_NAMES:
            setattr(self, name, getattr(self.editor, name))

    def select_settings_page(self, page: str) -> bool:
        editor_index = self.tab_widget.indexOf(self.editor)
        if editor_index >= 0:
            self.tab_widget.setCurrentIndex(editor_index)
        selector = getattr(self.editor, "select_settings_page", None)
        return bool(selector(page) if callable(selector) else False)

    def select_action_cv_llm_settings_tab(self) -> bool:
        return self.select_settings_page(
            CaptureSettingsEditorWidget.ACTION_CV_LLM_TAB_KEY
        )

    def _create_buttons(self) -> None:
        buttons_layout = QHBoxLayout()

        self.reset_btn = QPushButton(self.tr("Сбросить"))
        self.reset_btn.setToolTip(
            self.tr("Сбросить настройки к значениям по умолчанию")
        )
        self.reset_btn.clicked.connect(self._reset_settings)
        buttons_layout.addWidget(self.reset_btn)

        buttons_layout.addStretch()

        self.apply_btn = QPushButton(self.tr("Применить"))
        self.apply_btn.setToolTip(self.tr("Применить и сохранить текущие настройки"))
        self.apply_btn.clicked.connect(self._apply_settings)
        buttons_layout.addWidget(self.apply_btn)

        self.save_btn = QPushButton(self.tr("Сохранить"))
        self.save_btn.setToolTip(
            self.tr("Сохранить настройки и оставить окно открытым")
        )
        self.save_btn.clicked.connect(self._save_settings)
        buttons_layout.addWidget(self.save_btn)

        self.cancel_btn = QPushButton(self.tr("Отмена"))
        self.cancel_btn.setToolTip(self.tr("Закрыть окно"))
        self.cancel_btn.clicked.connect(self.reject)
        buttons_layout.addWidget(self.cancel_btn)

        self.layout.addLayout(buttons_layout)

    def _on_editor_dirty_changed(self, dirty: bool) -> None:
        self.has_unsaved_changes = bool(dirty)
        self.current_settings = self.editor.current_settings
        self._update_buttons_state()

    def _on_editor_settings_changed(self, settings: dict) -> None:
        self.current_settings = self.editor.current_settings
        self.has_unsaved_changes = False
        self._update_buttons_state()
        self._install_editor_aliases()

    def _update_buttons_state(self) -> None:
        self.apply_btn.setEnabled(self.has_unsaved_changes)
        self.save_btn.setEnabled(self.has_unsaved_changes)

    def _commit_settings(self) -> dict:
        serialized = self.editor.apply_settings()
        self._agent_projection.reset_baseline()
        self.current_settings = self.editor.current_settings
        self.has_unsaved_changes = False
        self._update_buttons_state()
        self._install_editor_aliases()
        return serialized

    def _apply_settings(self, notify: bool = True) -> None:
        try:
            serialized = self._commit_settings()
            self.settings_applied.emit(serialized)
            if notify:
                notifications.information(
                    self,
                    self.tr("Настройки применены"),
                    self.tr(
                        "Настройки применены к захвату и сохранены для следующих запусков."
                    ),
                )
        except Exception as exc:
            logger.exception("Failed to apply capture settings")
            if not notify:
                raise
            notifications.critical(
                self,
                self.tr("Ошибка"),
                self.tr("Ошибка при применении настроек: {error}").format(error=exc),
            )

    def _save_settings(self, notify: bool = True) -> None:
        try:
            serialized = self._commit_settings()
            self.settings_saved.emit(serialized)
            if notify:
                notifications.information(
                    self,
                    self.tr("Настройки сохранены"),
                    self.tr(
                        "Настройки сохранены и будут использоваться в новых сессиях захвата."
                    ),
                )
        except Exception as exc:
            logger.exception("Failed to save capture settings")
            if not notify:
                raise
            notifications.critical(
                self,
                self.tr("Ошибка сохранения"),
                self.tr("Ошибка при сохранении настроек: {error}").format(error=exc),
            )

    def _reset_settings(self) -> None:
        reply = QMessageBox.question(
            self,
            self.tr("Сброс настроек"),
            self.tr(
                "Вы уверены, что хотите сбросить все настройки к значениям по умолчанию?"
            ),
        )
        if reply != QMessageBox.Yes:
            return

        try:
            self.editor.reset_to_defaults()
            self.current_settings = self.editor.current_settings
            self.has_unsaved_changes = True
            self._install_editor_aliases()
            self._update_buttons_state()
            notifications.information(
                self,
                self.tr("Настройки сброшены"),
                self.tr("Настройки сброшены к значениям по умолчанию."),
            )
        except Exception as exc:
            notifications.critical(
                self,
                self.tr("Ошибка"),
                self.tr("Ошибка при сбросе настроек: {error}").format(error=exc),
            )

    def _load_initial_settings(self) -> None:
        self.editor.load_settings()
        self.current_settings = self.editor.current_settings
        self.has_unsaved_changes = False
        self._install_editor_aliases()
        self._update_buttons_state()
        if hasattr(self, "_agent_projection"):
            self._agent_projection.reset_baseline()

    def get_current_settings(self, mode: str):
        return self.editor.get_current_settings(mode)

    def showEvent(self, event) -> None:
        if self._projection_was_closed:
            self._agent_projection.refresh_owner_snapshot()
            self._load_initial_settings()
            self._projection_was_closed = False
        self._agent_projection.activate()
        super().showEvent(event)

    def done(self, result) -> None:
        self._agent_projection.deactivate()
        self._projection_was_closed = True
        super().done(result)

    def closeEvent(self, event) -> None:
        if not self.has_unsaved_changes:
            self._agent_projection.deactivate()
            self._projection_was_closed = True
            event.accept()
            return

        reply = QMessageBox.question(
            self,
            self.tr("Несохраненные изменения"),
            self.tr("Сохранить изменения перед закрытием?"),
        )
        if reply == QMessageBox.Yes:
            self._save_settings(notify=False)
            self._agent_projection.deactivate()
            self._projection_was_closed = True
            event.accept()
        elif reply == QMessageBox.No:
            self._agent_projection.deactivate()
            self._projection_was_closed = True
            event.accept()
        else:
            event.ignore()


if __name__ == "__main__":
    try:
        from gui.theme import configure_platform_darkmode

        configure_platform_darkmode()
    except Exception:
        pass

    app = QApplication(sys.argv)

    try:
        from gui.theme import apply_global_theme

        apply_global_theme(app)
    except Exception:
        pass

    window = AdvancedSettingsWindow()
    window.setAttribute(Qt.WA_DeleteOnClose, True)
    window.show()
    sys.exit(app.exec())
