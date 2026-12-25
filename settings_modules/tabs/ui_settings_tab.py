"""
Module with the user interface settings widget.
"""

from ui_common.compact_icons import set_compact_icon

import logging
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QDoubleSpinBox,
    QLineEdit,
    QGroupBox,
    QCheckBox,
    QPushButton,
    QFileDialog,
    QColorDialog,
    QSizePolicy,
    QFormLayout,
    QScrollArea,
)
from PySide6.QtGui import QColor

from screen_selector.selector.domain.magnifier_zoom import (
    MAGNIFIER_RELATIVE_ZOOM_MAXIMUM,
    MAGNIFIER_RELATIVE_ZOOM_MINIMUM,
    MAGNIFIER_STATIC_ZOOM_MAXIMUM,
    MAGNIFIER_STATIC_ZOOM_MINIMUM,
)
from screen_selector.autosave_settings import autosave_path_issue, default_selector_autosave_path
from screen_selector.geometry_change_settings import (
    geometry_change_confirmation_enabled,
    geometry_change_refresh_defaults,
)
from ui_common.scroll_area import install_scroll_area_content_guard
from ui_common.information_popover import InformationButton
from settings_modules.tabs.base_settings_tab import BaseSettingsTab
from settings_modules.tabs.ui_settings_view_model import UiSettingsViewModel

logger = logging.getLogger(__name__)


