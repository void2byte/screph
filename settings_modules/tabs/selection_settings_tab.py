"""
Module with the element selection settings widget.
"""

from ui_common.compact_icons import set_compact_icon
from ui_common.palette import make_secondary

import logging
import sys
from PySide6.QtCore import Qt, Signal, QSignalBlocker
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QSpinBox,
    QDoubleSpinBox,
    QGroupBox,
    QSlider,
    QColorDialog,
    QPushButton,
    QLineEdit,
    QCheckBox,
    QComboBox,
    QToolButton,
    QSizePolicy,
    QFormLayout,
    QScrollArea,
)
from PySide6.QtGui import QColor

from settings_modules.tabs.base_settings_tab import BaseSettingsTab
from settings_modules.tabs.selection_settings_view_model import (
    SelectionSettingsViewModel,
)
from screen_selector.cursor_guides import (
    CURSOR_GUIDES_CURSOR_MODE_COUPLED,
    CURSOR_GUIDES_CURSOR_MODE_SYSTEM,
)
from screen_selector.microphone_prewarm import (
    MICROPHONE_PREWARM_DISABLED,
)
from ui_common.scroll_area import install_scroll_area_content_guard

logger = logging.getLogger(__name__)

# QSpinBox stores a signed C++ int; these are representation limits, not
# additional restrictions on the Selector settings contract.
_SPIN_INT_MAX = 2**31 - 1
_PRECISE_NUMERIC_FIELDS = {
    "darkening_factor": "darkening_slider",
    "default_width": "default_width_spin",
    "selected_width": "selected_width_spin",
    "highlight_width": "highlight_width_spin",
    "edge_width": "edge_width_spin",
    "dash_len_ratio": "dash_len_spin",
    "dash_gap_ratio": "dash_gap_spin",
    "path_hit_width": "path_hit_width_spin",
    "close_snap_radius": "close_snap_spin",
    "cursor_guides_width": "cursor_guides_width_spin",
}


