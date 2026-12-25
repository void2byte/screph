"""Controller for automatic capture storage and memory cache settings."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, Optional

from PySide6.QtCore import QCoreApplication, QObject, Signal
from PySide6.QtWidgets import (
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from ..domain.capture_settings import (
    CANONICAL_CAPTURE_MODES,
    normalize_capture_mode_name,
)

if TYPE_CHECKING:
    from ..domain.capture_settings import BufferSettings, CaptureSettings

logger = logging.getLogger(__name__)


class BufferSettingsDialog(QDialog):
    """Dialog for the upper limit of the adaptive memory cache."""

    def __init__(self, buffer_settings: "BufferSettings", parent=None):
        super().__init__(parent)
        self.buffer_settings = buffer_settings
        self.setWindowTitle(self.tr("Кэш кадров"))
        self.setModal(True)
        self.resize(400, 220)
        self._setup_ui()
        self._load_settings()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        main_group = QGroupBox(self.tr("Память"))
        main_layout = QVBoxLayout(main_group)

        size_layout = QHBoxLayout()
        size_layout.addWidget(QLabel(self.tr("Максимум кэша (МБ):")))
        self.size_spinbox = QSpinBox()
        self.size_spinbox.setRange(16, 1024)
        self.size_spinbox.setSuffix(self.tr(" МБ"))
        size_layout.addWidget(self.size_spinbox)
        size_layout.addStretch()
        main_layout.addLayout(size_layout)

        layout.addWidget(main_group)

        info_group = QGroupBox(self.tr("Информация"))
        info_layout = QVBoxLayout(info_group)
        info_label = QLabel(
            self.tr(
                "Кадры автоматически сохраняются на диск. Память используется как кэш, "
                "размер которого адаптируется к доступной памяти и не превышает заданный максимум. "
                "Все кадры остаются доступны после вытеснения из кэша."
            )
        )
        info_label.setWordWrap(True)
        info_layout.addWidget(info_label)
        layout.addWidget(info_group)

        buttons_layout = QHBoxLayout()
        buttons_layout.addStretch()

        ok_button = QPushButton(self.tr("OK"))
        ok_button.clicked.connect(self.accept)
        buttons_layout.addWidget(ok_button)

        cancel_button = QPushButton(self.tr("Отмена"))
        cancel_button.clicked.connect(self.reject)
        buttons_layout.addWidget(cancel_button)

        layout.addLayout(buttons_layout)

    def _load_settings(self) -> None:
        self.size_spinbox.setValue(self.buffer_settings.size_mb)

    def get_settings(self) -> Dict[str, Any]:
        return {
            "size_mb": self.size_spinbox.value(),
        }


class CaptureModeController(QObject):
    """Coordinates capture mode changes for the UI layer."""

    mode_changed = Signal(str, str)
    buffer_settings_updated = Signal(dict)
    error_occurred = Signal(str)

    def __init__(
        self,
        capture_settings: "CaptureSettings",
        parent=None,
    ):
        super().__init__(parent)
        self.capture_settings = capture_settings
        self._last_mode = self._normalize_mode_name(self.capture_settings.current_mode)
        self._mode_initialized = {mode_name: True for mode_name in CANONICAL_CAPTURE_MODES}
        self._connect_signals()
        logger.info("CaptureModeController initialized")

    @staticmethod
    def _normalize_mode_name(mode_name: str) -> str:
        return normalize_capture_mode_name(mode_name)

    def _connect_signals(self) -> None:
        self.capture_settings.mode_changed.connect(self._on_mode_changed)
        self.capture_settings.buffer_settings_changed.connect(
            self._on_buffer_settings_changed
        )

    def _on_mode_changed(self, new_mode: str) -> None:
        normalized_new_mode = self._normalize_mode_name(new_mode)
        old_mode = self._last_mode
        if old_mode == normalized_new_mode:
            return
        self._last_mode = normalized_new_mode
        self.mode_changed.emit(old_mode, normalized_new_mode)
        logger.info("Capture mode changed: %s -> %s", old_mode, normalized_new_mode)

    def _on_buffer_settings_changed(self, buffer_settings) -> None:
        payload = {
            "size_mb": buffer_settings.size_mb,
        }
        self.buffer_settings_updated.emit(payload)
        logger.info("Buffer settings updated: %s", payload)

    def show_buffer_settings_dialog(self, parent=None) -> bool:
        try:
            current_mode = self.capture_settings.get_current_mode_info()
            if not current_mode.supports_buffer_settings:
                self.error_occurred.emit(
                    QCoreApplication.translate(
                        "CaptureMessages",
                        "Текущий режим не поддерживает настройки буфера",
                    )
                )
                return False

            dialog = BufferSettingsDialog(self.capture_settings.buffer_settings, parent)
            if dialog.exec() != QDialog.Accepted:
                return False

            new_settings = dialog.get_settings()
            self.capture_settings.update_buffer_settings(
                size_mb=new_settings["size_mb"],
            )
            return True
        except Exception as exc:
            logger.error("Error showing buffer dialog: %s", exc)
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Ошибка при настройке буфера: {exc}",
            ).format(exc=exc))
            return False

    def get_current_mode_info(self) -> Dict[str, Any]:
        current_mode = self.capture_settings.get_current_mode_info()
        return {
            "name": current_mode.name,
            "display_name": current_mode.display_name,
            "description": current_mode.description,
            "supports_buffer_settings": current_mode.supports_buffer_settings,
            "initialized": self._mode_initialized.get(current_mode.name, False),
            "buffer_settings": (
                {
                    "size_mb": self.capture_settings.buffer_settings.size_mb,
                }
                if current_mode.supports_buffer_settings
                else None
            ),
        }

    def get_available_modes(self) -> Dict[str, Dict[str, Any]]:
        result: Dict[str, Dict[str, Any]] = {}
        for name, mode in self.capture_settings.get_available_modes().items():
            result[name] = {
                "name": mode.name,
                "display_name": mode.display_name,
                "description": mode.description,
                "supports_buffer_settings": mode.supports_buffer_settings,
                "initialized": self._mode_initialized.get(name, False),
            }
        return result

    def switch_to_mode(self, mode_name: str) -> bool:
        normalized_mode = self._normalize_mode_name(mode_name)
        if normalized_mode not in self.capture_settings.get_available_modes():
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Режим {mode_name} недоступен",
            ).format(mode_name=mode_name))
            return False
        if normalized_mode == self._normalize_mode_name(self.capture_settings.current_mode):
            return True
        if not self.capture_settings.set_mode(normalized_mode):
            self.error_occurred.emit(QCoreApplication.translate(
                "CaptureMessages",
                "Не удалось активировать режим {mode_name}",
            ).format(mode_name=mode_name))
            return False
        return True

    def is_mode_ready(self, mode_name: str) -> bool:
        return self._mode_initialized.get(self._normalize_mode_name(mode_name), False)

    def cleanup(self) -> None:
        logger.info("CaptureModeController cleaned up")