class UISettingsTab(BaseSettingsTab):
    """User interface settings tab"""

    def __init__(self, settings_manager, parent=None):
        """
        Initialization of the user interface settings tab

        Args:
            settings_manager: Settings manager
            parent: Parent widget
        """
        super().__init__(settings_manager, parent)
        self._last_emitted_save_path = None
        self.highlight_color = QColor("#FF0000")  # Red by default
        self._init_ui()
        self._load_settings()

    def _init_ui(self):
        """Interface initialization"""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        main_layout.addWidget(scroll)

        content = QWidget()
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)

        layout = QVBoxLayout(content)

        # Selection settings group
        self.highlight_group = QGroupBox(self.tr("Настройки выделения"))
        highlight_layout = QFormLayout()
        highlight_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.highlight_group.setLayout(highlight_layout)

        # Selection color
        self.color_label = QLabel(self.tr("Цвет выделения:"))
        self.color_button = QPushButton()
        self.color_button.setObjectName("selectorHighlightColorButton")
        self.color_button.setFixedSize(24, 24)
        self.color_button.setStyleSheet(
            f"background-color: {self.highlight_color.name()}; border: 1px solid gray;"
        )
        self.color_button.clicked.connect(self._select_color)
        self.color_value = QLabel(self.highlight_color.name())
        color_field = QWidget()
        _color_field_layout = QHBoxLayout(color_field)
        _color_field_layout.setContentsMargins(0, 0, 0, 0)
        _color_field_layout.setSpacing(8)
        _color_field_layout.addWidget(self.color_button)
        _color_field_layout.addWidget(self.color_value)
        _color_field_layout.addStretch()
        highlight_layout.addRow(self.color_label, color_field)

        # Setting the selection border width
        self.border_label = QLabel(self.tr("Ширина границы (px):"))
        self.border_spin = QSpinBox()
        self.border_spin.setRange(1, 10)
        self.border_spin.setSingleStep(1)
        highlight_layout.addRow(self.border_label, self.border_spin)

        layout.addWidget(self.highlight_group)

        # Saving settings group
        self.save_group = QGroupBox(self.tr("Настройки сохранения"))
        save_layout = QFormLayout()
        save_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.save_group.setLayout(save_layout)

        # Directory for automatic saving
        self.path_label = QLabel(self.tr("Каталог автосохранения:"))
        self.path_help = InformationButton(self.save_group)
        self.path_help.setObjectName("selectorAutosavePathHelp")
        path_heading = QWidget(self.save_group)
        path_heading_layout = QHBoxLayout(path_heading)
        path_heading_layout.setContentsMargins(0, 0, 0, 0)
        path_heading_layout.addWidget(self.path_label)
        path_heading_layout.addWidget(self.path_help)
        path_heading_layout.addStretch()
        self.path_edit = QLineEdit()
        self.path_edit.setObjectName("selectorAutosavePathEdit")
        self.path_label.setBuddy(self.path_edit)
        self.browse_button = QPushButton(self.tr("Обзор..."))
        set_compact_icon(self.browse_button, self.tr("Выбрать каталог автосохранения"), glyph='folder-open',
                         tooltip=self.tr("Выбрать каталог"))
        self.browse_button.setObjectName("selectorAutosaveBrowseButton")
        self.browse_button.clicked.connect(self._browse_save_path)
        self.reset_path_button = QPushButton()
        self.reset_path_button.setObjectName("selectorAutosaveResetButton")
        self.reset_path_button.clicked.connect(self._reset_save_path)
        path_field = QWidget()
        _path_field_layout = QHBoxLayout(path_field)
        _path_field_layout.setContentsMargins(0, 0, 0, 0)
        _path_field_layout.setSpacing(8)
        _path_field_layout.addWidget(self.path_edit)
        _path_field_layout.addWidget(self.browse_button)
        _path_field_layout.addWidget(self.reset_path_button)
        save_layout.addRow(path_heading, path_field)
        self.path_error = QLabel()
        self.path_error.setObjectName("selectorAutosavePathError")
        self.path_error.setWordWrap(True)
        save_layout.addRow(self.path_error)

        # Remember the last save directory
        self.remember_path = QCheckBox(
            self.tr("Запоминать последний каталог сохранения")
        )
        save_layout.addRow(self.remember_path)

        layout.addWidget(self.save_group)

        # Magnifier settings group
        self.magnifier_group = QGroupBox(self.tr("Настройки лупы"))
        magnifier_layout = QFormLayout()
        magnifier_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.magnifier_group.setLayout(magnifier_layout)

        # Turning the magnifier on/off
        self.enable_magnifier = QCheckBox(self.tr("Включить лупу"))
        self.enable_magnifier.setObjectName("selectorMagnifierEnabledCheck")
        self.magnifier_help = InformationButton(self.magnifier_group)
        self.magnifier_help.setObjectName("selectorMagnifierPreparationHelp")
        magnifier_heading = QHBoxLayout()
        magnifier_heading.addWidget(self.enable_magnifier)
        magnifier_heading.addWidget(self.magnifier_help)
        magnifier_heading.addStretch()
        magnifier_layout.addRow(magnifier_heading)

        self.magnifier_relative_zoom_label = QLabel(
            self.tr("Относительный зум:")
        )
        self.magnifier_relative_zoom_spin = QDoubleSpinBox()
        self.magnifier_relative_zoom_spin.setObjectName(
            "selectorMagnifierRelativeZoomSpin"
        )
        self.magnifier_relative_zoom_spin.setRange(
            MAGNIFIER_RELATIVE_ZOOM_MINIMUM,
            MAGNIFIER_RELATIVE_ZOOM_MAXIMUM,
        )
        self.magnifier_relative_zoom_spin.setSingleStep(0.25)
        self.magnifier_relative_zoom_spin.setDecimals(2)
        self.magnifier_relative_zoom_spin.setSuffix("×")
        self.magnifier_relative_zoom_label.setBuddy(
            self.magnifier_relative_zoom_spin
        )
        magnifier_layout.addRow(
            self.magnifier_relative_zoom_label,
            self.magnifier_relative_zoom_spin,
        )

        self.magnifier_static_zoom_check = QCheckBox(
            self.tr("Использовать статический зум")
        )
        self.magnifier_static_zoom_check.setObjectName(
            "selectorMagnifierStaticZoomEnabledCheck"
        )
        magnifier_layout.addRow(self.magnifier_static_zoom_check)

        self.magnifier_static_zoom_label = QLabel(self.tr("Статический зум:"))
        self.magnifier_static_zoom_spin = QDoubleSpinBox()
        self.magnifier_static_zoom_spin.setObjectName(
            "selectorMagnifierStaticZoomSpin"
        )
        self.magnifier_static_zoom_spin.setRange(
            MAGNIFIER_STATIC_ZOOM_MINIMUM,
            MAGNIFIER_STATIC_ZOOM_MAXIMUM,
        )
        self.magnifier_static_zoom_spin.setSingleStep(0.5)
        self.magnifier_static_zoom_spin.setDecimals(1)
        self.magnifier_static_zoom_spin.setSuffix("×")
        self.magnifier_static_zoom_label.setBuddy(self.magnifier_static_zoom_spin)
        magnifier_layout.addRow(
            self.magnifier_static_zoom_label,
            self.magnifier_static_zoom_spin,
        )

        layout.addWidget(self.magnifier_group)
        self.geometry_group = QGroupBox()
        geometry_layout = QVBoxLayout(self.geometry_group)
        self.geometry_scope_label = QLabel(self.geometry_group)
        self.geometry_help = InformationButton(self.geometry_group)
        self.geometry_help.setObjectName("selectorGeometryDefaultsHelp")
        geometry_heading = QHBoxLayout()
        geometry_heading.addWidget(self.geometry_scope_label)
        geometry_heading.addWidget(self.geometry_help)
        geometry_heading.addStretch()
        geometry_layout.addLayout(geometry_heading)
        self.geometry_confirm_check = QCheckBox()
        self.geometry_confirm_check.setObjectName("selectorGeometryConfirmCheck")
        self.geometry_cv_check = QCheckBox()
        self.geometry_cv_check.setObjectName("selectorGeometryRefreshCvDefaultCheck")
        self.geometry_video_check = QCheckBox()
        self.geometry_video_check.setObjectName("selectorGeometryResetVideoDefaultCheck")
        self.geometry_modes_check = QCheckBox()
        self.geometry_modes_check.setObjectName("selectorGeometryRefreshModesDefaultCheck")
        for control in (
            self.geometry_cv_check,
            self.geometry_video_check,
            self.geometry_modes_check,
            self.geometry_confirm_check,
        ):
            geometry_layout.addWidget(control)
            control.toggled.connect(self._on_settings_changed)
        layout.addWidget(self.geometry_group)
        layout.addStretch()

        # Connect the signals
        self.border_spin.valueChanged.connect(self._on_settings_changed)
        self.path_edit.editingFinished.connect(self.commit_pending_save_path)
        self.path_edit.textChanged.connect(self._validate_save_path)
        self.remember_path.toggled.connect(self._on_settings_changed)

        # Signals for the magnifier
        self.enable_magnifier.toggled.connect(self._on_settings_changed)
        self.magnifier_relative_zoom_spin.valueChanged.connect(
            self._on_settings_changed
        )
        self.magnifier_static_zoom_check.toggled.connect(
            self._update_magnifier_zoom_controls
        )
        self.magnifier_static_zoom_check.toggled.connect(
            self._on_settings_changed
        )
        self.magnifier_static_zoom_spin.valueChanged.connect(
            self._on_settings_changed
        )

        self.retranslate_ui()
        self._apply_layout_standards()

    def _load_settings(self):
        """Loading settings"""
        view_model = UiSettingsViewModel.load(self.settings_manager)
        self._apply_view_model(view_model)
        self._last_emitted_save_path = view_model.auto_save_path
        defaults = geometry_change_refresh_defaults(self.settings_manager)
        self.geometry_cv_check.setChecked(defaults["cv"])
        self.geometry_video_check.setChecked(defaults["video_cv"])
        self.geometry_modes_check.setChecked(defaults["mode_workspaces"])
        self.geometry_confirm_check.setChecked(
            geometry_change_confirmation_enabled(self.settings_manager)
        )

    def _apply_view_model(self, view_model: UiSettingsViewModel):
        """Apply typed settings values to widgets."""
        self.highlight_color = QColor(view_model.highlight_color)
        self.color_button.setStyleSheet(
            f"background-color: {self.highlight_color.name()}; border: 1px solid gray;"
        )
        self.color_value.setText(self.highlight_color.name())
        self.border_spin.setValue(view_model.selection_border_width)
        self.path_edit.setText(view_model.auto_save_path)
        self.remember_path.setChecked(view_model.remember_last_save_location)
        self.enable_magnifier.setChecked(view_model.magnifier_enabled)
        self.magnifier_relative_zoom_spin.setValue(
            view_model.magnifier_relative_zoom
        )
        self.magnifier_static_zoom_check.setChecked(
            view_model.magnifier_static_zoom_enabled
        )
        self.magnifier_static_zoom_spin.setValue(
            view_model.magnifier_static_zoom_factor
        )
        self._update_magnifier_zoom_controls()

    def _select_color(self):
        """Opens the color selection dialog"""
        color = QColorDialog.getColor(
            self.highlight_color, self, self.tr("Выберите цвет выделения")
        )
        if color.isValid():
            self.highlight_color = color
            self.color_button.setStyleSheet(
                f"background-color: {color.name()}; border: 1px solid gray;"
            )
            self.color_value.setText(color.name())
            self._on_settings_changed()

    def _browse_save_path(self):
        """Opens the directory selection dialog for autosave"""
        dir_path = QFileDialog.getExistingDirectory(
            self, self.tr("Выберите каталог для автосохранения"), self.path_edit.text()
        )
        if dir_path:
            self.path_edit.setText(dir_path)
            self.commit_pending_save_path()

    def _reset_save_path(self):
        self.path_edit.setText(default_selector_autosave_path())
        self.commit_pending_save_path()

    def commit_pending_save_path(self) -> bool:
        """A finished valid path edit is the sole immediate path-write signal."""
        if not self._validate_save_path(check_access=True):
            return False
        path = self.path_edit.text()
        if path != self._last_emitted_save_path:
            self._last_emitted_save_path = path
            self.settings_changed.emit({"ui": {"auto_save_path": path}})
        return True

    def _on_settings_changed(self):
        """Other controls never publish a path that is still being edited."""
        payload = self.get_settings()
        payload["ui"].pop("auto_save_path")
        self.settings_changed.emit(payload)

    def get_settings(self) -> dict:
        """Getting the current tab settings"""
        payload = self._current_view_model().to_settings_dict()
        payload["selector"] = {"geometry_change": {
            "confirm": self.geometry_confirm_check.isChecked(),
            "refresh_cv": self.geometry_cv_check.isChecked(),
            "reset_video": self.geometry_video_check.isChecked(),
            "refresh_mode_workspaces": self.geometry_modes_check.isChecked(),
        }}
        return payload

    def _validate_save_path(self, _text=None, *, check_access=False) -> bool:
        issue = autosave_path_issue(self.path_edit.text(), check_access=check_access)
        messages = {
            "empty": self.tr("Укажите каталог автосохранения или нажмите «Сбросить»."),
            "relative": self.tr("Укажите полный путь к каталогу."),
            "invalid": self.tr("Путь содержит недопустимые символы."),
            "not_directory": self.tr("Путь указывает на файл, а не на каталог."),
            "not_writable": self.tr("Нет доступа на запись в каталог."),
            "unavailable": self.tr("Не удалось проверить доступность каталога."),
        }
        message = messages.get(issue, "")
        self.path_error.setText(message)
        self.path_error.setVisible(bool(message))
        self.path_edit.setAccessibleDescription(message or self._autosave_path_hint)
        return not issue

    def validate_settings(self) -> bool:
        valid = self._validate_save_path(check_access=True)
        if not valid:
            self.path_edit.setFocus()
        return valid

    def _current_view_model(self) -> UiSettingsViewModel:
        return UiSettingsViewModel(
            highlight_color=self.highlight_color.name(),
            selection_border_width=self.border_spin.value(),
            auto_save_path=self.path_edit.text(),
            remember_last_save_location=self.remember_path.isChecked(),
            magnifier_enabled=self.enable_magnifier.isChecked(),
            magnifier_relative_zoom=(
                self.magnifier_relative_zoom_spin.value()
            ),
            magnifier_static_zoom_enabled=(
                self.magnifier_static_zoom_check.isChecked()
            ),
            magnifier_static_zoom_factor=self.magnifier_static_zoom_spin.value(),
        )

    def _update_magnifier_zoom_controls(self, _checked: bool | None = None) -> None:
        static_enabled = self.magnifier_static_zoom_check.isChecked()
        self.magnifier_relative_zoom_label.setEnabled(not static_enabled)
        self.magnifier_relative_zoom_spin.setEnabled(not static_enabled)
        self.magnifier_static_zoom_label.setEnabled(static_enabled)
        self.magnifier_static_zoom_spin.setEnabled(static_enabled)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def retranslate_ui(self):
        """Updates the interface translations"""
        # Update the group texts
        self.highlight_group.setTitle(self.tr("Настройки выделения"))
        self.save_group.setTitle(self.tr("Настройки сохранения"))
        self.magnifier_group.setTitle(self.tr("Настройки лупы"))

        # Update the labels
        self.color_label.setText(self.tr("Цвет выделения:"))
        self.border_label.setText(self.tr("Ширина границы (px):"))
        self.path_label.setText(self.tr("Каталог автосохранения:"))

        # Update the buttons
        set_compact_icon(self.browse_button, self.tr("Выбрать каталог автосохранения"), glyph='folder-open',
                         tooltip=self.tr("Выбрать каталог"))
        self.reset_path_button.setText(self.tr("Сбросить"))
        self.reset_path_button.setToolTip(self.tr("Вернуть исходный каталог автосохранения"))
        self._autosave_path_hint = self.tr(
            "Полный путь к каталогу. Новый каталог будет создан при следующем открытии "
            "Selector; тогда же начнёт действовать изменение. Существующие файлы не переносятся."
        )
        self.path_help.set_content(self.tr("Каталог автосохранения"), self._autosave_path_hint)
        self.geometry_group.setTitle(self.tr("После изменения геометрии"))
        self.geometry_scope_label.setText(self.tr("Действия после изменения границ рамки:"))
        self.geometry_help.set_content(self.tr("После изменения геометрии"), self.tr(
            "Отмеченные действия выполняются сразу после перемещения или изменения "
            "размеров рамки. Если включено подтверждение, сначала появляется диалог: "
            "в нём можно изменить выбор или отменить правку. "
            "Ресурсоёмкая обработка запускается отдельно."
        ))
        self.geometry_confirm_check.setText(
            self.tr("Спрашивать подтверждение после изменения границ рамки")
        )
        self.geometry_confirm_check.setToolTip(self.tr(
            "Показывать диалог с этими действиями и кнопкой отмены правки. "
            "По умолчанию выключено."
        ))
        self.geometry_cv_check.setText(self.tr("Обновлять область обработки и очищать предпросмотр шагов"))
        self.geometry_video_check.setText(self.tr("Сбрасывать ROI, seed и маски обработки видео"))
        self.geometry_video_check.setToolTip(self.tr(
            "Удаляет подготовленные ROI, seed и маски. По умолчанию выключено."
        ))
        self.geometry_modes_check.setText(self.tr("Обновлять рабочие области режимов обработки"))
        self._validate_save_path()

        # Update the checkbox
        self.remember_path.setText(self.tr("Запоминать последний каталог сохранения"))
        self.color_button.setToolTip(self.tr("Выбрать цвет выделения"))
        self.color_button.setAccessibleName(self.tr("Выбрать цвет выделения"))
        self.border_spin.setToolTip(self.tr("Толщина рамки выделения"))
        self.path_edit.setToolTip(self.tr("Каталог, куда сохранять файлы"))
        self.remember_path.setToolTip(self.tr("Запоминать последний выбранный каталог"))

        # Magnifier
        self.enable_magnifier.setText(self.tr("Включить лупу"))
        self.magnifier_help.set_content(self.tr("Настройка лупы заранее"), self.tr(
            "Параметры можно настроить заранее, даже когда лупа выключена. "
            "Они вступят в силу после применения настроек и включения лупы."
        ))
        self.magnifier_relative_zoom_label.setText(
            self.tr("Относительный зум:")
        )
        self.magnifier_static_zoom_check.setText(
            self.tr("Использовать статический зум")
        )
        self.magnifier_static_zoom_label.setText(self.tr("Статический зум:"))
        self.enable_magnifier.setToolTip(self.tr("Включает/выключает лупу"))
        self.magnifier_relative_zoom_spin.setToolTip(
            self.tr(
                "Увеличение относительно текущего масштаба Canvas. "
                "В режиме «Детали» значение 4× делает пиксели в лупе "
                "вчетверо крупнее, в том числе при максимальном зуме Canvas."
            )
        )
        self.magnifier_static_zoom_check.setToolTip(
            self.tr("Отключает связь с масштабом Canvas")
        )
        self.magnifier_static_zoom_spin.setToolTip(
            self.tr("Фиксированный масштаб лупы при включённом статическом режиме")
        )

    def _apply_layout_standards(self):
        if isinstance(self.layout(), QVBoxLayout):
            self.layout().setContentsMargins(12, 12, 12, 12)
            self.layout().setSpacing(8)
        for grp in (self.highlight_group, self.save_group, self.magnifier_group, self.geometry_group):
            lay = grp.layout()
            if lay:
                lay.setContentsMargins(8, 8, 8, 8)
                lay.setSpacing(8)
        self.path_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.browse_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
