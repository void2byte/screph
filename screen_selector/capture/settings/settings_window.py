#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Window for advanced image-sequence capture settings."""

from __future__ import annotations

import sys

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
)

from ..domain.capture_settings import CaptureSettings, ImageSeriesSettings
from .fast_capture_settings import FastCaptureSettingsWidget


class AdvancedSettingsWindow(QDialog):
    """Stores advanced settings that still apply to frame-sequence capture."""

    settings_applied = Signal(dict)
    settings_saved = Signal(dict)

    def __init__(self, capture_settings: CaptureSettings | None = None, parent=None):
        super().__init__(parent)
        self.capture_settings = capture_settings or CaptureSettings(self)

        self.setWindowTitle(self.tr("Расширенные настройки"))
        self.setMinimumSize(640, 420)
        self.resize(720, 500)

        self.current_settings = {}
        self.has_unsaved_changes = False

        self.layout = QVBoxLayout(self)
        self.tab_widget = QTabWidget()
        self.layout.addWidget(self.tab_widget)

        self._create_tabs()
        self._create_buttons()
        self._load_initial_settings()

        self.image_series_settings.settings_changed.connect(
            self._on_image_series_settings_changed
        )

    def _create_tabs(self):
        self.image_series_settings = FastCaptureSettingsWidget(self)
        tab_index = self.tab_widget.addTab(
            self.image_series_settings, self.tr("Серия изображений")
        )
        self.tab_widget.setTabToolTip(
            tab_index,
            self.tr(
                "Параметры кодирования и серии кадров для frame-by-frame захвата."
            ),
        )

    def _create_buttons(self):
        buttons_layout = QHBoxLayout()

        self.reset_btn = QPushButton(self.tr("Сбросить"))
        self.reset_btn.setToolTip(
            self.tr("Сбросить настройки к значениям по умолчанию")
        )
        self.reset_btn.clicked.connect(self._reset_settings)
        buttons_layout.addWidget(self.reset_btn)

        buttons_layout.addStretch()

        self.apply_btn = QPushButton(self.tr("Применить"))
        self.apply_btn.setToolTip(
            self.tr("Применить и сохранить текущие настройки")
        )
        self.apply_btn.clicked.connect(self._apply_settings)
        self.apply_btn.setEnabled(False)
        buttons_layout.addWidget(self.apply_btn)

        self.save_btn = QPushButton(self.tr("Сохранить"))
        self.save_btn.setToolTip(
            self.tr("Сохранить настройки и оставить окно открытым")
        )
        self.save_btn.clicked.connect(self._save_settings)
        self.save_btn.setEnabled(False)
        buttons_layout.addWidget(self.save_btn)

        self.cancel_btn = QPushButton(self.tr("Отмена"))
        self.cancel_btn.setToolTip(self.tr("Закрыть окно"))
        self.cancel_btn.clicked.connect(self.reject)
        buttons_layout.addWidget(self.cancel_btn)

        self.layout.addLayout(buttons_layout)

    def _on_image_series_settings_changed(self, settings_dict):
        self.current_settings["image_series"] = ImageSeriesSettings(**settings_dict)
        self.has_unsaved_changes = True
        self._update_buttons_state()

    def _update_buttons_state(self):
        self.apply_btn.setEnabled(self.has_unsaved_changes)
        self.save_btn.setEnabled(self.has_unsaved_changes)

    def _serialize_settings(self) -> dict:
        settings_dict = {}
        for name, settings in self.current_settings.items():
            if hasattr(settings, "__dict__"):
                settings_dict[name] = dict(settings.__dict__)
            else:
                settings_dict[name] = settings
        return settings_dict

    def _commit_settings(self) -> dict:
        settings = self.image_series_settings.get_settings()
        self.capture_settings.update_image_series_settings(
            format=settings.format,
            png_compression_level=settings.png_compression_level,
            jpg_quality=settings.jpg_quality,
            grayscale=settings.grayscale,
            channel=settings.channel,
            strip_alpha=settings.strip_alpha,
            max_frames=settings.max_frames,
            auto_cleanup=settings.auto_cleanup,
            filename_template=settings.filename_template,
        )
        applied_settings = self.capture_settings.image_series_settings
        self.current_settings["image_series"] = ImageSeriesSettings(
            **dict(applied_settings.__dict__)
        )
        self.has_unsaved_changes = False
        self._update_buttons_state()
        return self._serialize_settings()

    def _apply_settings(self, notify: bool = True):
        try:
            serialized = self._commit_settings()
            self.settings_applied.emit(serialized)
            if notify:
                QMessageBox.information(
                    self,
                    self.tr("Настройки применены"),
                    self.tr(
                        "Настройки применены к захвату и сохранены для следующих запусков."
                    ),
                )
        except Exception as exc:
            QMessageBox.critical(
                self,
                self.tr("Ошибка"),
                self.tr(f"Ошибка при применении настроек: {exc}"),
            )

    def _save_settings(self, notify: bool = True):
        try:
            serialized = self._commit_settings()
            self.settings_saved.emit(serialized)
            if notify:
                QMessageBox.information(
                    self,
                    self.tr("Настройки сохранены"),
                    self.tr(
                        "Настройки сохранены и будут использоваться в новых сессиях захвата."
                    ),
                )
        except Exception as exc:
            QMessageBox.critical(
                self,
                self.tr("Ошибка сохранения"),
                self.tr(f"Ошибка при сохранении настроек: {exc}"),
            )

    def _reset_settings(self):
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
            default_settings = ImageSeriesSettings()
            self.current_settings["image_series"] = default_settings
            self.image_series_settings.set_settings(default_settings)
            self.has_unsaved_changes = True
            self._update_buttons_state()
            QMessageBox.information(
                self,
                self.tr("Настройки сброшены"),
                self.tr("Настройки сброшены к значениям по умолчанию."),
            )
        except Exception as exc:
            QMessageBox.critical(
                self,
                self.tr("Ошибка"),
                self.tr(f"Ошибка при сбросе настроек: {exc}"),
            )

    def _load_initial_settings(self):
        try:
            current = self.capture_settings.image_series_settings
            self.current_settings["image_series"] = ImageSeriesSettings(
                **dict(current.__dict__)
            )
            self.image_series_settings.set_settings(current)
            self.has_unsaved_changes = False
            self._update_buttons_state()
        except Exception:
            default_settings = ImageSeriesSettings()
            self.current_settings["image_series"] = default_settings
            self.image_series_settings.set_settings(default_settings)
            self.has_unsaved_changes = False
            self._update_buttons_state()

    def get_current_settings(self, mode: str):
        return self.current_settings.get(mode)

    def closeEvent(self, event):
        if not self.has_unsaved_changes:
            event.accept()
            return

        reply = QMessageBox.question(
            self,
            self.tr("Несохраненные изменения"),
            self.tr("Сохранить изменения перед закрытием?"),
        )
        if reply == QMessageBox.Yes:
            self._save_settings(notify=False)
            event.accept()
        elif reply == QMessageBox.No:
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
    window.show()
    sys.exit(app.exec())
