"""Compact screen scope controls and their saved target projection."""

from __future__ import annotations

import logging
from dataclasses import replace

from PySide6.QtCore import QCoreApplication, Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget
from ui_common.combobox import set_combo_item_enabled
from screph_process.platform_support import supports_screen_capture, capture_scope_supported, supports_window_capture

from screph_capture.desktop_targets import enumerate_monitors
from ..domain.capture_settings import CaptureScopeSettings
from screph_capture.window_contracts import WindowInfo
from .window_target_catalogue import WindowTargetCatalogue
from . import capture_ui_tokens as tokens
from ..platform_messages import screen_capture_unavailable_message

logger = logging.getLogger(__name__)
_AVAILABLE_ROLE = Qt.ItemDataRole.UserRole + 1


class CaptureScopePicker(QWidget):
    mode_changed = Signal(str)
    target_changed = Signal(dict)
    cursor_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None, *, window_session=None) -> None:
        super().__init__(parent)
        self._settings = CaptureScopeSettings()
        self._updating = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.row_layout = QHBoxLayout()
        self.row_layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.row_layout)

        self.scope_label = QLabel(self)
        self.row_layout.addWidget(self.scope_label)
        self.scope_combo = QComboBox(self)
        self.scope_combo.setMinimumWidth(170)
        self.row_layout.addWidget(self.scope_combo)
        self.cursor_checkbox = QCheckBox(self)
        self.row_layout.addWidget(self.cursor_checkbox)
        self.row_layout.addStretch(1)

        self.target_row = QWidget(self)
        self.target_layout = QHBoxLayout(self.target_row)
        self.target_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.target_row)
        self.target_combo = QComboBox(self.target_row)
        self.target_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.target_combo.setMinimumContentsLength(24)
        self.target_combo.setMinimumWidth(200)
        self.target_layout.addWidget(self.target_combo, 1)
        self.refresh_button = QPushButton("⟳", self.target_row)
        self.refresh_button.setFixedWidth(32)
        self.target_layout.addWidget(self.refresh_button)
        self.status_label = QLabel(self.target_row)
        self.status_label.setWordWrap(True)
        self.target_layout.addWidget(self.status_label)

        self.window_catalogue = WindowTargetCatalogue(self, session=window_session)
        self.window_catalogue.changed.connect(self._render_windows)
        self.window_catalogue.selection_changed.connect(self._window_selected)
        self.scope_combo.setObjectName("captureScopeCombo")
        self.target_combo.setObjectName("captureTargetCombo")
        self.refresh_button.setObjectName("refreshCaptureTargets")
        self.scope_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.target_combo.currentIndexChanged.connect(self._on_target_changed)
        self.cursor_checkbox.toggled.connect(self._on_cursor_changed)
        self.refresh_button.clicked.connect(self.refresh_targets)
        self.set_compact_mode(False)
        self.retranslate_ui()

    def current_mode(self) -> str:
        if not supports_screen_capture():
            return self._settings.mode
        return str(self.scope_combo.currentData() or "selected_region")

    def set_compact_mode(self, compact: bool) -> None:
        self.row_layout.setSpacing(tokens.spacing(compact))
        self.target_layout.setSpacing(tokens.spacing(compact))
        self.layout().setSpacing(tokens.spacing(compact))

    def get_settings(self) -> CaptureScopeSettings:
        if not supports_screen_capture() or not capture_scope_supported(self._settings.mode):
            return replace(self._settings)
        mode = self.current_mode()
        settings = replace(
            self._settings, mode=mode,
            window_capture_cursor=self.cursor_checkbox.isChecked(),
        )
        data = self.target_combo.currentData()
        target = data if isinstance(data, dict) else {}
        if mode == "selected_monitor":
            settings = replace(settings, monitor_device_name=str(target.get("device_name") or ""))
        return settings

    def set_settings(self, settings: CaptureScopeSettings) -> None:
        was_updating, self._updating = self._updating, True
        try:
            self._settings = replace(settings)
            self.scope_combo.setCurrentIndex(max(0, self.scope_combo.findData(settings.mode)))
            self.cursor_checkbox.setChecked(settings.window_capture_cursor)
            self.target_combo.clear()
            if supports_screen_capture():
                if settings.mode == "selected_window" and supports_window_capture():
                    self._populate_windows(settings)
                elif settings.mode == "selected_monitor":
                    self._populate_monitors(settings)
                else:
                    self.target_combo.addItem(
                        QCoreApplication.translate(
                            "CaptureSourcePanel", "Цель не требуется"
                        ),
                        None,
                    )
            else:
                self.target_combo.addItem(
                    QCoreApplication.translate(
                        "CaptureSourcePanel",
                        "Захват рабочего стола недоступен на этой платформе",
                    ),
                    None,
                )
            self._sync_visibility()
            self._update_status()
        finally:
            self._updating = was_updating

    def set_window_capture_session(self, session) -> None:
        self.window_catalogue.set_session(session)
        if self.current_mode() == "selected_window" and supports_window_capture():
            self.window_catalogue.refresh()

    def refresh_targets(self) -> None:
        if not supports_screen_capture():
            return
        if self.current_mode() == "selected_window" and supports_window_capture():
            self.window_catalogue.refresh()
        else:
            self.set_settings(self.get_settings())

    def _populate_windows(self, settings: CaptureScopeSettings) -> None:
        self._render_windows()
        if not self.window_catalogue.windows and not self.window_catalogue.loading:
            self.window_catalogue.refresh()

    def _render_windows(self) -> None:
        if self.current_mode() != "selected_window":
            return
        was_updating, self._updating = self._updating, True
        try:
            self.target_combo.clear()
            self.target_combo.addItem(QCoreApplication.translate("CaptureSourcePanel", "Окно не выбрано"), None)
            selected = self.window_catalogue.pending_window or self.window_catalogue.selected_window
            selected_index = -1
            for window in self.window_catalogue.windows:
                self._add_target(
                    QCoreApplication.translate("CaptureSourcePanel", "{title} | {provider} | PID {process_id}").format(
                        title=window.title or QCoreApplication.translate("CaptureSourcePanel", "Окно без заголовка"),
                        provider=window.reference.provider, process_id=window.process_id,
                    ), window, available=True,
                )
                if selected is not None and window.reference == selected.reference:
                    selected_index = self.target_combo.count() - 1
            if selected is not None and selected_index < 0:
                self._add_target(selected.title, selected, available=True)
                selected_index = self.target_combo.count() - 1
            if selected_index >= 0:
                self.target_combo.setCurrentIndex(selected_index)
            elif self._settings.window_hint is not None:
                hint = self._settings.window_hint
                self._add_target(
                    QCoreApplication.translate("CaptureSourcePanel", "{title} (требуется выбор окна)").format(
                        title=hint.title or QCoreApplication.translate("CaptureSourcePanel", "Окно без заголовка"),
                    ), {"window_hint": hint.to_dict()}, available=False,
                )
                self.target_combo.setCurrentIndex(self.target_combo.count() - 1)
            self._update_status()
        finally:
            self._updating = was_updating

    def _window_selected(self, window) -> None:
        self._settings = replace(self._settings, window_hint=window.hint if window else None)
        self._render_windows()
        self.target_changed.emit({"window_hint": window.hint.to_dict()} if window else {})

    def _populate_monitors(self, settings: CaptureScopeSettings) -> None:
        if not supports_screen_capture():
            return
        self.target_combo.addItem(QCoreApplication.translate("CaptureSourcePanel", "Монитор не выбран"), None)
        try:
            for monitor in enumerate_monitors():
                rect = monitor.rect
                label = QCoreApplication.translate("CaptureSourcePanel", "{device}: {width}x{height} @ ({left}, {top}){primary}").format(
                    device=monitor.device_name, width=rect.width, height=rect.height,
                    left=rect.left, top=rect.top,
                    primary=QCoreApplication.translate("CaptureSourcePanel", " (основной)") if monitor.primary else "",
                )
                self._add_target(label, {"device_name": monitor.device_name}, available=True)
        except Exception:
            logger.exception("Failed to enumerate monitors in CaptureScopePicker")
        if not settings.monitor_device_name:
            return
        normalized = settings.monitor_device_name.casefold()
        for index in range(1, self.target_combo.count()):
            if self.target_combo.itemData(index)["device_name"].casefold() == normalized:
                self.target_combo.setCurrentIndex(index)
                return
        self._add_target(
            QCoreApplication.translate("CaptureSourcePanel", "{device} (недоступен)").format(device=settings.monitor_device_name),
            {"device_name": settings.monitor_device_name}, available=False,
        )
        self.target_combo.setCurrentIndex(self.target_combo.count() - 1)

    def _add_target(self, label: str, target: object, *, available: bool) -> None:
        self.target_combo.addItem(label, target)
        self.target_combo.setItemData(self.target_combo.count() - 1, available, _AVAILABLE_ROLE)

    def _on_mode_changed(self) -> None:
        if self._updating:
            return
        mode = self.current_mode()
        self.set_settings(replace(self._settings, mode=mode))
        self.mode_changed.emit(mode)

    def _on_target_changed(self) -> None:
        if self._updating:
            return
        data = self.target_combo.currentData()
        if self.current_mode() == "selected_window":
            if data is None or isinstance(data, WindowInfo):
                self.window_catalogue.choose(data)
            return
        self._settings = self.get_settings()
        self._update_status()
        data = self.target_combo.currentData()
        self.target_changed.emit(data if isinstance(data, dict) else {})

    def _on_cursor_changed(self, checked: bool) -> None:
        if self._updating:
            return
        self._settings = replace(self._settings, window_capture_cursor=checked)
        self.cursor_changed.emit(checked)

    def _sync_visibility(self) -> None:
        mode = self.current_mode()
        has_target = mode in {"selected_window", "selected_monitor"}
        self.target_row.setVisible(has_target)
        for widget in (self.target_combo, self.refresh_button, self.status_label):
            widget.setVisible(has_target)
        target_supported = capture_scope_supported(mode)
        self.target_combo.setEnabled(target_supported)
        self.refresh_button.setEnabled(target_supported)
        self.cursor_checkbox.setVisible(mode in {"selected_window", "follow_active_window"})
        self.cursor_checkbox.setEnabled(supports_window_capture())

    def _update_status(self) -> None:
        mode = self.current_mode()
        data = self.target_combo.currentData()
        available = self.target_combo.currentData(_AVAILABLE_ROLE)
        if mode == "selected_window":
            text = (
                QCoreApplication.translate("CaptureSourcePanel", "Получение списка окон…") if self.window_catalogue.loading
                else QCoreApplication.translate("CaptureSourcePanel", "⚠ {error}").format(error=self.window_catalogue.error) if self.window_catalogue.error
                else QCoreApplication.translate("CaptureSourcePanel", "Окно не выбрано") if not data
                else "" if available else QCoreApplication.translate("CaptureSourcePanel", "Выберите окно заново")
            )
        elif mode == "selected_monitor":
            text = (
                QCoreApplication.translate("CaptureSourcePanel", "Монитор не выбран") if not data
                else "" if available else QCoreApplication.translate("CaptureSourcePanel", "⚠ Монитор недоступен")
            )
        else:
            text = ""
        self.status_label.setText(text)

    def retranslate_ui(self) -> None:
        was_updating, self._updating = self._updating, True
        try:
            self.scope_label.setText(QCoreApplication.translate("CaptureSourcePanel", "Область захвата:"))
            self.cursor_checkbox.setText(QCoreApplication.translate("CaptureSourcePanel", "Курсор"))
            self.scope_combo.setEnabled(supports_screen_capture())
            self.scope_combo.setToolTip(screen_capture_unavailable_message())
            self.refresh_button.setToolTip(QCoreApplication.translate("CaptureSourcePanel", "Обновить список целей захвата"))
            self.refresh_button.setAccessibleName(QCoreApplication.translate("CaptureSourcePanel", "Обновить список целей захвата"))
            self.scope_combo.clear()
            if supports_screen_capture():
                self.scope_combo.addItem(QCoreApplication.translate("CaptureSourcePanel", "Выбранная область"), "selected_region")
                self.scope_combo.addItem(QCoreApplication.translate("CaptureSourcePanel", "Выбранный монитор"), "selected_monitor")
                self.scope_combo.addItem(QCoreApplication.translate("CaptureSourcePanel", "Активный монитор"), "active_monitor")
                self.scope_combo.addItem(QCoreApplication.translate("CaptureSourcePanel", "Выбранное окно"), "selected_window")
                self.scope_combo.addItem(QCoreApplication.translate("CaptureSourcePanel", "Следовать за активным окном"), "follow_active_window")
                for index in range(self.scope_combo.count()):
                    if not capture_scope_supported(self.scope_combo.itemData(index)):
                        set_combo_item_enabled(self.scope_combo, index, False)
                        self.scope_combo.setItemData(index, QCoreApplication.translate("CaptureSourcePanel", "Этот режим захвата недоступен на этой платформе"), Qt.ItemDataRole.ToolTipRole)
                self.set_settings(self._settings)
            else:
                self.scope_combo.setEnabled(False)
                self.target_combo.clear()
                self.target_combo.addItem(
                    QCoreApplication.translate(
                        "CaptureSourcePanel",
                        "Захват рабочего стола недоступен на этой платформе",
                    ),
                    None,
                )
                self.target_row.hide()
                self.hide()
        finally:
            self._updating = was_updating