class SelectionSettingsTab(BaseSettingsTab):
    """Element selection settings tab"""

    def __init__(self, settings_manager, parent=None):
        """
        Initialization of the element selection settings tab

        Args:
            settings_manager: Settings manager
            parent: Parent widget
        """
        super().__init__(settings_manager, parent)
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

        self.microphone_group = QGroupBox()
        microphone_layout = QFormLayout()
        microphone_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.microphone_group.setLayout(microphone_layout)

        self.voice_annotation_autostart_checkbox = QCheckBox()
        microphone_layout.addRow(self.voice_annotation_autostart_checkbox)

        self.microphone_prewarm_label = QLabel()
        self.microphone_prewarm_combo = QComboBox()
        self.microphone_prewarm_combo.addItem("", MICROPHONE_PREWARM_DISABLED)
        microphone_layout.addRow(
            self.microphone_prewarm_label,
            self.microphone_prewarm_combo,
        )

        self.microphone_prewarm_hint = QLabel()
        self.microphone_prewarm_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.microphone_prewarm_hint.setWordWrap(True)
        make_secondary(self.microphone_prewarm_hint)
        microphone_layout.addRow(self.microphone_prewarm_hint)
        layout.addWidget(self.microphone_group)

        # Minimum selection size settings group
        self.size_group = QGroupBox(self.tr("Минимальные размеры выделения"))
        size_layout = QFormLayout()
        size_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.size_group.setLayout(size_layout)

        # Setting the minimum sizes (W×H) with an option to link them
        self.width_label = QLabel(self.tr("Минимальный размер (W×H):"))
        self.min_width_spin = QSpinBox()
        self.min_width_spin.setRange(1, _SPIN_INT_MAX)
        self.min_width_spin.setSingleStep(1)
        self.link_sizes_btn = QToolButton()
        self.link_sizes_btn.setCheckable(True)
        self.link_sizes_btn.setChecked(True)
        self._update_link_btn_text()
        self.dim_mult_label = QLabel("×")
        self.min_height_spin = QSpinBox()
        self.min_height_spin.setRange(1, _SPIN_INT_MAX)
        self.min_height_spin.setSingleStep(1)
        width_field = QWidget()
        _width_layout = QHBoxLayout(width_field)
        _width_layout.setContentsMargins(0, 0, 0, 0)
        _width_layout.setSpacing(8)
        _width_layout.addWidget(self.min_width_spin)
        _width_layout.addWidget(self.link_sizes_btn)
        _width_layout.addWidget(self.dim_mult_label)
        _width_layout.addWidget(self.min_height_spin)
        # Without a trailing stretch the «×» label took the spare width and
        # pushed the height field to the far edge of the group.
        _width_layout.addStretch(1)
        size_layout.addRow(self.width_label, width_field)

        layout.addWidget(self.size_group)

        # Background dimming settings group
        self.darkening_group = QGroupBox(self.tr("Затемнение фона"))
        darkening_layout = QFormLayout()
        darkening_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.darkening_group.setLayout(darkening_layout)

        # Setting the dimming factor
        self.darkening_label = QLabel(self.tr("Степень затемнения:"))
        self.darkening_slider = QSlider(Qt.Orientation.Horizontal)
        self.darkening_slider.setRange(0, 100)
        self.darkening_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.darkening_slider.setTickInterval(10)

        self.darkening_value_label = QLabel("50%")
        self.darkening_slider.valueChanged.connect(
            lambda v: self.darkening_value_label.setText(f"{v}%")
        )
        dark_field = QWidget()
        _dark_layout = QHBoxLayout(dark_field)
        _dark_layout.setContentsMargins(0, 0, 0, 0)
        _dark_layout.setSpacing(8)
        _dark_layout.addWidget(self.darkening_slider)
        _dark_layout.addWidget(self.darkening_value_label)
        darkening_layout.addRow(self.darkening_label, dark_field)

        self.darkening_info = QLabel(
            self.tr("0 % — без затемнения, 100 % — полностью тёмный фон")
        )
        # «midlight» is almost the window color in the dark theme; use the
        # same hint role as the microphone hint of this page.
        make_secondary(self.darkening_info)
        self.darkening_info.setWordWrap(True)
        darkening_layout.addRow(self.darkening_info)

        layout.addWidget(self.darkening_group)

        # Selection style group
        self.style_group = QGroupBox(self.tr("Стиль выделения"))
        style_layout = QFormLayout()
        style_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.style_group.setLayout(style_layout)

        self.fixed_thickness_checkbox = QCheckBox(
            self.tr("Фиксированная толщина (в пикселах экрана)")
        )
        style_layout.addRow(self.fixed_thickness_checkbox)

        self.reveal_on_hover_checkbox = QCheckBox()
        self.reveal_on_hover_checkbox.setObjectName("canvasRevealOnHover")
        style_layout.addRow(self.reveal_on_hover_checkbox)

        # Frame widths
        self.default_width_label = QLabel(self.tr("Толщина обычной рамки:"))
        self.default_width_spin = QDoubleSpinBox()
        self.default_width_spin.setRange(0.0, sys.float_info.max)
        self.default_width_spin.setSingleStep(0.1)
        style_layout.addRow(self.default_width_label, self.default_width_spin)

        self.selected_width_label = QLabel(self.tr("Толщина рамки выбранного:"))
        self.selected_width_spin = QDoubleSpinBox()
        self.selected_width_spin.setRange(0.0, sys.float_info.max)
        self.selected_width_spin.setSingleStep(0.1)
        style_layout.addRow(self.selected_width_label, self.selected_width_spin)

        self.highlight_width_label = QLabel(self.tr("Толщина пунктирной рамки:"))
        self.highlight_width_spin = QDoubleSpinBox()
        self.highlight_width_spin.setRange(0.0, sys.float_info.max)
        self.highlight_width_spin.setSingleStep(0.1)
        style_layout.addRow(self.highlight_width_label, self.highlight_width_spin)

        self.edge_width_label = QLabel(self.tr("Толщина ребра:"))
        self.edge_width_spin = QDoubleSpinBox()
        self.edge_width_spin.setRange(0.0, sys.float_info.max)
        self.edge_width_spin.setSingleStep(0.1)
        style_layout.addRow(self.edge_width_label, self.edge_width_spin)

        # Dash factors
        self.dash_len_label = QLabel(self.tr("Коэф. длины штриха:"))
        self.dash_len_spin = QDoubleSpinBox()
        self.dash_len_spin.setRange(0.5, 10.0)
        self.dash_len_spin.setSingleStep(0.1)
        style_layout.addRow(self.dash_len_label, self.dash_len_spin)
        self.dash_gap_label = QLabel(self.tr("Коэф. промежутка:"))
        self.dash_gap_spin = QDoubleSpinBox()
        self.dash_gap_spin.setRange(0.5, 10.0)
        self.dash_gap_spin.setSingleStep(0.1)
        style_layout.addRow(self.dash_gap_label, self.dash_gap_spin)

        # Colors (hex), simplified
        self.default_color_label = QLabel(self.tr("Цвет обычной рамки:"))
        self.default_color_edit = QLineEdit()
        self.default_color_btn = QPushButton(self.tr("Выбрать"))
        set_compact_icon(self.default_color_btn, self.tr("Выбрать цвет обычной рамки"), glyph='palette')
        def_color_field = QWidget()
        _def_color_layout = QHBoxLayout(def_color_field)
        _def_color_layout.setContentsMargins(0, 0, 0, 0)
        _def_color_layout.setSpacing(8)
        _def_color_layout.addWidget(self.default_color_edit)
        _def_color_layout.addWidget(self.default_color_btn)
        style_layout.addRow(self.default_color_label, def_color_field)

        self.selected_color_label = QLabel(self.tr("Цвет рамки выбранного:"))
        self.selected_color_edit = QLineEdit()
        self.selected_color_btn = QPushButton(self.tr("Выбрать"))
        sel_color_field = QWidget()
        _sel_color_layout = QHBoxLayout(sel_color_field)
        _sel_color_layout.setContentsMargins(0, 0, 0, 0)
        _sel_color_layout.setSpacing(8)
        _sel_color_layout.addWidget(self.selected_color_edit)
        _sel_color_layout.addWidget(self.selected_color_btn)
        style_layout.addRow(self.selected_color_label, sel_color_field)

        self.highlight_color_label = QLabel(self.tr("Цвет пунктирной рамки:"))
        self.highlight_color_edit = QLineEdit()
        self.highlight_color_btn = QPushButton(self.tr("Выбрать"))
        hi_color_field = QWidget()
        _hi_color_layout = QHBoxLayout(hi_color_field)
        _hi_color_layout.setContentsMargins(0, 0, 0, 0)
        _hi_color_layout.setSpacing(8)
        _hi_color_layout.addWidget(self.highlight_color_edit)
        _hi_color_layout.addWidget(self.highlight_color_btn)
        style_layout.addRow(self.highlight_color_label, hi_color_field)

        self.edge_color_label = QLabel(self.tr("Цвет ребра:"))
        self.edge_color_edit = QLineEdit()
        self.edge_color_btn = QPushButton(self.tr("Выбрать"))
        edge_color_field = QWidget()
        _edge_color_layout = QHBoxLayout(edge_color_field)
        _edge_color_layout.setContentsMargins(0, 0, 0, 0)
        _edge_color_layout.setSpacing(8)
        _edge_color_layout.addWidget(self.edge_color_edit)
        _edge_color_layout.addWidget(self.edge_color_btn)
        style_layout.addRow(self.edge_color_label, edge_color_field)

        layout.addWidget(self.style_group)

        # Geometry settings group
        self.geometry_group = QGroupBox(self.tr("Геометрия"))
        geometry_layout = QFormLayout()
        geometry_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.geometry_group.setLayout(geometry_layout)

        # Vertex handle size
        self.vertex_handle_label = QLabel(self.tr("Размер ручек вершин (px):"))
        self.vertex_handle_spin = QSpinBox()
        self.vertex_handle_spin.setRange(1, _SPIN_INT_MAX)
        self.vertex_handle_spin.setSingleStep(1)
        geometry_layout.addRow(self.vertex_handle_label, self.vertex_handle_spin)

        # Path hit-test width
        self.path_hit_width_label = QLabel(self.tr("Ширина зоны попадания по контуру (px):"))
        self.path_hit_width_spin = QDoubleSpinBox()
        self.path_hit_width_spin.setRange(0.0, sys.float_info.max)
        self.path_hit_width_spin.setSingleStep(0.5)
        geometry_layout.addRow(self.path_hit_width_label, self.path_hit_width_spin)

        # Radius of snapping to the starting point
        self.close_snap_label = QLabel(self.tr("Радиус примагничивания (px):"))
        self.close_snap_spin = QDoubleSpinBox()
        self.close_snap_spin.setRange(0.0, sys.float_info.max)
        self.close_snap_spin.setSingleStep(0.5)
        geometry_layout.addRow(self.close_snap_label, self.close_snap_spin)

        self.auto_pan_enabled_checkbox = QCheckBox(
            self.tr("Автоперемещение у края при выделении")
        )
        geometry_layout.addRow(self.auto_pan_enabled_checkbox)

        self.auto_pan_speed_label = QLabel(
            self.tr("Скорость автоперемещения:")
        )
        self.auto_pan_speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.auto_pan_speed_slider.setRange(25, 300)
        self.auto_pan_speed_slider.setSingleStep(5)
        self.auto_pan_speed_slider.setPageStep(25)
        self.auto_pan_speed_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.auto_pan_speed_slider.setTickInterval(25)
        self.auto_pan_speed_value_label = QLabel("100%")
        auto_pan_speed_field = QWidget()
        _auto_pan_speed_layout = QHBoxLayout(auto_pan_speed_field)
        _auto_pan_speed_layout.setContentsMargins(0, 0, 0, 0)
        _auto_pan_speed_layout.setSpacing(8)
        _auto_pan_speed_layout.addWidget(self.auto_pan_speed_slider)
        _auto_pan_speed_layout.addWidget(self.auto_pan_speed_value_label)
        geometry_layout.addRow(self.auto_pan_speed_label, auto_pan_speed_field)
        layout.addWidget(self.geometry_group)

        self.cursor_hints_group = QGroupBox(self.tr("Подсказки на холсте"))
        cursor_hints_layout = QVBoxLayout(self.cursor_hints_group)
        self.cursor_hints_enabled_checkbox = QCheckBox(
            self.tr("Подсказки у курсора")
        )
        self.cursor_hints_enabled_checkbox.setObjectName(
            "selectorCursorHintsEnabled"
        )
        cursor_hints_layout.addWidget(self.cursor_hints_enabled_checkbox)
        layout.addWidget(self.cursor_hints_group)

        self.cursor_guides_group = QGroupBox(self.tr("Направляющие курсора"))
        cursor_guides_layout = QFormLayout()
        cursor_guides_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.cursor_guides_group.setLayout(cursor_guides_layout)

        self.cursor_guides_enabled_checkbox = QCheckBox(
            self.tr("Показывать направляющие при создании выделения")
        )
        cursor_guides_layout.addRow(self.cursor_guides_enabled_checkbox)

        self.cursor_guides_cursor_mode_label = QLabel()
        self.cursor_guides_cursor_mode_combo = QComboBox()
        self.cursor_guides_cursor_mode_combo.addItem(
            "",
            CURSOR_GUIDES_CURSOR_MODE_SYSTEM,
        )
        self.cursor_guides_cursor_mode_combo.addItem(
            "",
            CURSOR_GUIDES_CURSOR_MODE_COUPLED,
        )
        cursor_guides_layout.addRow(
            self.cursor_guides_cursor_mode_label,
            self.cursor_guides_cursor_mode_combo,
        )

        self.cursor_guides_horizontal_checkbox = QCheckBox(
            self.tr("Горизонтальная линия")
        )
        self.cursor_guides_vertical_checkbox = QCheckBox(
            self.tr("Вертикальная линия")
        )
        cursor_guides_layout.addRow(self.cursor_guides_horizontal_checkbox)
        cursor_guides_layout.addRow(self.cursor_guides_vertical_checkbox)

        self.cursor_guides_color_label = QLabel(self.tr("Цвет:"))
        self.cursor_guides_color_edit = QLineEdit()
        self.cursor_guides_color_btn = QPushButton(self.tr("Выбрать"))
        cursor_guides_color_field = QWidget()
        cursor_guides_color_layout = QHBoxLayout(cursor_guides_color_field)
        cursor_guides_color_layout.setContentsMargins(0, 0, 0, 0)
        cursor_guides_color_layout.setSpacing(8)
        cursor_guides_color_layout.addWidget(self.cursor_guides_color_edit)
        cursor_guides_color_layout.addWidget(self.cursor_guides_color_btn)
        cursor_guides_layout.addRow(
            self.cursor_guides_color_label,
            cursor_guides_color_field,
        )

        self.cursor_guides_width_label = QLabel(self.tr("Толщина (px):"))
        self.cursor_guides_width_spin = QDoubleSpinBox()
        self.cursor_guides_width_spin.setRange(0.5, 10.0)
        self.cursor_guides_width_spin.setSingleStep(0.5)
        cursor_guides_layout.addRow(
            self.cursor_guides_width_label,
            self.cursor_guides_width_spin,
        )

        self.cursor_guides_opacity_label = QLabel(self.tr("Непрозрачность:"))
        self.cursor_guides_opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.cursor_guides_opacity_slider.setRange(0, 100)
        self.cursor_guides_opacity_slider.setSingleStep(5)
        self.cursor_guides_opacity_value_label = QLabel("65%")
        cursor_guides_opacity_field = QWidget()
        cursor_guides_opacity_layout = QHBoxLayout(cursor_guides_opacity_field)
        cursor_guides_opacity_layout.setContentsMargins(0, 0, 0, 0)
        cursor_guides_opacity_layout.setSpacing(8)
        cursor_guides_opacity_layout.addWidget(self.cursor_guides_opacity_slider)
        cursor_guides_opacity_layout.addWidget(
            self.cursor_guides_opacity_value_label
        )
        cursor_guides_layout.addRow(
            self.cursor_guides_opacity_label,
            cursor_guides_opacity_field,
        )

        self.cursor_guides_dashed_checkbox = QCheckBox(
            self.tr("Пунктирные линии")
        )
        cursor_guides_layout.addRow(self.cursor_guides_dashed_checkbox)
        layout.addWidget(self.cursor_guides_group)

        layout.addStretch()

        # Connect the signals
        self.min_width_spin.valueChanged.connect(self._sync_min_sizes_from_width)
        self.min_height_spin.valueChanged.connect(self._sync_min_sizes_from_height)
        self.link_sizes_btn.toggled.connect(self._on_link_toggled)
        self.min_width_spin.valueChanged.connect(self._on_settings_changed)
        self.min_height_spin.valueChanged.connect(self._on_settings_changed)
        self.darkening_slider.valueChanged.connect(self._on_settings_changed)
        self.voice_annotation_autostart_checkbox.stateChanged.connect(
            self._on_settings_changed
        )
        self.microphone_prewarm_combo.currentIndexChanged.connect(
            self._on_microphone_prewarm_mode_changed
        )
        self.fixed_thickness_checkbox.stateChanged.connect(self._on_settings_changed)
        self.reveal_on_hover_checkbox.stateChanged.connect(self._on_settings_changed)
        self.default_width_spin.valueChanged.connect(self._on_settings_changed)
        self.selected_width_spin.valueChanged.connect(self._on_settings_changed)
        self.highlight_width_spin.valueChanged.connect(self._on_settings_changed)
        self.edge_width_spin.valueChanged.connect(self._on_settings_changed)
        self.dash_len_spin.valueChanged.connect(self._on_settings_changed)
        self.dash_gap_spin.valueChanged.connect(self._on_settings_changed)
        self.default_color_btn.clicked.connect(
            lambda: self._pick_color(self.default_color_edit)
        )
        self.selected_color_btn.clicked.connect(
            lambda: self._pick_color(self.selected_color_edit)
        )
        self.highlight_color_btn.clicked.connect(
            lambda: self._pick_color(self.highlight_color_edit)
        )
        self.edge_color_btn.clicked.connect(
            lambda: self._pick_color(self.edge_color_edit)
        )
        # Geometry: signals
        self.vertex_handle_spin.valueChanged.connect(self._on_settings_changed)
        self.path_hit_width_spin.valueChanged.connect(self._on_settings_changed)
        self.close_snap_spin.valueChanged.connect(self._on_settings_changed)
        self.auto_pan_enabled_checkbox.stateChanged.connect(self._on_settings_changed)
        self.auto_pan_enabled_checkbox.stateChanged.connect(
            self._sync_auto_pan_speed_enabled
        )
        self.auto_pan_speed_slider.valueChanged.connect(
            self._on_auto_pan_speed_changed
        )
        self.cursor_guides_enabled_checkbox.stateChanged.connect(
            self._on_settings_changed
        )
        self.cursor_guides_enabled_checkbox.stateChanged.connect(
            self._sync_cursor_guides_controls_enabled
        )
        self.cursor_guides_cursor_mode_combo.currentIndexChanged.connect(
            self._on_settings_changed
        )
        self.cursor_guides_horizontal_checkbox.stateChanged.connect(
            self._on_settings_changed
        )
        self.cursor_guides_vertical_checkbox.stateChanged.connect(
            self._on_settings_changed
        )
        self.cursor_guides_color_btn.clicked.connect(
            lambda: self._pick_color(self.cursor_guides_color_edit)
        )
        self.cursor_guides_color_edit.editingFinished.connect(
            self._on_settings_changed
        )
        self.cursor_guides_width_spin.valueChanged.connect(
            self._on_settings_changed
        )
        self.cursor_guides_opacity_slider.valueChanged.connect(
            self._on_cursor_guides_opacity_changed
        )
        self.cursor_guides_dashed_checkbox.stateChanged.connect(
            self._on_settings_changed
        )
        self.cursor_hints_enabled_checkbox.stateChanged.connect(
            self._on_settings_changed
        )
        self.retranslate_ui()
        self._apply_layout_standards()

    def _update_link_btn_text(self):
        linked = self.link_sizes_btn.isChecked()
        set_compact_icon(
            self.link_sizes_btn,
            self.tr("Развязать ширину и высоту") if linked else self.tr("Связать ширину и высоту"),
            glyph="link" if linked else "unlink",
        )

    def _on_link_toggled(self, checked: bool):
        self._update_link_btn_text()
        self._on_settings_changed()

    def _sync_min_sizes_from_width(self, val: int):
        if hasattr(self, "link_sizes_btn") and self.link_sizes_btn.isChecked():
            blocker = QSignalBlocker(self.min_height_spin)
            self.min_height_spin.setValue(val)

    def _sync_min_sizes_from_height(self, val: int):
        if hasattr(self, "link_sizes_btn") and self.link_sizes_btn.isChecked():
            blocker = QSignalBlocker(self.min_width_spin)
            self.min_width_spin.setValue(val)

    def _pick_color(self, edit: QLineEdit):
        col = QColorDialog.getColor(
            QColor(edit.text() or "#000000"), self, self.tr("Выбор цвета")
        )
        if col.isValid():
            edit.setText(col.name())
            self._on_settings_changed()

    def _on_auto_pan_speed_changed(self, value: int):
        self.auto_pan_speed_value_label.setText(f"{int(value)}%")
        self._on_settings_changed()

    def _on_cursor_guides_opacity_changed(self, value: int):
        self.cursor_guides_opacity_value_label.setText(f"{int(value)}%")
        self._on_settings_changed()

    def _sync_cursor_guides_controls_enabled(self):
        enabled = self.cursor_guides_enabled_checkbox.isChecked()
        for widget in (
            self.cursor_guides_cursor_mode_label,
            self.cursor_guides_cursor_mode_combo,
            self.cursor_guides_horizontal_checkbox,
            self.cursor_guides_vertical_checkbox,
            self.cursor_guides_color_label,
            self.cursor_guides_color_edit,
            self.cursor_guides_color_btn,
            self.cursor_guides_width_label,
            self.cursor_guides_width_spin,
            self.cursor_guides_opacity_label,
            self.cursor_guides_opacity_slider,
            self.cursor_guides_opacity_value_label,
            self.cursor_guides_dashed_checkbox,
        ):
            widget.setEnabled(enabled)

    def _on_microphone_prewarm_mode_changed(self):
        self._update_microphone_prewarm_hint()
        self._on_settings_changed()

    def _update_microphone_prewarm_hint(self):
        self.microphone_prewarm_hint.setText(
            self.tr(
                "Микрофон открывается только во время голосовой сессии "
                "и освобождается после её завершения."
            )
        )

    def _sync_auto_pan_speed_enabled(self):
        enabled = self.auto_pan_enabled_checkbox.isChecked()
        self.auto_pan_speed_label.setEnabled(enabled)
        self.auto_pan_speed_slider.setEnabled(enabled)
        self.auto_pan_speed_value_label.setEnabled(enabled)

    def _load_settings(self):
        """Loading settings"""
        view_model = SelectionSettingsViewModel.load(self.settings_manager)
        self._apply_view_model(view_model)

    def _apply_view_model(self, view_model: SelectionSettingsViewModel):
        """Apply typed settings values to widgets."""
        blockers = [
            QSignalBlocker(widget)
            for widget in (self, *self.findChildren(QWidget))
        ]
        try:
            self._apply_view_model_widgets(view_model)
            # The widgets project a draft at their display precision. Keep the
            # original numbers until that projection changes, so an unrelated
            # edit cannot round persisted values on Apply.
            self._numeric_draft_baseline = {
                field: (getattr(view_model, field), getattr(self, control).value())
                for field, control in _PRECISE_NUMERIC_FIELDS.items()
            }
        finally:
            for blocker in reversed(blockers):
                blocker.unblock()

    def _apply_view_model_widgets(self, view_model: SelectionSettingsViewModel):
        self.voice_annotation_autostart_checkbox.setChecked(
            view_model.voice_annotation_autostart_enabled
        )
        microphone_index = self.microphone_prewarm_combo.findData(
            view_model.voice_microphone_prewarm_mode
        )
        if microphone_index < 0:
            microphone_index = self.microphone_prewarm_combo.findData(
                MICROPHONE_PREWARM_DISABLED
            )
        self.microphone_prewarm_combo.setCurrentIndex(microphone_index)
        self._update_microphone_prewarm_hint()
        self.min_width_spin.setValue(view_model.min_width)
        self.min_height_spin.setValue(view_model.min_height)
        self.link_sizes_btn.setChecked(view_model.link_min_sizes)
        self._update_link_btn_text()
        self.darkening_slider.setValue(int(view_model.darkening_factor * 100))
        self.fixed_thickness_checkbox.setChecked(view_model.fixed_thickness)
        self.reveal_on_hover_checkbox.setChecked(view_model.reveal_on_hover)
        self.default_width_spin.setValue(view_model.default_width)
        self.selected_width_spin.setValue(view_model.selected_width)
        self.highlight_width_spin.setValue(view_model.highlight_width)
        self.edge_width_spin.setValue(view_model.edge_width)
        self.dash_len_spin.setValue(view_model.dash_len_ratio)
        self.dash_gap_spin.setValue(view_model.dash_gap_ratio)
        self.default_color_edit.setText(view_model.default_color)
        self.selected_color_edit.setText(view_model.selected_color)
        self.highlight_color_edit.setText(view_model.highlight_color)
        self.edge_color_edit.setText(view_model.edge_color)
        self.vertex_handle_spin.setValue(view_model.vertex_handle_size)
        self.path_hit_width_spin.setValue(view_model.path_hit_width)
        self.close_snap_spin.setValue(view_model.close_snap_radius)
        self.cursor_guides_enabled_checkbox.setChecked(
            view_model.cursor_guides_enabled
        )
        self.cursor_hints_enabled_checkbox.setChecked(
            view_model.cursor_hints_enabled
        )
        cursor_mode_index = self.cursor_guides_cursor_mode_combo.findData(
            view_model.cursor_guides_cursor_mode
        )
        if cursor_mode_index < 0:
            raise ValueError(
                "Unsupported canvas cursor mode: "
                f"{view_model.cursor_guides_cursor_mode!r}"
            )
        self.cursor_guides_cursor_mode_combo.setCurrentIndex(cursor_mode_index)
        self.cursor_guides_horizontal_checkbox.setChecked(
            view_model.cursor_guides_horizontal
        )
        self.cursor_guides_vertical_checkbox.setChecked(
            view_model.cursor_guides_vertical
        )
        self.cursor_guides_color_edit.setText(view_model.cursor_guides_color)
        self.cursor_guides_width_spin.setValue(view_model.cursor_guides_width)
        self.cursor_guides_opacity_slider.setValue(
            view_model.cursor_guides_opacity_percent
        )
        self.cursor_guides_opacity_value_label.setText(
            f"{int(view_model.cursor_guides_opacity_percent)}%"
        )
        self.cursor_guides_dashed_checkbox.setChecked(
            view_model.cursor_guides_dashed
        )
        self._sync_cursor_guides_controls_enabled()
        self.auto_pan_enabled_checkbox.setChecked(view_model.auto_pan_enabled)
        self.auto_pan_speed_slider.setValue(view_model.auto_pan_speed_percent)
        self.auto_pan_speed_value_label.setText(
            f"{int(view_model.auto_pan_speed_percent)}%"
        )
        self._sync_auto_pan_speed_enabled()

    def _on_settings_changed(self):
        """Handler for settings changes"""
        self.settings_changed.emit(self._current_view_model().to_settings_dict())

    def retranslate_ui(self):
        """Updates the interface translations"""
        # One look for every color picker of the page: the palette glyph with
        # a tooltip naming the color, instead of one icon among "Select" texts.
        for button, label in (
            (self.default_color_btn, self.tr("Выбрать цвет обычной рамки")),
            (self.selected_color_btn, self.tr("Выбрать цвет рамки выбранного")),
            (self.highlight_color_btn, self.tr("Выбрать цвет пунктирной рамки")),
            (self.edge_color_btn, self.tr("Выбрать цвет ребра")),
            (self.cursor_guides_color_btn, self.tr("Выбрать цвет направляющих")),
        ):
            set_compact_icon(button, label, glyph="palette")
        # Update the group texts
        self.microphone_group.setTitle(self.tr("Голосовая аннотация"))
        self.size_group.setTitle(self.tr("Минимальные размеры выделения"))
        self.darkening_group.setTitle(self.tr("Затемнение фона"))
        self.style_group.setTitle(self.tr("Стиль выделения"))
        self.reveal_on_hover_checkbox.setText(self.tr("Убирать затемнение при наведении"))
        self.reveal_on_hover_checkbox.setToolTip(self.tr(
            "Показывать исходную яркость и контраст внутри области под курсором, "
            "включая вложенные области. Контуры и подписи остаются видимыми."
        ))
        self.geometry_group.setTitle(self.tr("Геометрия"))
        self.cursor_hints_group.setTitle(self.tr("Подсказки на холсте"))
        self.cursor_hints_enabled_checkbox.setText(
            self.tr("Подсказки у курсора")
        )
        self.cursor_hints_enabled_checkbox.setToolTip(
            self.tr(
                "Показывать краткие подсказки рядом с указателем при работе на холсте. "
                "Обычные подсказки интерфейса этим параметром не отключаются."
            )
        )
        self.cursor_guides_group.setTitle(self.tr("Направляющие курсора"))
        # Update the labels
        self.voice_annotation_autostart_checkbox.setText(
            self.tr(
                "Показывать голосовую аннотацию автоматически после действий на холсте"
            )
        )
        self.voice_annotation_autostart_checkbox.setToolTip(
            self.tr(
                "Ручной запуск голосовой аннотации останется доступен через кнопку и горячую клавишу."
            )
        )
        self.microphone_prewarm_label.setText(
            self.tr("Доступ к микрофону:")
        )
        self.microphone_prewarm_combo.setItemText(
            self.microphone_prewarm_combo.findData(MICROPHONE_PREWARM_DISABLED),
            self.tr("Только во время голосовой сессии"),
        )
        self._update_microphone_prewarm_hint()
        self.width_label.setText(self.tr("Минимальный размер (W×H):"))
        self.darkening_label.setText(self.tr("Степень затемнения:"))
        self.darkening_info.setText(
            self.tr("0 % — без затемнения, 100 % — полностью тёмный фон")
        )
        self.default_width_label.setText(self.tr("Толщина обычной рамки:"))
        self.selected_width_label.setText(self.tr("Толщина рамки выбранного:"))
        self.highlight_width_label.setText(self.tr("Толщина пунктирной рамки:"))
        self.edge_width_label.setText(self.tr("Толщина ребра:"))
        self.dash_len_label.setText(self.tr("Коэф. длины штриха:"))
        self.dash_gap_label.setText(self.tr("Коэф. промежутка:"))
        self.default_color_label.setText(self.tr("Цвет обычной рамки:"))
        self.selected_color_label.setText(self.tr("Цвет рамки выбранного:"))
        self.highlight_color_label.setText(self.tr("Цвет пунктирной рамки:"))
        self.edge_color_label.setText(self.tr("Цвет ребра:"))
        self.vertex_handle_label.setText(self.tr("Размер ручек вершин (px):"))
        self.path_hit_width_label.setText(self.tr("Ширина зоны попадания по контуру (px):"))
        self.auto_pan_enabled_checkbox.setText(
            self.tr("Автоперемещение у края при выделении")
        )
        self.auto_pan_speed_label.setText(self.tr("Скорость автоперемещения:"))
        self.cursor_guides_enabled_checkbox.setText(
            self.tr("Показывать направляющие при создании выделения")
        )
        self.cursor_guides_cursor_mode_label.setText(
            self.tr("Курсор на холсте:")
        )
        self.cursor_guides_cursor_mode_combo.setItemText(
            self.cursor_guides_cursor_mode_combo.findData(
                CURSOR_GUIDES_CURSOR_MODE_SYSTEM
            ),
            self.tr("Системный (рекомендуется)"),
        )
        self.cursor_guides_cursor_mode_combo.setItemText(
            self.cursor_guides_cursor_mode_combo.findData(
                CURSOR_GUIDES_CURSOR_MODE_COUPLED
            ),
            self.tr("Связанный с направляющими"),
        )
        self.cursor_guides_horizontal_checkbox.setText(
            self.tr("Горизонтальная линия")
        )
        self.cursor_guides_vertical_checkbox.setText(
            self.tr("Вертикальная линия")
        )
        self.cursor_guides_color_label.setText(self.tr("Цвет:"))
        self.cursor_guides_width_label.setText(self.tr("Толщина (px):"))
        self.cursor_guides_opacity_label.setText(self.tr("Непрозрачность:"))
        self.cursor_guides_dashed_checkbox.setText(self.tr("Пунктирные линии"))
        self.min_width_spin.setToolTip(self.tr("Минимальная ширина выделения"))
        self.min_height_spin.setToolTip(self.tr("Минимальная высота выделения"))
        self.link_sizes_btn.setToolTip(self.tr("Связать/развязать ширину и высоту"))
        self.darkening_slider.setToolTip(self.tr("Процент затемнения фона"))
        self.fixed_thickness_checkbox.setToolTip(
            self.tr("Не масштабировать толщину рамки")
        )
        self.default_width_spin.setToolTip(self.tr("Толщина обычной рамки"))
        self.selected_width_spin.setToolTip(self.tr("Толщина рамки выбранного"))
        self.highlight_width_spin.setToolTip(self.tr("Толщина пунктирной рамки"))
        self.edge_width_spin.setToolTip(self.tr("Толщина ребра"))
        self.dash_len_spin.setToolTip(self.tr("Длина штриха (коэффициент)"))
        self.dash_gap_spin.setToolTip(
            self.tr("Промежуток между штрихами (коэффициент)")
        )
        self.default_color_edit.setToolTip(self.tr("HEX цвет обычной рамки"))
        self.selected_color_edit.setToolTip(self.tr("HEX цвет рамки выбранного"))
        self.highlight_color_edit.setToolTip(self.tr("HEX цвет пунктирной рамки"))
        self.edge_color_edit.setToolTip(self.tr("HEX цвет ребра"))
        self.vertex_handle_spin.setToolTip(self.tr("Размер ручек вершин"))
        self.path_hit_width_spin.setToolTip(self.tr("Ширина зоны, в которой щелчок попадает в контур"))
        self.close_snap_spin.setToolTip(self.tr("Радиус замыкания"))
        self.auto_pan_enabled_checkbox.setToolTip(
            self.tr(
                "Автоматически сдвигать изображение, когда активное выделение "
                "подведено к краю видимой области"
            )
        )
        self.auto_pan_speed_slider.setToolTip(
            self.tr("Скорость сдвига изображения при автоперемещении")
        )
        self.cursor_guides_enabled_checkbox.setToolTip(
            self.tr(
                "Показывать горизонтальную и вертикальную направляющие через "
                "курсор в режимах создания элементов, областей и признаков"
            )
        )
        self.cursor_guides_cursor_mode_combo.setToolTip(
            self.tr(
                "Системный режим сохраняет нативный курсор без дополнительной "
                "задержки. Связанный режим рисует курсор и направляющие одним "
                "слоем: они совпадают между собой, но программный курсор может "
                "запаздывать."
            )
        )
        self.cursor_guides_color_edit.setToolTip(
            self.tr("HEX-цвет направляющих")
        )
        self.cursor_guides_width_spin.setToolTip(
            self.tr("Толщина направляющих в пикселах экрана")
        )
        self.cursor_guides_opacity_slider.setToolTip(
            self.tr("Непрозрачность направляющих")
        )
        self._update_link_btn_text()

    def _apply_layout_standards(self):
        if isinstance(self.layout(), QVBoxLayout):
            self.layout().setContentsMargins(12, 12, 12, 12)
            self.layout().setSpacing(8)
        for grp in (
            self.microphone_group,
            self.size_group,
            self.darkening_group,
            self.style_group,
            self.geometry_group,
            self.cursor_guides_group,
        ):
            lay = grp.layout()
            if lay:
                lay.setContentsMargins(8, 8, 8, 8)
                lay.setSpacing(8)

        for edit in (
            self.default_color_edit,
            self.selected_color_edit,
            self.highlight_color_edit,
            self.edge_color_edit,
        ):
            edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.darkening_slider.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.auto_pan_speed_slider.setSizePolicy(
            QSizePolicy.Expanding,
            QSizePolicy.Fixed,
        )
        self.cursor_guides_opacity_slider.setSizePolicy(
            QSizePolicy.Expanding,
            QSizePolicy.Fixed,
        )
        self.cursor_guides_cursor_mode_combo.setSizePolicy(
            QSizePolicy.Expanding,
            QSizePolicy.Fixed,
        )

    def get_settings(self) -> dict:
        """Getting the current tab settings"""
        return self._current_view_model().to_settings_dict()

    def _current_view_model(self) -> SelectionSettingsViewModel:
        return SelectionSettingsViewModel(
            cursor_hints_enabled=(
                self.cursor_hints_enabled_checkbox.isChecked()
            ),
            voice_annotation_autostart_enabled=(
                self.voice_annotation_autostart_checkbox.isChecked()
            ),
            voice_microphone_prewarm_mode=str(
                self.microphone_prewarm_combo.currentData()
                or MICROPHONE_PREWARM_DISABLED
            ),
            min_width=self.min_width_spin.value(),
            min_height=self.min_height_spin.value(),
            link_min_sizes=self.link_sizes_btn.isChecked(),
            darkening_factor=self._numeric_draft_value("darkening_factor"),
            fixed_thickness=self.fixed_thickness_checkbox.isChecked(),
            reveal_on_hover=self.reveal_on_hover_checkbox.isChecked(),
            default_width=self._numeric_draft_value("default_width"),
            selected_width=self._numeric_draft_value("selected_width"),
            highlight_width=self._numeric_draft_value("highlight_width"),
            edge_width=self._numeric_draft_value("edge_width"),
            dash_len_ratio=self._numeric_draft_value("dash_len_ratio"),
            dash_gap_ratio=self._numeric_draft_value("dash_gap_ratio"),
            default_color=self.default_color_edit.text() or "#000000",
            selected_color=self.selected_color_edit.text() or "#FF0000",
            highlight_color=self.highlight_color_edit.text() or "#00FF00",
            edge_color=self.edge_color_edit.text() or "#FFD700",
            vertex_handle_size=self.vertex_handle_spin.value(),
            path_hit_width=self._numeric_draft_value("path_hit_width"),
            close_snap_radius=self._numeric_draft_value("close_snap_radius"),
            cursor_guides_enabled=(
                self.cursor_guides_enabled_checkbox.isChecked()
            ),
            cursor_guides_cursor_mode=str(
                self.cursor_guides_cursor_mode_combo.currentData()
            ),
            cursor_guides_horizontal=(
                self.cursor_guides_horizontal_checkbox.isChecked()
            ),
            cursor_guides_vertical=(
                self.cursor_guides_vertical_checkbox.isChecked()
            ),
            cursor_guides_color=(
                self.cursor_guides_color_edit.text() or "#00C2FF"
            ),
            cursor_guides_width=self._numeric_draft_value("cursor_guides_width"),
            cursor_guides_opacity_percent=(
                self.cursor_guides_opacity_slider.value()
            ),
            cursor_guides_dashed=self.cursor_guides_dashed_checkbox.isChecked(),
            auto_pan_enabled=self.auto_pan_enabled_checkbox.isChecked(),
            auto_pan_speed_percent=self.auto_pan_speed_slider.value(),
        )

    def _numeric_draft_value(self, field: str) -> float:
        value = getattr(self, _PRECISE_NUMERIC_FIELDS[field]).value()
        baseline = getattr(self, "_numeric_draft_baseline", {}).get(field)
        if baseline is not None and value == baseline[1]:
            return baseline[0]
        if baseline is not None:
            self._numeric_draft_baseline.pop(field)
        return value / 100.0 if field == "darkening_factor" else value
