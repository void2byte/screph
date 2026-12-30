"""Settings and explicit test controls for the Screph Input Emulation Library.

The user selects the backend/device here for library consumers. The primary
consumer is a generated script/program; this tab is not its execution engine.
"""

from ui_common import notifications
from ui_common.non_blocking_dialogs import show_non_blocking_dialog
from ui_common.combobox import set_combo_item_enabled

from PySide6.QtWidgets import (
    QGroupBox,
    QVBoxLayout,
    QHBoxLayout,
    QFormLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QPushButton,
    QFileDialog,
    QPlainTextEdit,
    QComboBox,
    QSlider,
    QScrollArea,
    QWidget,
)
from PySide6.QtCore import QCoreApplication, QIODevice, QSignalBlocker, Qt, QTimer
from copy import deepcopy
from math import isfinite
import os
from pathlib import Path
import logging
import queue
import subprocess
import sys
import threading
import time

from ui_common.scroll_area import install_scroll_area_content_guard

try:
    from PySide6.QtSerialPort import QSerialPort, QSerialPortInfo
except ImportError:
    QSerialPort = None
    QSerialPortInfo = None

from gui.base_tab import BaseTab
from screph_input.settings import (
    ALL_MONITORS_ID,
    DEFAULT_MOUSE_MOVE_DURATION,
    ARDUINO_CONNECTION_MODE_HID,
    ARDUINO_CONNECTION_MODE_SERIAL,
    INPUT_CONNECTION_MODES,
    ARDUINO_USB_PROFILE_COMPATIBLE,
    ARDUINO_USB_PROFILE_HID_ONLY,
    ARDUINO_USB_PROFILE_INPUT_ONLY,
    INPUT_CONNECTION_MODE_FAKER_INPUT,
    INPUT_CONNECTION_MODE_UINPUT,
    InputEmulationSettingsError,
    arduino_usb_profile_settings,
    default_input_emulation_settings,
    load_input_emulation_settings,
    save_input_emulation_draft,
)
from screph_input.input_devices.wrapper import input_emulator
from screph_input.input_devices.emergency import input_safety_coordinator
from screph_input.input_devices.serial_transport import serial_port_identity
from screph_input.backend_profiles import GUI_INPUT_BACKEND_PROFILES, gui_input_backend_supported
from .typing_settings import TypingSettingsWidget
from screph_input.track_paths import bundled_tracks_path, user_tracks_directory
from screph_input.mouse_tracks import MouseTrackError, load_mouse_tracks

logger = logging.getLogger(__name__)


def _normalize_config_monitor_id(raw_monitor_id: object) -> str:
    if isinstance(raw_monitor_id, str):
        value = raw_monitor_id.strip()
        if value and not _is_legacy_numeric_monitor_id(value):
            return value
    raise InputEmulationSettingsError(
        f"Input active_monitor must be a stable desktop display name or 'all', got {raw_monitor_id!r}"
    )


def _is_legacy_numeric_monitor_id(value: str) -> bool:
    try:
        int(value)
    except (TypeError, ValueError):
        return False
    return True


class PortComboBox(QComboBox):
    def __init__(self, on_show_popup=None, on_hide_popup=None, parent=None):
        super().__init__(parent)
        self._on_show_popup = on_show_popup
        self._on_hide_popup = on_hide_popup

    def showPopup(self):
        if self._on_show_popup:
            try:
                self._on_show_popup()
            except Exception:
                pass
        super().showPopup()

    def hidePopup(self):
        if self._on_hide_popup:
            try:
                self._on_hide_popup()
            except Exception:
                pass
        super().hidePopup()


class MouseSpeedEdit(QLineEdit):
    """Show speed while keeping the owner's exact duration until the user edits it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("inputMouseSpeed")
        self.set_duration(DEFAULT_MOUSE_MOVE_DURATION)

    @staticmethod
    def _factor(value) -> float | None:
        if isinstance(value, str):
            value = value.replace(",", ".")
        try:
            factor = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return factor if factor > 0 and isfinite(factor) else None

    def set_duration(self, duration) -> None:
        self._duration = self._factor(duration)
        self._displayed = "" if self._duration is None else format(1.0 / self._duration, ".15g")
        self.setText(self._displayed)

    def duration(self) -> float | None:
        text = self.text().strip().replace(",", ".")
        if text == self._displayed:
            return self._duration
        speed = self._factor(text)
        return self._factor(1.0 / speed) if speed is not None else None


class InputEmulationSettingsTab(BaseTab):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.flash_process = None
        self._flash_reader_thread = None
        self._flash_output_queue = queue.Queue()
        self._flash_output_timer = QTimer(self)
        self._flash_output_timer.setInterval(80)
        self._flash_output_timer.timeout.connect(self._poll_flash_process)
        self._flash_request = None
        self._hid_bootloader_thread = None
        self._bootloader_wait_timer = QTimer(self)
        self._bootloader_wait_timer.setInterval(150)
        self._bootloader_wait_timer.timeout.connect(self._on_bootloader_wait_timeout)
        self._ports_refresh_timer = QTimer(self)
        self._ports_refresh_timer.setInterval(3000)
        self._ports_refresh_timer.timeout.connect(self._on_ports_refresh_timer_timeout)
        self._last_valid_monitor_id = ALL_MONITORS_ID
        self._setup_ui()
        self._connect_signals()
        self.retranslate_ui()

    def _setup_ui(self):
        self.port_group = QGroupBox(self.tr("Порт Arduino"))
        port_group_layout = QVBoxLayout()

        self.connection_mode_label = QLabel(self.tr("Режим связи:"))
        self.connection_mode_combo = QComboBox()
        self.connection_mode_combo.setObjectName("inputConnectionMode")
        self.connection_mode_combo.addItem(
            self.tr("USB HID (рекомендуется)"), ARDUINO_CONNECTION_MODE_HID
        )
        self.connection_mode_combo.addItem(
            self.tr("COM / Serial (legacy)"), ARDUINO_CONNECTION_MODE_SERIAL
        )
        self.connection_mode_combo.addItem(
            self.tr("Стандартные HID-клавиатура и мышь (FakerInput)"),
            INPUT_CONNECTION_MODE_FAKER_INPUT,
        )
        self.connection_mode_combo.addItem(
            self.tr("Драйверные клавиатура и мышь Linux (uinput)"),
            INPUT_CONNECTION_MODE_UINPUT,
        )
        self._apply_platform_backend_choices()

        self.usb_profile_label = QLabel(self.tr("USB-профиль:"))
        self.usb_profile_combo = QComboBox()
        self.usb_profile_combo.addItem(
            self.tr("Совместимый: HID + COM"), ARDUINO_USB_PROFILE_COMPATIBLE
        )
        self.usb_profile_combo.addItem(
            self.tr("HID-only: видимый control (тест)"),
            ARDUINO_USB_PROFILE_HID_ONLY,
        )
        self.usb_profile_combo.addItem(
            self.tr("Input-only: только клавиатура/мышь (тест)"),
            ARDUINO_USB_PROFILE_INPUT_ONLY,
        )
        self.port_label = QLabel(self.tr("COM-порт:"))
        self.port_combo = PortComboBox(
            self._on_ports_popup_shown, self._on_ports_popup_hidden, self
        )
        self.port_combo.setEditable(True)
        self.port_combo.setObjectName("inputSerialPort")
        self.port_combo.setMinimumWidth(200)
        self.refresh_ports_button = QPushButton(self.tr("Обновить"))

        # One form aligns the connection fields in a single column. The themed
        # combo boxes have a maximum width, so a stretch factor on them only
        # floated them in the free space; a trailing stretch keeps them left.
        port_form = QFormLayout()
        port_group_layout.addLayout(port_form)
        port_form.addRow(self.connection_mode_label, self.connection_mode_combo)
        port_form.addRow(self.usb_profile_label, self.usb_profile_combo)
        port_layout = QHBoxLayout()
        port_form.addRow(self.port_label, port_layout)
        port_layout.addWidget(self.port_combo)
        port_layout.addWidget(self.refresh_ports_button)
        port_layout.addStretch(1)
        self.port_group.setLayout(port_group_layout)

        self.input_group = QGroupBox(self.tr("Настройки эмуляции ввода"))
        input_layout = QVBoxLayout()

        monitor_layout = QHBoxLayout()
        self.monitor_label = QLabel(self.tr("Монитор:"))
        self.monitor_combo = QComboBox()
        self.refresh_monitors_button = QPushButton(self.tr("Обновить"))
        self.refresh_monitors_button.setMaximumWidth(80)
        monitor_layout.addWidget(self.monitor_label)
        monitor_layout.addWidget(self.monitor_combo)
        monitor_layout.addWidget(self.refresh_monitors_button)
        monitor_layout.addStretch(1)

        # The baud rate serves the COM connection and avrdude flashing; it
        # belongs with the connection fields, not with typing and mouse speed.
        self.baud_label = QLabel(self.tr("Скорость передачи (бод):"))
        self.baud_edit = QSpinBox()
        self.baud_edit.setMinimum(9600)
        self.baud_edit.setMaximum(115200)
        self.baud_edit.setValue(115200)
        port_form.addRow(self.baud_label, self.baud_edit)

        typing_layout = QHBoxLayout()
        self.typing_label = QLabel(self.tr("Коэффициент скорости печати:"))
        self.typing_slider = QSlider(Qt.Horizontal)
        self.typing_slider.setMinimum(5)
        self.typing_slider.setMaximum(20)
        self.typing_slider.setSingleStep(1)
        self.typing_slider.setValue(10)
        self.typing_value_label = QLabel("1.0")
        self.typing_value_label.setMinimumWidth(40)
        typing_layout.addWidget(self.typing_label)
        typing_layout.addWidget(self.typing_slider, 1)
        typing_layout.addWidget(self.typing_value_label)

        mouse_layout = QHBoxLayout()
        self.mouse_label = QLabel(self.tr("Коэффициент скорости движения мыши:"))
        self.mouse_speed = MouseSpeedEdit(self)
        self.mouse_label.setBuddy(self.mouse_speed)
        mouse_layout.addWidget(self.mouse_label)
        mouse_layout.addWidget(self.mouse_speed, 1)

        input_layout.addLayout(monitor_layout)
        input_layout.addLayout(typing_layout)
        self.typing_preferences = TypingSettingsWidget(self)
        input_layout.addWidget(self.typing_preferences)
        input_layout.addLayout(mouse_layout)
        self.tracks_label = QLabel(self)
        self.tracks_path = QLineEdit(self)
        self.tracks_path.setObjectName("inputMouseTracksPath")
        self.tracks_path.setReadOnly(True)
        self.tracks_label.setBuddy(self.tracks_path)
        tracks_row = QHBoxLayout()
        tracks_row.addWidget(self.tracks_label)
        tracks_row.addWidget(self.tracks_path, 1)
        input_layout.addLayout(tracks_row)
        tracks_actions = QHBoxLayout()
        self.tracks_browse_button = QPushButton(self)
        self.tracks_browse_button.setObjectName("inputMouseTracksBrowse")
        self.tracks_browse_button.clicked.connect(self._browse_mouse_tracks)
        self.tracks_default_button = QPushButton(self)
        self.tracks_default_button.setObjectName("inputMouseTracksDefault")
        self.tracks_default_button.clicked.connect(self.tracks_path.clear)
        self.tracks_collect_button = QPushButton(self)
        self.tracks_collect_button.setObjectName("inputMouseTracksCollect")
        self.tracks_collect_button.clicked.connect(self._open_track_collector)
        tracks_actions.addWidget(self.tracks_browse_button)
        tracks_actions.addWidget(self.tracks_default_button)
        tracks_actions.addWidget(self.tracks_collect_button)
        tracks_actions.addStretch()
        input_layout.addLayout(tracks_actions)
        self.tracks_hint = QLabel(self)
        self.tracks_hint.setWordWrap(True)
        input_layout.addWidget(self.tracks_hint)
        self.input_group.setLayout(input_layout)

        self.flash_group = QGroupBox(self.tr("Прошивка Arduino"))
        flash_layout = QVBoxLayout()

        avrdude_layout = QHBoxLayout()
        self.avrdude_label = QLabel(self.tr("Путь к avrdude.exe:"))
        default_settings = default_input_emulation_settings()
        default_avrdude_path = default_settings["avrdude_path"]
        self.avrdude_path_edit = QLineEdit(default_avrdude_path)
        self.avrdude_browse_button = QPushButton(self.tr("Обзор..."))
        avrdude_layout.addWidget(self.avrdude_label)
        avrdude_layout.addWidget(self.avrdude_path_edit)
        avrdude_layout.addWidget(self.avrdude_browse_button)

        hex_layout = QHBoxLayout()
        self.hex_label = QLabel(self.tr("Файл прошивки (.hex):"))
        default_hex_path = default_settings["hex_file_path"]
        self.hex_path_edit = QLineEdit(default_hex_path)
        self.hex_browse_button = QPushButton(self.tr("Обзор..."))
        hex_layout.addWidget(self.hex_label)
        hex_layout.addWidget(self.hex_path_edit)
        hex_layout.addWidget(self.hex_browse_button)

        button_layout = QHBoxLayout()
        self.help_button = QPushButton(self.tr("Ошибки прошивки…"))
        self.flash_button = QPushButton(self.tr("Прошить Arduino"))
        button_layout.addWidget(self.help_button)
        button_layout.addWidget(self.flash_button)
        button_layout.addStretch()

        self.flash_log = QPlainTextEdit()
        self.flash_log.setReadOnly(True)

        flash_layout.addLayout(avrdude_layout)
        flash_layout.addLayout(hex_layout)
        flash_layout.addLayout(button_layout)
        flash_layout.addWidget(self.flash_log)
        self.flash_group.setLayout(flash_layout)

        self.flash_group.setLayout(flash_layout)

        # Scroll area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)
        content_layout.setContentsMargins(12, 12, 12, 12)

        content_layout.addWidget(self.input_group)
        content_layout.addWidget(self.port_group)
        content_layout.addWidget(self.flash_group)
        content_layout.addStretch(1)

        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)

        # Use self.layout from BaseTab
        if hasattr(self, "layout") and self.layout is not None:
            if isinstance(self.layout, QVBoxLayout) or isinstance(
                self.layout, QHBoxLayout
            ):  # if it is a layout object
                self.layout.setContentsMargins(0, 0, 0, 0)
                self.layout.addWidget(scroll)
            elif callable(self.layout):  # if it is a method
                l = self.layout()
                if l:
                    l.setContentsMargins(0, 0, 0, 0)
                    l.addWidget(scroll)
        else:  # Fallback if self.layout is not set as expected
            l = QVBoxLayout(self)
            l.setContentsMargins(0, 0, 0, 0)
            l.addWidget(scroll)
        self._populate_ports(trigger="init")
        self._populate_monitors()
        self._update_connection_mode_ui()

    def _connect_signals(self):
        self.avrdude_browse_button.clicked.connect(self._on_browse_avrdude)
        self.hex_browse_button.clicked.connect(self._on_browse_hex)
        self.flash_button.clicked.connect(self._on_flash_clicked)
        self.help_button.clicked.connect(self._on_help_clicked)
        self.refresh_ports_button.clicked.connect(
            lambda: self._on_refresh_ports("button")
        )
        self.refresh_monitors_button.clicked.connect(self._populate_monitors)
        self.monitor_combo.currentIndexChanged.connect(self._on_monitor_changed)
        self.connection_mode_combo.currentIndexChanged.connect(
            self._on_connection_mode_changed
        )
        self.usb_profile_combo.currentIndexChanged.connect(
            self._on_usb_profile_changed
        )
        self.typing_slider.valueChanged.connect(self._on_typing_speed_changed)

    def _browse_mouse_tracks(self):
        selected, _ = QFileDialog.getOpenFileName(
            self, self.tr("Выбрать набор треков"),
            self.tracks_path.text() or str(user_tracks_directory()),
            self.tr("Треки мыши (*.xml)"),
        )
        if selected:
            self._select_mouse_tracks(selected)

    def _select_mouse_tracks(self, selected: str):
        try:
            load_mouse_tracks(Path(selected))
        except MouseTrackError as exc:
            notifications.warning(self, self.tr("Ошибка набора треков"), str(exc))
            return
        path = Path(selected).resolve()
        self.tracks_path.setText("" if path == bundled_tracks_path().resolve() else str(path))

    def _open_track_collector(self):
        from mouse_track_collector.gui import MouseTrackCollectorDialog

        dialog = MouseTrackCollectorDialog(
            self, initial_directory=user_tracks_directory(),
            read_only_paths=(bundled_tracks_path(),),
        )
        dialog.set_selected.connect(self._select_mouse_tracks)
        show_non_blocking_dialog(dialog, owner=self)

    def _populate_monitors(self):
        self.monitor_combo.blockSignals(True)
        selected_monitor_id = (
            self.monitor_combo.currentData()
            or self._last_valid_monitor_id
            or ALL_MONITORS_ID
        )
        self.monitor_combo.clear()
        self.monitor_combo.addItem(
            self.tr("Весь виртуальный рабочий стол"),
            ALL_MONITORS_ID,
        )

        try:
            monitors = input_emulator.list_monitors()
            for i, mon in enumerate(monitors):
                rect = mon["rect"]
                width = mon["width"]
                height = mon["height"]
                is_primary = mon["is_primary"]

                label = QCoreApplication.translate(
                    "AutomationMessages",
                    "Монитор {value} ({width}x{height} @ {value2},{value3})",
                ).format(value=i+1, width=width, height=height, value2=rect[0], value3=rect[1])
                if is_primary:
                    label += QCoreApplication.translate("AutomationMessages", " [Основной]")

                self.monitor_combo.addItem(label, mon["id"])
        except Exception as e:
            logger.exception("Failed to get input emulation monitor list")
            notifications.critical(
                self,
                self.tr("Ошибка мониторов"),
                self.tr(
                    "Не удалось получить стабильные идентификаторы мониторов:\n"
                    "{error}"
                ).format(error=e),
            )

        selected_index = self.monitor_combo.findData(selected_monitor_id)
        if selected_index >= 0:
            self.monitor_combo.setCurrentIndex(selected_index)
        else:
            self.monitor_combo.setCurrentIndex(-1)
            logger.error(
                "Previously selected Arduino monitor is unavailable: %r",
                selected_monitor_id,
            )

        self.monitor_combo.blockSignals(False)

    def _on_monitor_changed(self, index):
        monitor_idx = self.monitor_combo.currentData()
        if monitor_idx is not None:
            try:
                input_emulator.set_active_monitor(str(monitor_idx))
                self._last_valid_monitor_id = str(monitor_idx)
            except Exception as e:
                logger.exception("Failed to apply input emulation monitor")
                notifications.critical(
                    self,
                    self.tr("Ошибка монитора ввода"),
                    self.tr(
                        "Монитор не может быть выбран для аппаратного ввода:\n"
                        "{error}"
                    ).format(error=e),
                )
                restore_index = self.monitor_combo.findData(self._last_valid_monitor_id)
                self.monitor_combo.blockSignals(True)
                self.monitor_combo.setCurrentIndex(restore_index)
                self.monitor_combo.blockSignals(False)

    def _on_typing_speed_changed(self, value: int):
        factor = max(0.5, min(value / 10.0, 2.0))
        if hasattr(self, "typing_value_label"):
            self.typing_value_label.setText(f"{factor:.1f}")

    def _get_connection_mode(self) -> str:
        if hasattr(self, "connection_mode_combo"):
            mode = self.connection_mode_combo.currentData()
            if mode in INPUT_CONNECTION_MODES:
                return str(mode)
        return ""

    def _on_connection_mode_changed(self, _index: int) -> None:
        mode = self._get_connection_mode()
        if mode not in INPUT_CONNECTION_MODES:
            return
        previous_mode = getattr(
            self, "_last_connection_mode", ARDUINO_CONNECTION_MODE_HID
        )
        try:
            input_emulator.set_connection_mode(mode)
            if mode == INPUT_CONNECTION_MODE_FAKER_INPUT:
                input_emulator.prepare_connection_mode(mode)
        except Exception as exc:
            logger.exception("Failed to switch input emulation connection mode")
            restore_index = self.connection_mode_combo.findData(previous_mode)
            self.connection_mode_combo.blockSignals(True)
            self.connection_mode_combo.setCurrentIndex(restore_index)
            self.connection_mode_combo.blockSignals(False)
            if previous_mode in INPUT_CONNECTION_MODES:
                input_emulator.set_connection_mode(previous_mode)
            else:
                input_emulator.clear_connection_mode_override()
            self._update_connection_mode_ui()
            notifications.critical(
                self,
                self.tr("Ошибка режима ввода"),
                self.tr(
                    "Не удалось подготовить выбранный режим ввода:\n{error}"
                ).format(error=exc),
            )
            return
        self._last_connection_mode = mode
        if hasattr(self, "hex_path_edit"):
            defaults = default_input_emulation_settings()
            if mode == ARDUINO_CONNECTION_MODE_SERIAL:
                self.hex_path_edit.setText(str(defaults["serial_hex_file_path"]))
            elif mode == ARDUINO_CONNECTION_MODE_HID and self._get_usb_profile():
                profile = arduino_usb_profile_settings(self._get_usb_profile())
                self.hex_path_edit.setText(str(profile["hex_file_path"]))
        self._update_connection_mode_ui()

    def _get_usb_profile(self) -> str:
        if hasattr(self, "usb_profile_combo"):
            profile = self.usb_profile_combo.currentData()
            if profile in (
                ARDUINO_USB_PROFILE_COMPATIBLE,
                ARDUINO_USB_PROFILE_HID_ONLY,
                ARDUINO_USB_PROFILE_INPUT_ONLY,
            ):
                return str(profile)
        return ""

    def _apply_platform_backend_choices(self) -> None:
        for profile in GUI_INPUT_BACKEND_PROFILES:
            index = self.connection_mode_combo.findData(profile.backend_id)
            if index >= 0:
                set_combo_item_enabled(self.connection_mode_combo, index,
                    gui_input_backend_supported(profile.backend_id, platform_name=sys.platform)
                )

    def _on_usb_profile_changed(self, _index: int) -> None:
        try:
            profile_settings = arduino_usb_profile_settings(self._get_usb_profile())
        except InputEmulationSettingsError as exc:
            logger.error("Cannot apply Arduino USB profile: %s", exc)
            return
        if (
            hasattr(self, "hex_path_edit")
            and self._get_connection_mode() == ARDUINO_CONNECTION_MODE_HID
        ):
            self.hex_path_edit.setText(str(profile_settings["hex_file_path"]))
        self._update_connection_mode_ui()

    def _update_connection_mode_ui(self) -> None:
        mode = self._get_connection_mode()
        serial_mode = mode == ARDUINO_CONNECTION_MODE_SERIAL
        arduino_hid_mode = mode == ARDUINO_CONNECTION_MODE_HID
        faker_input_mode = mode == INPUT_CONNECTION_MODE_FAKER_INPUT
        uinput_mode = mode == INPUT_CONNECTION_MODE_UINPUT
        arduino_mode = serial_mode or arduino_hid_mode
        if hasattr(self, "usb_profile_combo"):
            self.usb_profile_combo.setEnabled(arduino_hid_mode)
        if hasattr(self, "usb_profile_label"):
            self.usb_profile_label.setEnabled(arduino_hid_mode)
        if hasattr(self, "baud_edit"):
            self.baud_edit.setEnabled(serial_mode)
        if hasattr(self, "baud_label"):
            self.baud_label.setEnabled(serial_mode)
        if hasattr(self, "port_label"):
            self.port_label.setText(
                self.tr("Не используется (uinput)")
                if uinput_mode else self.tr("Не используется (Virtual HID)")
                if faker_input_mode
                else (
                    self.tr("Serial-порт Arduino:")
                    if serial_mode
                    else self.tr("Serial-порт загрузчика:")
                )
            )
        if hasattr(self, "port_combo"):
            self.port_combo.setEnabled(arduino_mode and (serial_mode or sys.platform == "win32"))
        if hasattr(self, "refresh_ports_button"):
            self.refresh_ports_button.setEnabled(arduino_mode and (serial_mode or sys.platform == "win32"))
        if hasattr(self, "flash_group"):
            self.flash_group.setEnabled(arduino_mode and sys.platform == "win32")
            self.flash_group.setToolTip(
                self.tr("Комплектный avrdude.exe предназначен для Windows. На Linux подготовьте прошивку Arduino отдельно.")
                if sys.platform.startswith("linux") else ""
            )

    @staticmethod
    def _port_device_name(port_info) -> str:
        return port_info.systemLocation() if sys.platform.startswith("linux") else port_info.portName()

    @staticmethod
    def _port_key(port: str) -> str:
        return serial_port_identity(port, platform_name=sys.platform)

    def _populate_ports(self, selected: str = "", trigger: str = ""):
        logger.info("Refreshing ports (trigger=%s)", trigger or "unknown")
        if not hasattr(self, "port_combo"):
            return
        if QSerialPortInfo is None:
            self.port_combo.clear()
            if selected:
                self.port_combo.addItem(selected, selected)
                self.port_combo.setCurrentIndex(0)
            return
        try:
            self.port_combo.blockSignals(True)
            self.port_combo.clear()
            ports = QSerialPortInfo.availablePorts()
            for port in ports:
                name = self._port_device_name(port)
                description = port.description()
                text = f"{name} — {description}" if description else name
                self.port_combo.addItem(text, name)
            if selected:
                idx = next((index for index in range(self.port_combo.count())
                            if self._port_key(str(self.port_combo.itemData(index))) == self._port_key(selected)), -1)
                if idx < 0:
                    self.port_combo.addItem(self.tr("{port} — недоступен").format(port=selected), selected)
                    idx = self.port_combo.count() - 1
                if idx >= 0:
                    self.port_combo.setCurrentIndex(idx)
            elif self.port_combo.count() > 0:
                self.port_combo.setCurrentIndex(0)
        finally:
            try:
                self.port_combo.blockSignals(False)
            except Exception:
                pass

    def _on_ports_popup_shown(self):
        self._on_refresh_ports("popup_open")
        self._ports_refresh_timer.start()

    def _on_ports_popup_hidden(self):
        self._ports_refresh_timer.stop()

    def _on_ports_refresh_timer_timeout(self):
        self._on_refresh_ports("timer")

    def _on_refresh_ports(self, trigger: str = "popup"):
        current = self._get_current_port() if hasattr(self, "port_combo") else ""
        self._populate_ports(current, trigger=trigger)

    def _on_browse_avrdude(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите avrdude.exe"),
            "",
            self.tr("Исполняемые файлы (*.exe);;Все файлы (*.*)"),
        )
        if path:
            self.avrdude_path_edit.setText(path)

    def _on_browse_hex(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Выберите файл прошивки (.hex)"),
            "",
            self.tr("HEX файлы (*.hex);;Все файлы (*.*)"),
        )
        if path:
            self.hex_path_edit.setText(path)

    def _on_help_clicked(self):
        text = self.tr(
            "Если в логе avrdude появляются ошибки вида:\n"
            "\n"
            "  Error: butterfly_recv(pgm, &c, 1) failed\n"
            "  Error: initialization failed (rc = -1)\n"
            "\n"
            "это означает, что avrdude смог открыть выбранный COM‑порт, но не получил ответа\n"
            "от загрузчика (bootloader) ATmega32U4.\n"
            "\n"
            "Основные возможные причины:\n"
            "• Выбран не тот COM‑порт (не загрузочный порт Arduino Leonardo).\n"
            "• Плата не находится в режиме загрузчика (bootloader активен только несколько секунд\n"
            "  после сброса платы).\n"
            "• COM‑порт занят другой программой (Serial Monitor в Arduino IDE, терминал и т.п.).\n"
            "• Аппаратные проблемы с кабелем, USB‑портом или самой платой.\n"
            "\n"
            "Рекомендации по исправлению:\n"
            "1. Закройте все программы, которые могут использовать этот COM‑порт\n"
            "   (Arduino IDE, Serial Monitor, терминалы и др.).\n"
            "\n"
            "2. Убедитесь, что порт действительно относится к Arduino Leonardo:\n"
            "   проверьте название устройства в Диспетчере устройств Windows и сравните\n"
            "   его с выбранным портом прошивки.\n"
            "\n"
            "3. Поймайте загрузочный порт:\n"
            "   • Откройте выпадающий список «Порт прошивки» в этом окне и оставьте его раскрытым.\n"
            "   • Быстро дважды нажмите кнопку Reset на плате Arduino Leonardo.\n"
            "   • В списке на несколько секунд появится новый COM‑порт (bootloader).\n"
            "   • Выберите этот порт и сразу нажмите «Прошить Arduino».\n"
            "\n"
            "4. Для проверки можете прошить тот же .hex‑файл через Arduino IDE:\n"
            "   если там прошивка тоже не идёт, проблема, скорее всего, в плате или подключении,\n"
            "   а не в настройках Screph.\n"
            "\n"
            "Опции -B и -F, которые упоминаются в сообщении avrdude, обычно не нужны\n"
            "для стандартной прошивки Arduino Leonardo через загрузчик по UART.\n"
            "\n"
            "Screph автоматически делает 1200 baud reset выбранного sketch-порта,\n"
            "ждёт появления загрузочного COM-порта и запускает avrdude уже на нём.\n"
            "Если загрузочный порт не найден, прошивка останавливается с явной ошибкой.\n"
        )
        notifications.information(self, self.tr("Справка по прошивке Arduino"), text)

    def _append_log(self, text: str):
        self.flash_log.appendPlainText(text.rstrip())

    def _on_flash_clicked(self):
        if sys.platform != "win32":
            notifications.warning(
                self, self.tr("Прошивка Arduino"),
                self.tr("Комплектный avrdude.exe предназначен для Windows. На Linux подготовьте прошивку Arduino отдельно."),
            )
            return
        avrdude_path = self.avrdude_path_edit.text().strip()
        hex_path = self.hex_path_edit.text().strip()
        flash_port = self._get_current_port()

        if not avrdude_path:
            notifications.warning(
                self, self.tr("Ошибка"), self.tr("Укажите путь к avrdude.exe")
            )
            return
        if (
            os.path.isabs(avrdude_path)
            or os.path.sep in avrdude_path
            or (os.path.altsep and os.path.altsep in avrdude_path)
        ):
            if not os.path.isfile(avrdude_path):
                notifications.warning(
                    self,
                    self.tr("Ошибка"),
                    self.tr("Файл avrdude.exe не найден по указанному пути"),
                )
                return
        if not hex_path or not os.path.isfile(hex_path):
            notifications.warning(
                self,
                self.tr("Ошибка"),
                self.tr("Файл прошивки (.hex) не найден по указанному пути"),
            )
            return
        if (
            not flash_port
            and self._get_connection_mode() == ARDUINO_CONNECTION_MODE_SERIAL
        ):
            notifications.warning(
                self,
                self.tr("Ошибка"),
                self.tr("Укажите последовательный порт Arduino"),
            )
            return

        if self.flash_process and self.flash_process.poll() is None:
            notifications.information(
                self,
                self.tr("Прошивка уже выполняется"),
                self.tr("Дождитесь завершения текущего процесса прошивки."),
            )
            return
        if self._bootloader_wait_timer.isActive():
            notifications.information(
                self,
                self.tr("Прошивка уже выполняется"),
                self.tr("Screph уже ждёт появления bootloader-порта Arduino."),
            )
            return

        self.flash_log.clear()
        self.flash_button.setEnabled(False)
        self._begin_bootloader_flash(avrdude_path, hex_path, flash_port)

    def _available_port_infos(self):
        if QSerialPortInfo is None:
            return []
        return QSerialPortInfo.availablePorts()

    def _port_signature(self, port_info) -> tuple[str, str, str]:
        return (
            port_info.description() or "",
            port_info.manufacturer() or "",
            port_info.serialNumber() or "",
        )

    def _port_snapshot(self) -> dict[str, tuple[str, str, str]]:
        return {
            self._port_key(self._port_device_name(port)): self._port_signature(port)
            for port in self._available_port_infos()
            if self._port_device_name(port)
        }

    def _available_port_names(self) -> list[str]:
        return sorted(
            self._port_device_name(port) for port in self._available_port_infos() if self._port_device_name(port)
        )

    def _port_info_looks_like_leonardo_bootloader(self, port_info) -> bool:
        haystack = " ".join(
            value
            for value in (
                port_info.portName(),
                port_info.description(),
                port_info.manufacturer(),
                port_info.serialNumber(),
            )
            if value
        ).lower()
        return any(
            token in haystack
            for token in (
                "arduino",
                "leonardo",
                "caterina",
                "bootloader",
                "atmega32u4",
                "32u4",
            )
        )

    def _begin_bootloader_flash(
        self, avrdude_path: str, hex_path: str, sketch_port: str
    ) -> None:
        if QSerialPortInfo is None or (
            self._get_connection_mode() == ARDUINO_CONNECTION_MODE_SERIAL
            and QSerialPort is None
        ):
            self._abort_flash_preflight(
                "PySide6.QtSerialPort is unavailable. Cannot reset the Arduino Leonardo at 1200 baud.",
                self.tr(
                    "Модуль PySide6.QtSerialPort недоступен. "
                    "Автоматический 1200 baud reset Arduino Leonardo невозможен."
                )
            )
            return

        if self._get_connection_mode() == ARDUINO_CONNECTION_MODE_HID:
            self._begin_hid_bootloader_flash(avrdude_path, hex_path)
            return

        self._append_log("Preparing to flash the Arduino Leonardo via the bootloader...")
        self._append_log(f"Original sketch port: {sketch_port}")

        try:
            input_emulator.cleanup()
            self._append_log("Closed the emulator serial session.")
        except Exception as exc:
            self._abort_flash_preflight(
                f"Could not release the Arduino serial port: {exc}",
                self.tr("Не удалось освободить serial-порт Arduino: {error}").format(
                    error=exc
                )
            )
            return

        before_snapshot = self._port_snapshot()
        if self._port_key(sketch_port) not in before_snapshot:
            self._abort_flash_preflight(
                f"Selected COM port {sketch_port} not found before resetting the Arduino.",
                self.tr(
                    "Выбранный COM-порт {port} не найден перед сбросом Arduino. "
                    "Обновите список портов и выберите порт заново."
                ).format(port=sketch_port)
            )
            return

        self._flash_request = {
            "avrdude_path": avrdude_path,
            "hex_path": hex_path,
            "sketch_port": sketch_port,
            "before_snapshot": before_snapshot,
            "started_at": time.monotonic(),
            "timeout_s": 10.0,
        }

        failure = self._touch_leonardo_bootloader(sketch_port)
        if failure is not None:
            self._abort_flash_preflight(*failure)
            return

        self._append_log("Sent the 1200 baud reset. Waiting for the bootloader COM port...")
        self._bootloader_wait_timer.start()
        self._on_bootloader_wait_timeout()

    def _begin_hid_bootloader_flash(self, avrdude_path: str, hex_path: str) -> None:
        if self._hid_bootloader_thread is not None and self._hid_bootloader_thread.is_alive():
            self._append_log("The previous HID command is still running. Cannot resend it.")
            return
        safety = input_safety_coordinator()
        try:
            ticket = safety.reserve_ticket(receiver=input_emulator)
            expected_settings = dict(load_input_emulation_settings(allow_missing=False))
            expected_settings["connection_mode"] = input_emulator.current_connection_mode()
        except Exception as exc:
            self._abort_flash_preflight(str(exc))
            return
        # The wrapper retains the already-open backend if native I/O/release
        # becomes uncertain. This maintenance owner never changes backend.
        safety.register(input_emulator)
        result_queue = queue.Queue(maxsize=1)
        wrapper = input_emulator
        settings_changed = RuntimeError("Input settings changed after the HID command was queued.")
        settings_changed_text = self.tr("Настройки ввода изменились после постановки HID-команды в очередь.")
        self._append_log("Switching the Arduino Leonardo from HID mode to the bootloader...")
        before_snapshot = self._port_snapshot()
        self._flash_request = {
            "avrdude_path": avrdude_path,
            "hex_path": hex_path,
            "sketch_port": "",
            "before_snapshot": before_snapshot,
            "started_at": time.monotonic(),
            "timeout_s": 10.0,
            "hid_result": result_queue,
            "safety_owner": safety,
            "safety_ticket": ticket,
            "safety_receiver": wrapper,
        }
        def maintenance():
            try:
                safety.ensure_ready()
                safety.wait_until_armed(ticket)
                with safety.command_scope(ticket):
                    with wrapper.action(threading.Event()) as (_backend, settings):
                        if settings != expected_settings:
                            raise settings_changed
                        wrapper.enter_bootloader()
                    safety.check(ticket)
            except Exception as exc:
                result_queue.put((str(exc), settings_changed_text if exc is settings_changed else str(exc)))
            else:
                result_queue.put(None)
        self._hid_bootloader_thread = threading.Thread(target=maintenance,
            name="input-hid-bootloader-maintenance", daemon=True)
        self._hid_bootloader_thread.start()
        self._bootloader_wait_timer.start()

    def _touch_leonardo_bootloader(self, sketch_port: str) -> tuple[str, str] | None:
        """Return the diagnostic and the dialog text together on failure."""
        if QSerialPort is None:
            return "PySide6.QtSerialPort.QSerialPort is unavailable.", self.tr("PySide6.QtSerialPort.QSerialPort недоступен.")

        self._append_log(f"Opening {sketch_port} at 1200 baud and closing it.")
        serial = QSerialPort(self)
        try:
            serial.setPortName(sketch_port)
            if not serial.open(QIODevice.OpenModeFlag.ReadWrite):
                return (
                    f"Could not open {sketch_port} at 1200 baud: {serial.errorString()}",
                    self.tr("Не удалось открыть {port} на 1200 baud: {error}").format(
                        port=sketch_port,
                        error=serial.errorString(),
                    ),
                )
            if not serial.setBaudRate(1200):
                return (
                    f"Could not set {sketch_port} to 1200 baud: {serial.errorString()}",
                    self.tr(
                        "Не удалось выставить 1200 baud для {port}: {error}"
                    ).format(
                        port=sketch_port,
                        error=serial.errorString(),
                    ),
                )
            serial.setDataTerminalReady(False)
            serial.setRequestToSend(False)
            serial.flush()
            time.sleep(0.35)
            serial.close()
            return None
        finally:
            if serial.isOpen():
                serial.close()
            serial.deleteLater()

    def _find_bootloader_port(self) -> str:
        request = self._flash_request
        if not request:
            return ""
        before_snapshot = request["before_snapshot"]
        before_names = set(before_snapshot)
        current_infos = self._available_port_infos()
        new_infos = [
            port
            for port in current_infos
            if self._port_device_name(port) and self._port_key(self._port_device_name(port)) not in before_names
        ]
        matching_new_infos = [
            port
            for port in new_infos
            if self._port_info_looks_like_leonardo_bootloader(port)
        ]

        if len(matching_new_infos) == 1:
            return self._port_device_name(matching_new_infos[0])
        if len(new_infos) == 1:
            return self._port_device_name(new_infos[0])

        sketch_port = str(request["sketch_port"])
        sketch_port_key = self._port_key(sketch_port)
        before_signature = before_snapshot.get(sketch_port_key)
        if before_signature is not None:
            for port in current_infos:
                if self._port_key(self._port_device_name(port)) != sketch_port_key:
                    continue
                if self._port_signature(
                    port
                ) != before_signature and self._port_info_looks_like_leonardo_bootloader(
                    port
                ):
                    return self._port_device_name(port)

        return ""

    def _on_bootloader_wait_timeout(self) -> None:
        request = self._flash_request
        if not request:
            self._bootloader_wait_timer.stop()
            return

        if "hid_result" in request:
            try:
                failure = request["hid_result"].get_nowait()
            except queue.Empty:
                if (not request.get("pending_reported") and
                        time.monotonic() - request["started_at"] >= request["timeout_s"]):
                    request["pending_reported"] = True
                    self._append_log("The HID command is still pending. Its outcome is unknown. Cannot resend it.")
                return
            if failure is not None:
                diagnostic, error = failure
                self._abort_flash_preflight(
                    f"Could not send the HID bootloader command: {diagnostic}",
                    self.tr("Не удалось отправить HID-команду перехода в загрузчик: {error}").format(error=error),
                )
                return
            del request["hid_result"]
            request["started_at"] = time.monotonic()
            self._append_log("HID command accepted. Waiting for the bootloader COM port...")
        if "safety_ticket" in request:
            try:
                request["safety_owner"].check(request["safety_ticket"])
            except Exception as exc:
                self._abort_flash_preflight(str(exc))
                return

        bootloader_port = self._find_bootloader_port()
        if bootloader_port:
            if "safety_ticket" in request:
                try:
                    request["safety_owner"].check(request["safety_ticket"])
                except Exception as exc:
                    self._abort_flash_preflight(str(exc))
                    return
            self._bootloader_wait_timer.stop()
            self._append_log(f"Found bootloader port: {bootloader_port}")
            self._populate_ports(bootloader_port, trigger="bootloader_detected")
            self._start_avrdude(
                str(request["avrdude_path"]),
                str(request["hex_path"]),
                bootloader_port,
            )
            return

        elapsed = time.monotonic() - float(request["started_at"])
        if elapsed < float(request["timeout_s"]):
            return

        sketch_port = str(request["sketch_port"])
        current_ports = ", ".join(self._available_port_names())
        self._abort_flash_preflight(
            f"Bootloader COM port not found after reset. Original: {sketch_port}. Current: {current_ports or 'none'}",
            self.tr(
                "Не найден bootloader COM-порт после 1200 baud reset.\n"
                "Исходный порт: {port}\n"
                "Текущие порты: {ports}\n\n"
                "Проверьте, что это Arduino Leonardo/ATmega32U4, кабель передаёт данные, "
                "а порт не занят Arduino IDE или терминалом. Можно также нажать Reset "
                "на плате дважды и повторить прошивку."
            ).format(port=sketch_port, ports=current_ports or self.tr("нет"))
        )

    def _abort_flash_preflight(self, diagnostic: str, message: str | None = None) -> None:
        self._bootloader_wait_timer.stop()
        if self._flash_request and "safety_receiver" in self._flash_request:
            self._flash_request["safety_owner"].stop_receiving(self._flash_request["safety_receiver"])
        self._flash_request = None
        self.flash_button.setEnabled(True)
        self._append_log(diagnostic)
        notifications.critical(self, self.tr("Ошибка"), message if message is not None else diagnostic)

    def _start_avrdude(self, avrdude_path: str, hex_path: str, flash_port: str) -> None:
        if self._flash_request and "safety_receiver" in self._flash_request:
            self._flash_request["safety_owner"].stop_receiving(self._flash_request["safety_receiver"])
        self._flash_request = None
        self._append_log(f"Starting avrdude on bootloader port {flash_port}...")
        args = [
            avrdude_path,
            "-v",
            "-p",
            "atmega32u4",
            "-c",
            "avr109",
            "-P",
            flash_port,
            "-b",
            "57600",
            "-U",
            f"flash:w:{hex_path}:i",
        ]
        creationflags = 0
        if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            creationflags = subprocess.CREATE_NO_WINDOW
        try:
            self.flash_process = subprocess.Popen(
                args,
                cwd=os.path.dirname(os.path.abspath(avrdude_path)) or None,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="ignore",
                creationflags=creationflags,
            )
        except OSError as exc:
            self.flash_process = None
            message = self.tr("Ошибка запуска avrdude: {error}").format(error=exc)
            self._append_log(f"Could not start avrdude: {exc}")
            self.flash_button.setEnabled(True)
            notifications.critical(self, self.tr("Ошибка"), message)
            return

        self._flash_reader_thread = threading.Thread(
            target=self._read_flash_process_output,
            args=(self.flash_process,),
            name="arduino-avrdude-output-reader",
            daemon=True,
        )
        self._flash_reader_thread.start()
        self._flash_output_timer.start()

    def _read_flash_process_output(self, process) -> None:
        try:
            if process.stdout is None:
                return
            for line in process.stdout:
                self._flash_output_queue.put(line)
        except Exception as exc:
            self._flash_output_queue.put(
                self.tr("Ошибка чтения вывода avrdude: {error}\n").format(error=exc)
            )

    def _drain_flash_output_queue(self) -> None:
        while True:
            try:
                text = self._flash_output_queue.get_nowait()
            except queue.Empty:
                return
            if text:
                self._append_log(str(text))

    def _poll_flash_process(self) -> None:
        self._drain_flash_output_queue()
        if self.flash_process is None:
            self._flash_output_timer.stop()
            return
        exit_code = self.flash_process.poll()
        if exit_code is None:
            return
        self._flash_output_timer.stop()
        self._drain_flash_output_queue()
        self._on_flash_finished(int(exit_code))

    def _on_flash_finished(self, exit_code: int):
        self.flash_button.setEnabled(True)
        self._flash_request = None
        QTimer.singleShot(1000, lambda: self._populate_ports(trigger="flash_finished"))
        if exit_code == 0:
            self._append_log("Firmware flashed successfully.")
            notifications.information(
                self,
                self.tr("Готово"),
                self.tr("Прошивка Arduino успешно завершена."),
            )
        else:
            self._append_log(f"Firmware flashing failed (exit code {exit_code}).")
            notifications.critical(
                self,
                self.tr("Ошибка"),
                self.tr("Прошивка завершилась с ошибкой. Проверьте лог."),
            )

    def _get_current_port(self) -> str:
        if hasattr(self, "port_combo"):
            data = self.port_combo.currentData()
            text = self.port_combo.currentText()
            if (isinstance(data, str) and data
                    and text == self.port_combo.itemText(self.port_combo.currentIndex())):
                return data
            if isinstance(text, str):
                return text.strip()
        return ""

    def _load_local_settings(self) -> dict:
        try:
            return load_input_emulation_settings(allow_missing=True)
        except InputEmulationSettingsError as exc:
            logger.exception("Input settings are invalid; keeping the original file")
            notifications.critical(
                self,
                self.tr("Ошибка настроек эмуляции ввода"),
                self.tr("Не удалось прочитать настройки ввода:\n{error}\n\nФайл оставлен без изменений. Выберите устройство и монитор, затем сохраните настройки.").format(error=exc),
            )
            draft = default_input_emulation_settings()
            draft["connection_mode"] = ""
            draft["active_monitor"] = ""
            return draft

    def _save_local_settings(self, input_settings: dict) -> dict:
        try:
            if input_settings["mouse_move_duration"] is None:
                raise InputEmulationSettingsError(self.tr("Укажите положительный коэффициент скорости движения мыши."))
            baseline = getattr(self, "_loaded_input_settings", default_input_emulation_settings())
            displayed = deepcopy(baseline)
            displayed["typing_speed"] = round(max(0.5, min(float(baseline["typing_speed"]), 2.0)) * 10) / 10
            from settings_modules.change_history import user_settings_change
            with user_settings_change("Input settings"):
                return save_input_emulation_draft(input_settings, baseline, displayed_baseline=displayed)
        except InputEmulationSettingsError as exc:
            logger.exception("Input emulation settings save failed")
            error = (self.tr("Настройки ввода изменились после открытия страницы. Обновите страницу и повторите изменения.")
                     if str(exc) == "input.settings.draft_conflict" else exc)
            notifications.critical(
                self,
                self.tr("Ошибка настроек эмуляции ввода"),
                self.tr("Не удалось сохранить настройки Arduino:\n{error}").format(
                    error=error
                ),
            )
            raise

    def load_config(self, config_data):
        merged = {}
        local_settings = self._load_local_settings()
        if isinstance(local_settings, dict):
            merged.update(local_settings)
        external = config_data.get("INPUT_EMULATION", {})
        if isinstance(external, dict):
            merged.update(external)
            if "usb_profile" in external and "hex_file_path" not in external:
                try:
                    profile_settings = arduino_usb_profile_settings(
                        str(external["usb_profile"])
                    )
                except InputEmulationSettingsError as exc:
                    logger.warning("Invalid Arduino USB profile in config: %s", exc)
                else:
                    merged["hex_file_path"] = profile_settings["hex_file_path"]
            if "connection_mode" not in external:
                defaults = default_input_emulation_settings()
                external_hex = str(external.get("hex_file_path", "")).strip()
                if external_hex and os.path.basename(external_hex) == os.path.basename(
                    str(defaults["serial_hex_file_path"])
                ):
                    merged["hex_file_path"] = defaults["hid_hex_file_path"]
        self._loaded_input_settings = dict(merged)
        if hasattr(self, "tracks_path"):
            self.tracks_path.setText(merged["mouse_tracks_file"])

        if hasattr(self, "connection_mode_combo"):
            connection_mode = (
                str(merged.get("connection_mode", ARDUINO_CONNECTION_MODE_HID))
                .strip()
                .lower()
            )
            mode_index = self.connection_mode_combo.findData(connection_mode)
            self.connection_mode_combo.blockSignals(True)
            self.connection_mode_combo.setCurrentIndex(mode_index)
            self.connection_mode_combo.blockSignals(False)
            if self._get_connection_mode() in INPUT_CONNECTION_MODES:
                input_emulator.set_connection_mode(self._get_connection_mode())
            self._last_connection_mode = self._get_connection_mode()
            self._update_connection_mode_ui()

        if hasattr(self, "usb_profile_combo"):
            usb_profile = (
                str(
                    merged.get(
                        "usb_profile", ARDUINO_USB_PROFILE_COMPATIBLE
                    )
                )
                .strip()
                .lower()
            )
            profile_index = self.usb_profile_combo.findData(usb_profile)
            self.usb_profile_combo.blockSignals(True)
            self.usb_profile_combo.setCurrentIndex(profile_index)
            self.usb_profile_combo.blockSignals(False)
            self._update_connection_mode_ui()

        if "active_monitor" in merged:
            try:
                monitor_id = _normalize_config_monitor_id(merged["active_monitor"])
                idx = self.monitor_combo.findData(monitor_id)
                if idx < 0:
                    raise InputEmulationSettingsError(
                        f"Configured monitor is unavailable: {monitor_id!r}"
                    )
                self.monitor_combo.setCurrentIndex(idx)
                input_emulator.set_active_monitor(monitor_id)
                self._last_valid_monitor_id = monitor_id
            except Exception as exc:
                self.monitor_combo.setCurrentIndex(-1)
                logger.exception("Failed to apply input emulation monitor")
                notifications.critical(
                    self,
                    self.tr("Ошибка монитора ввода"),
                    self.tr(
                        "Сохранённый монитор аппаратного ввода недоступен:\n"
                        "{error}\n\nВыберите монитор заново."
                    ).format(error=exc),
                )
        if "baud_rate" in merged:
            try:
                self.baud_edit.setValue(int(merged["baud_rate"]))
            except (TypeError, ValueError) as exc:
                logger.warning("Invalid baud_rate in input emulation settings: %s", exc)
        self.typing_preferences.set_values(merged)
        if "typing_speed" in merged:
            try:
                raw = merged["typing_speed"]
                if isinstance(raw, str):
                    raw = float(raw.replace(",", "."))
                raw_val = float(raw)
                factor = max(0.5, min(raw_val, 2.0))
                slider_val = int(round(factor * 10))
                slider_val = max(5, min(slider_val, 20))
                self.typing_slider.setValue(slider_val)
            except (TypeError, ValueError) as exc:
                logger.warning(
                    "Invalid typing_speed in input emulation settings: %s",
                    exc,
                )
        if "mouse_move_duration" in merged:
            self.mouse_speed.set_duration(merged["mouse_move_duration"])
        if "avrdude_path" in merged:
            self.avrdude_path_edit.setText(str(merged["avrdude_path"]))
        if "hex_file_path" in merged:
            self.hex_path_edit.setText(str(merged["hex_file_path"]))

        port_value = ""
        if "port" in merged:
            port_value = str(merged["port"])
        elif "flash_port" in merged:
            port_value = str(merged["flash_port"])
        self._populate_ports(port_value, trigger="config_load")

    def get_config(self):
        typing_factor = max(0.5, min(self.typing_slider.value() / 10.0, 2.0))
        input_settings = {
            "connection_mode": self._get_connection_mode(),
            "usb_profile": self._get_usb_profile(),
            "port": self._get_current_port(),
            "active_monitor": self.monitor_combo.currentData(),
            "baud_rate": self.baud_edit.value(),
            "typing_speed": typing_factor,
            "mouse_move_duration": self.mouse_speed.duration(),
            "mouse_tracks_file": self.tracks_path.text(),
            "avrdude_path": self.avrdude_path_edit.text(),
            "hex_file_path": self.hex_path_edit.text(),
        }
        defaults = default_input_emulation_settings()
        loaded_settings = getattr(self, "_loaded_input_settings", {})
        profile_settings = arduino_usb_profile_settings(
            input_settings["usb_profile"]
        )
        for key in (
            "hid_vendor_id",
            "hid_product_id",
            "hid_usage_page",
            "hid_usage",
            "hid_interface_number",
            "hid_control_report_id",
            "hid_control_method",
        ):
            input_settings[key] = profile_settings[key]
        for key in (
            "hid_serial_number",
            "serial_hex_file_path",
            "hid_hex_file_path",
            "hid_only_hex_file_path",
            "input_only_hex_file_path",
        ):
            input_settings[key] = loaded_settings.get(key, defaults[key])
        input_settings.update(self.typing_preferences.values())
        saved = self._save_local_settings(input_settings)
        self._project_saved_input_settings(saved)
        input_emulator.set_connection_mode(saved["connection_mode"])
        return {"INPUT_EMULATION": saved}

    def _project_saved_input_settings(self, saved):
        """Refresh the saved draft without invoking device-facing signals."""
        widgets = (self.connection_mode_combo, self.usb_profile_combo, self.monitor_combo,
                   self.port_combo, self.baud_edit, self.typing_slider, self.mouse_speed,
                   self.tracks_path, self.avrdude_path_edit, self.hex_path_edit,
                   self.typing_preferences.profile, self.typing_preferences.keyboard_layout,
                   self.typing_preferences.errors, self.typing_preferences.pauses)
        blockers = [QSignalBlocker(widget) for widget in widgets]
        try:
            for key, widget in (("connection_mode", self.connection_mode_combo),
                                ("usb_profile", self.usb_profile_combo), ("active_monitor", self.monitor_combo)):
                widget.setCurrentIndex(widget.findData(saved[key]))
            self.port_combo.setCurrentText(saved["port"])
            self.baud_edit.setValue(saved["baud_rate"])
            self.typing_slider.setValue(round(saved["typing_speed"] * 10))
            self.mouse_speed.set_duration(saved["mouse_move_duration"])
            self.tracks_path.setText(saved["mouse_tracks_file"])
            self.avrdude_path_edit.setText(saved["avrdude_path"])
            self.hex_path_edit.setText(saved["hex_file_path"])
            self.typing_preferences.set_values(saved)
            self._loaded_input_settings = deepcopy(saved)
            self._last_connection_mode = saved["connection_mode"]
            self._update_connection_mode_ui()
        finally:
            del blockers

    def retranslate_ui(self):
        if hasattr(self, "typing_preferences"):
            self.typing_preferences.retranslate_ui()
        if hasattr(self, "tracks_label"):
            self.tracks_label.setText(self.tr("Набор треков мыши:"))
            self.tracks_path.setPlaceholderText(self.tr("Встроенный набор"))
            self.tracks_path.setAccessibleName(self.tr("Файл набора треков мыши"))
            self.tracks_browse_button.setText(self.tr("Выбрать набор…"))
            self.tracks_default_button.setText(self.tr("Встроенный набор"))
            self.tracks_collect_button.setText(self.tr("Собрать треки…"))
            self.tracks_hint.setText(self.tr("Сохраните настройки, чтобы выбранный набор применился со следующего действия ввода. Сбор треков не требует Arduino или драйвера."))
        if hasattr(self, "port_group"):
            self.port_group.setTitle(self.tr("Подключение ввода"))
            self.port_group.setToolTip(
                self.tr("Выберите backend и устройство для следующей операции ввода.")
            )
        if hasattr(self, "connection_mode_label"):
            self.connection_mode_label.setText(self.tr("Режим связи:"))
        if hasattr(self, "connection_mode_combo"):
            hid_index = self.connection_mode_combo.findData(ARDUINO_CONNECTION_MODE_HID)
            serial_index = self.connection_mode_combo.findData(
                ARDUINO_CONNECTION_MODE_SERIAL
            )
            faker_index = self.connection_mode_combo.findData(
                INPUT_CONNECTION_MODE_FAKER_INPUT
            )
            uinput_index = self.connection_mode_combo.findData(INPUT_CONNECTION_MODE_UINPUT)
            if hid_index >= 0:
                self.connection_mode_combo.setItemText(
                    hid_index, self.tr("USB HID (рекомендуется)")
                )
            if serial_index >= 0:
                self.connection_mode_combo.setItemText(
                    serial_index, self.tr("COM / Serial (legacy)")
                )
            if faker_index >= 0:
                self.connection_mode_combo.setItemText(
                    faker_index,
                    self.tr("Стандартные HID-клавиатура и мышь (FakerInput)"),
                )
            if uinput_index >= 0:
                self.connection_mode_combo.setItemText(
                    uinput_index, self.tr("Драйверные клавиатура и мышь Linux (uinput)")
                )
            self.connection_mode_combo.setToolTip(
                self.tr(
                    "Arduino HID и Serial используют подключённое оборудование. "
                    "FakerInput доступен на Windows; uinput — на Linux X11 при настроенных правах /dev/uinput. "
                    "Недоступный backend не заменяется автоматически."
                )
            )
        if hasattr(self, "usb_profile_label"):
            self.usb_profile_label.setText(self.tr("USB-профиль:"))
        if hasattr(self, "usb_profile_combo"):
            labels = {
                ARDUINO_USB_PROFILE_COMPATIBLE: self.tr(
                    "Совместимый: HID + COM"
                ),
                ARDUINO_USB_PROFILE_HID_ONLY: self.tr(
                    "HID-only: видимый control (тест)"
                ),
                ARDUINO_USB_PROFILE_INPUT_ONLY: self.tr(
                    "Input-only: только клавиатура/мышь (тест)"
                ),
            }
            for profile, label in labels.items():
                index = self.usb_profile_combo.findData(profile)
                if index >= 0:
                    self.usb_profile_combo.setItemText(index, label)
            self.usb_profile_combo.setToolTip(
                self.tr(
                    "Совместимый профиль использует штатную идентичность Leonardo. "
                    "Два no-COM профиля используют 1209:0002 только для приватного "
                    "тестирования и не предназначены для распространения или продажи."
                )
            )
        if hasattr(self, "port_label"):
            self.port_label.setText(self.tr("Serial-порт:"))
        if hasattr(self, "port_combo"):
            self.port_combo.setToolTip(
                self.tr("Выберите COM-порт на Windows или точный путь /dev/… на Linux.")
            )
        if hasattr(self, "refresh_ports_button"):
            self.refresh_ports_button.setText(self.tr("Обновить"))
            self.refresh_ports_button.setToolTip(
                self.tr("Обновить список доступных serial-портов.")
            )
        if hasattr(self, "input_group"):
            self.input_group.setTitle(self.tr("Настройки эмуляции ввода"))
        if hasattr(self, "flash_group"):
            self.flash_group.setTitle(self.tr("Прошивка Arduino"))
        if hasattr(self, "monitor_label"):
            self.monitor_label.setText(self.tr("Ограничить ввод монитором:"))
        if hasattr(self, "monitor_combo"):
            self.monitor_combo.setToolTip(
                self.tr(
                    "Координаты всегда глобальные. Выбранный монитор ограничивает "
                    "допустимую область ввода; смещение к координатам не добавляется."
                )
            )
        if hasattr(self, "refresh_monitors_button"):
            self.refresh_monitors_button.setText(self.tr("Обновить"))
            self.refresh_monitors_button.setToolTip(
                self.tr("Обновить список подключённых мониторов.")
            )
        if hasattr(self, "baud_label"):
            self.baud_label.setText(self.tr("Скорость передачи (бод):"))
        if hasattr(self, "typing_label"):
            self.typing_label.setText(self.tr("Коэффициент скорости печати:"))
        if hasattr(self, "mouse_label"):
            self.mouse_label.setText(self.tr("Коэффициент скорости движения мыши:"))
        if hasattr(self, "baud_edit"):
            self.baud_edit.setToolTip(
                self.tr("Скорость передачи данных для avrdude при прошивке Arduino.")
            )
        if hasattr(self, "typing_slider"):
            self.typing_slider.setToolTip(
                self.tr("Коэффициент 0.5–2.0: 1.0 — базовая скорость печати.")
            )
        if hasattr(self, "typing_value_label"):
            self.typing_value_label.setToolTip(
                self.tr("Текущее значение коэффициента скорости печати.")
            )
        if hasattr(self, "mouse_speed"):
            self.mouse_speed.setToolTip(
                self.tr("1 — базовая скорость. При значении 2 заданное время движения сокращается вдвое.")
            )
        if hasattr(self, "avrdude_label"):
            self.avrdude_label.setText(self.tr("Путь к avrdude.exe:"))
        if hasattr(self, "hex_label"):
            self.hex_label.setText(self.tr("Файл прошивки (.hex):"))
        if hasattr(self, "avrdude_path_edit"):
            self.avrdude_path_edit.setToolTip(
                self.tr("Полный путь к исполняемому файлу avrdude.exe.")
            )
        if hasattr(self, "hex_path_edit"):
            self.hex_path_edit.setToolTip(
                self.tr("Путь к .hex-файлу прошивки для Arduino Leonardo.")
            )
        if hasattr(self, "avrdude_browse_button"):
            self.avrdude_browse_button.setText(self.tr("Обзор..."))
            self.avrdude_browse_button.setToolTip(
                self.tr("Выбрать avrdude.exe через диалог выбора файла.")
            )
        if hasattr(self, "hex_browse_button"):
            self.hex_browse_button.setText(self.tr("Обзор..."))
            self.hex_browse_button.setToolTip(
                self.tr("Выбрать .hex-файл прошивки через диалог выбора файла.")
            )
        if hasattr(self, "flash_button"):
            self.flash_button.setText(self.tr("Прошить Arduino"))
            self.flash_button.setToolTip(
                self.tr("Запустить avrdude для прошивки Arduino выбранным .hex-файлом.")
            )
        if hasattr(self, "help_button"):
            self.help_button.setText(self.tr("Ошибки прошивки…"))
            self.help_button.setToolTip(
                self.tr("Открыть подсказки по типичным ошибкам при прошивке Arduino.")
            )
        if hasattr(self, "flash_log"):
            self.flash_log.setPlaceholderText(
                self.tr("Здесь появится вывод avrdude во время прошивки.")
            )
        self._update_connection_mode_ui()
