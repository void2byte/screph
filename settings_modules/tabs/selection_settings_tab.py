"""
Модуль с виджетом настроек выделения элементов.
"""

import logging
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
    QToolButton,
    QSizePolicy,
    QFormLayout,
    QWidget,
    QScrollArea,
)
from PySide6.QtGui import QColor

from settings_modules.tabs.base_settings_tab import BaseSettingsTab

logger = logging.getLogger(__name__)


class SelectionSettingsTab(BaseSettingsTab):
    """Вкладка настроек выделения элементов"""

    def __init__(self, settings_manager, parent=None):
        """
        Инициализация вкладки настроек выделения элементов

        Args:
            settings_manager: Менеджер настроек
            parent: Родительский виджет
        """
        super().__init__(settings_manager, parent)
        self._init_ui()
        self._load_settings()

    def _init_ui(self):
        """Инициализация интерфейса"""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        main_layout.addWidget(scroll)

        content = QWidget()
        scroll.setWidget(content)

        layout = QVBoxLayout(content)

        self.start_group = QGroupBox(self.tr("Запуск"))
        start_layout = QFormLayout()
        start_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.start_group.setLayout(start_layout)

        self.auto_start_screen_selectors_checkbox = QCheckBox(
            self.tr("Запускать Screen selectors")
        )
        start_layout.addRow(self.auto_start_screen_selectors_checkbox)

        layout.addWidget(self.start_group)

        # Группа настроек минимальных размеров выделения
        self.size_group = QGroupBox(self.tr("Минимальные размеры выделения"))
        size_layout = QFormLayout()
        size_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.size_group.setLayout(size_layout)

        # Настройка минимальных размеров (W×H) с возможностью связки
        self.width_label = QLabel(self.tr("Минимальный размер (W×H):"))
        self.min_width_spin = QSpinBox()
        self.min_width_spin.setRange(1, 100)
        self.min_width_spin.setSingleStep(1)
        self.link_sizes_btn = QToolButton()
        self.link_sizes_btn.setCheckable(True)
        self.link_sizes_btn.setChecked(True)
        self._update_link_btn_text()
        self.dim_mult_label = QLabel("×")
        self.min_height_spin = QSpinBox()
        self.min_height_spin.setRange(1, 100)
        self.min_height_spin.setSingleStep(1)
        width_field = QWidget()
        _width_layout = QHBoxLayout(width_field)
        _width_layout.setContentsMargins(0, 0, 0, 0)
        _width_layout.setSpacing(8)
        _width_layout.addWidget(self.min_width_spin)
        _width_layout.addWidget(self.link_sizes_btn)
        _width_layout.addWidget(self.dim_mult_label)
        _width_layout.addWidget(self.min_height_spin)
        size_layout.addRow(self.width_label, width_field)

        layout.addWidget(self.size_group)

        # Группа настроек затемнения фона
        self.darkening_group = QGroupBox(self.tr("Затемнение фона"))
        darkening_layout = QFormLayout()
        darkening_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.darkening_group.setLayout(darkening_layout)

        # Настройка коэффициента затемнения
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
            self.tr("0% - без затемнения, 100% - полностью темный")
        )
        self.darkening_info.setStyleSheet("color: palette(midlight);")
        darkening_layout.addRow(self.darkening_info)

        layout.addWidget(self.darkening_group)

        # Группа стиля выделения
        self.style_group = QGroupBox(self.tr("Стиль выделения"))
        style_layout = QFormLayout()
        style_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.style_group.setLayout(style_layout)

        self.fixed_thickness_checkbox = QCheckBox(
            self.tr("Фиксированная толщина (в пикселах экрана)")
        )
        style_layout.addRow(self.fixed_thickness_checkbox)

        # Толщины рамок
        self.default_width_label = QLabel(self.tr("Толщина обычной рамки:"))
        self.default_width_spin = QDoubleSpinBox()
        self.default_width_spin.setRange(0.5, 10.0)
        self.default_width_spin.setSingleStep(0.1)
        style_layout.addRow(self.default_width_label, self.default_width_spin)

        self.selected_width_label = QLabel(self.tr("Толщина рамки выбранного:"))
        self.selected_width_spin = QDoubleSpinBox()
        self.selected_width_spin.setRange(0.5, 10.0)
        self.selected_width_spin.setSingleStep(0.1)
        style_layout.addRow(self.selected_width_label, self.selected_width_spin)

        self.highlight_width_label = QLabel(self.tr("Толщина пунктирной рамки:"))
        self.highlight_width_spin = QDoubleSpinBox()
        self.highlight_width_spin.setRange(0.5, 10.0)
        self.highlight_width_spin.setSingleStep(0.1)
        style_layout.addRow(self.highlight_width_label, self.highlight_width_spin)

        self.edge_width_label = QLabel(self.tr("Толщина ребра:"))
        self.edge_width_spin = QDoubleSpinBox()
        self.edge_width_spin.setRange(0.5, 10.0)
        self.edge_width_spin.setSingleStep(0.1)
        style_layout.addRow(self.edge_width_label, self.edge_width_spin)

        # Пунктирные коэффициенты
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

        # Цвета (hex), упрощённо
        self.default_color_label = QLabel(self.tr("Цвет обычной рамки:"))
        self.default_color_edit = QLineEdit()
        self.default_color_btn = QPushButton(self.tr("Выбрать"))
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

        # Группа настроек геометрии
        self.geometry_group = QGroupBox(self.tr("Геометрия"))
        geometry_layout = QFormLayout()
        geometry_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.geometry_group.setLayout(geometry_layout)

        # Размер ручек вершин
        self.vertex_handle_label = QLabel(self.tr("Размер ручек вершин (px):"))
        self.vertex_handle_spin = QSpinBox()
        self.vertex_handle_spin.setRange(4, 32)
        self.vertex_handle_spin.setSingleStep(1)
        geometry_layout.addRow(self.vertex_handle_label, self.vertex_handle_spin)

        # Ширина хит-теста пути
        self.path_hit_width_label = QLabel(self.tr("Ширина хит-теста пути (px):"))
        self.path_hit_width_spin = QDoubleSpinBox()
        self.path_hit_width_spin.setRange(1.0, 20.0)
        self.path_hit_width_spin.setSingleStep(0.5)
        geometry_layout.addRow(self.path_hit_width_label, self.path_hit_width_spin)

        # Толеранс упрощения пути
        self.path_simplify_label = QLabel(self.tr("Упрощение пути (толеранс, px):"))
        self.path_simplify_spin = QDoubleSpinBox()
        self.path_simplify_spin.setRange(0.0, 50.0)
        self.path_simplify_spin.setSingleStep(0.5)
        geometry_layout.addRow(self.path_simplify_label, self.path_simplify_spin)

        # Радиус примагничивания к начальной точке
        self.close_snap_label = QLabel(self.tr("Радиус примагничивания (px):"))
        self.close_snap_spin = QDoubleSpinBox()
        self.close_snap_spin.setRange(0.0, 50.0)
        self.close_snap_spin.setSingleStep(0.5)
        geometry_layout.addRow(self.close_snap_label, self.close_snap_spin)

        # Автозамыкание полигона
        self.close_polygon_checkbox = QCheckBox(self.tr("Автозамыкать полигон"))
        geometry_layout.addRow(self.close_polygon_checkbox)

        # Автоматическое назначение родителя
        self.auto_assign_parent_checkbox = QCheckBox(
            self.tr("Авто-назначение родителя при вложенности")
        )
        geometry_layout.addRow(self.auto_assign_parent_checkbox)

        # Всегда замыкать лассo
        self.always_close_lasso_checkbox = QCheckBox(self.tr("Всегда замыкать лассo"))
        self.always_close_lasso_checkbox.setChecked(True)
        geometry_layout.addRow(self.always_close_lasso_checkbox)
        layout.addWidget(self.geometry_group)
        layout.addStretch()

        # Подключаем сигналы
        self.min_width_spin.valueChanged.connect(self._sync_min_sizes_from_width)
        self.min_height_spin.valueChanged.connect(self._sync_min_sizes_from_height)
        self.link_sizes_btn.toggled.connect(self._on_link_toggled)
        self.min_width_spin.valueChanged.connect(self._on_settings_changed)
        self.min_height_spin.valueChanged.connect(self._on_settings_changed)
        self.darkening_slider.valueChanged.connect(self._on_settings_changed)
        self.auto_start_screen_selectors_checkbox.stateChanged.connect(
            self._on_settings_changed
        )
        self.fixed_thickness_checkbox.stateChanged.connect(self._on_settings_changed)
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
        # Геометрия: сигналы
        self.vertex_handle_spin.valueChanged.connect(self._on_settings_changed)
        self.path_hit_width_spin.valueChanged.connect(self._on_settings_changed)
        self.path_simplify_spin.valueChanged.connect(self._on_settings_changed)
        self.close_snap_spin.valueChanged.connect(self._on_settings_changed)
        self.close_polygon_checkbox.stateChanged.connect(self._on_settings_changed)
        self.auto_assign_parent_checkbox.stateChanged.connect(self._on_settings_changed)
        self.always_close_lasso_checkbox.stateChanged.connect(self._on_settings_changed)

        self.retranslate_ui()
        self._apply_layout_standards()

    def _update_link_btn_text(self):
        if self.link_sizes_btn.isChecked():
            self.link_sizes_btn.setText("🔗")
            self.link_sizes_btn.setToolTip(self.tr("Связать ширину и высоту"))
        else:
            self.link_sizes_btn.setText("🔓")
            self.link_sizes_btn.setToolTip(self.tr("Развязать ширину и высоту"))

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

    def _load_settings(self):
        """Загрузка настроек"""
        self.auto_start_screen_selectors_checkbox.setChecked(
            bool(
                self.settings_manager.get_setting(
                    "selection.auto_start_screen_selectors",
                    True,
                    expected_type=bool,
                )
            )
        )
        self.min_width_spin.setValue(
            self.settings_manager.get_setting("selection.min_width", 1)
        )
        self.min_height_spin.setValue(
            self.settings_manager.get_setting("selection.min_height", 1)
        )
        # Состояние связки размеров
        link_state = bool(
            self.settings_manager.get_setting(
                "selection.link_min_sizes", True, expected_type=bool
            )
        )
        self.link_sizes_btn.setChecked(link_state)
        self._update_link_btn_text()
        darkening_factor = self.settings_manager.get_setting(
            "selection.darkening_factor", 0.5
        )
        self.darkening_slider.setValue(int(darkening_factor * 100))
        # Стиль выделения
        self.fixed_thickness_checkbox.setChecked(
            bool(
                self.settings_manager.get_setting(
                    "selection.style.fixed_thickness", True, expected_type=bool
                )
            )
        )
        self.default_width_spin.setValue(
            float(
                self.settings_manager.get_setting(
                    "selection.style.default_width", 1.0, expected_type=float
                )
            )
        )
        self.selected_width_spin.setValue(
            float(
                self.settings_manager.get_setting(
                    "selection.style.selected_width", 2.0, expected_type=float
                )
            )
        )
        self.highlight_width_spin.setValue(
            float(
                self.settings_manager.get_setting(
                    "selection.style.highlight_width", 2.0, expected_type=float
                )
            )
        )
        self.edge_width_spin.setValue(
            float(
                self.settings_manager.get_setting(
                    "selection.style.edge_width", 1.5, expected_type=float
                )
            )
        )
        self.dash_len_spin.setValue(
            float(
                self.settings_manager.get_setting(
                    "selection.style.dash_len_ratio", 3.0, expected_type=float
                )
            )
        )
        self.dash_gap_spin.setValue(
            float(
                self.settings_manager.get_setting(
                    "selection.style.dash_gap_ratio", 2.0, expected_type=float
                )
            )
        )
        self.default_color_edit.setText(
            str(
                self.settings_manager.get_setting(
                    "selection.style.default_color", "#000000", expected_type=str
                )
            )
        )
        self.selected_color_edit.setText(
            str(
                self.settings_manager.get_setting(
                    "selection.style.selected_color", "#FF0000", expected_type=str
                )
            )
        )
        self.highlight_color_edit.setText(
            str(
                self.settings_manager.get_setting(
                    "selection.style.highlight_color", "#00FF00", expected_type=str
                )
            )
        )
        self.edge_color_edit.setText(
            str(
                self.settings_manager.get_setting(
                    "selection.style.edge_color", "#FFD700", expected_type=str
                )
            )
        )
        # Геометрия
        self.vertex_handle_spin.setValue(
            int(
                self.settings_manager.get_setting(
                    "selection.geometry.vertex_handle_size", 8, expected_type=int
                )
            )
        )
        self.path_hit_width_spin.setValue(
            float(
                self.settings_manager.get_setting(
                    "selection.geometry.path_hit_width", 3.0, expected_type=float
                )
            )
        )
        self.path_simplify_spin.setValue(
            float(
                self.settings_manager.get_setting(
                    "selection.geometry.path_simplify_tolerance",
                    2.0,
                    expected_type=float,
                )
            )
        )
        self.close_snap_spin.setValue(
            float(
                self.settings_manager.get_setting(
                    "selection.geometry.close_snap_radius", 12.0, expected_type=float
                )
            )
        )
        self.close_polygon_checkbox.setChecked(
            bool(
                self.settings_manager.get_setting(
                    "selection.geometry.close_polygon_default",
                    False,
                    expected_type=bool,
                )
            )
        )
        self.auto_assign_parent_checkbox.setChecked(
            bool(
                self.settings_manager.get_setting(
                    "selection.geometry.auto_assign_parent", False, expected_type=bool
                )
            )
        )
        self.always_close_lasso_checkbox.setChecked(
            bool(
                self.settings_manager.get_setting(
                    "selection.geometry.always_close_lasso", True, expected_type=bool
                )
            )
        )

    def _on_settings_changed(self):
        """Обработчик изменения настроек"""
        settings = {
            "selection": {
                "auto_start_screen_selectors": self.auto_start_screen_selectors_checkbox.isChecked(),
                "min_width": self.min_width_spin.value(),
                "min_height": self.min_height_spin.value(),
                "link_min_sizes": self.link_sizes_btn.isChecked(),
                "darkening_factor": self.darkening_slider.value() / 100.0,
                "style": {
                    "fixed_thickness": self.fixed_thickness_checkbox.isChecked(),
                    "default_width": self.default_width_spin.value(),
                    "selected_width": self.selected_width_spin.value(),
                    "highlight_width": self.highlight_width_spin.value(),
                    "edge_width": self.edge_width_spin.value(),
                    "dash_len_ratio": self.dash_len_spin.value(),
                    "dash_gap_ratio": self.dash_gap_spin.value(),
                    "default_color": self.default_color_edit.text() or "#000000",
                    "selected_color": self.selected_color_edit.text() or "#FF0000",
                    "highlight_color": self.highlight_color_edit.text() or "#00FF00",
                    "edge_color": self.edge_color_edit.text() or "#FFD700",
                },
                "geometry": {
                    "vertex_handle_size": self.vertex_handle_spin.value(),
                    "path_hit_width": self.path_hit_width_spin.value(),
                    "path_simplify_tolerance": self.path_simplify_spin.value(),
                    "close_snap_radius": self.close_snap_spin.value(),
                    "close_polygon_default": self.close_polygon_checkbox.isChecked(),
                    "auto_assign_parent": self.auto_assign_parent_checkbox.isChecked(),
                    "always_close_lasso": self.always_close_lasso_checkbox.isChecked(),
                },
            }
        }
        self.settings_changed.emit(settings)

    def retranslate_ui(self):
        """Обновляет переводы интерфейса"""
        # Обновляем тексты групп
        self.start_group.setTitle(self.tr("Запуск"))
        self.size_group.setTitle(self.tr("Минимальные размеры выделения"))
        self.darkening_group.setTitle(self.tr("Затемнение фона"))
        self.style_group.setTitle(self.tr("Стиль выделения"))
        self.geometry_group.setTitle(self.tr("Геометрия"))
        # Обновляем метки
        self.auto_start_screen_selectors_checkbox.setText(
            self.tr("Запускать Screen selectors")
        )
        self.width_label.setText(self.tr("Минимальный размер (W×H):"))
        self.darkening_label.setText(self.tr("Степень затемнения:"))
        self.darkening_info.setText(
            self.tr("0% - без затемнения, 100% - полностью темный")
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
        self.path_hit_width_label.setText(self.tr("Ширина хит-теста пути (px):"))
        self.close_polygon_checkbox.setText(self.tr("Автозамыкать полигон"))
        self.auto_assign_parent_checkbox.setText(
            self.tr("Авто-назначение родителя при вложенности")
        )
        self.always_close_lasso_checkbox.setText(self.tr("Всегда замыкать лассo"))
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
        self.path_hit_width_spin.setToolTip(self.tr("Ширина хит-теста пути"))
        self.path_simplify_spin.setToolTip(self.tr("Допуск упрощения пути"))
        self.close_snap_spin.setToolTip(self.tr("Радиус замыкания"))
        self.auto_start_screen_selectors_checkbox.setToolTip(
            self.tr("Запускать окно Screen selectors при старте программы")
        )
        self._update_link_btn_text()

    def _apply_layout_standards(self):
        if isinstance(self.layout(), QVBoxLayout):
            self.layout().setContentsMargins(12, 12, 12, 12)
            self.layout().setSpacing(8)
        for grp in (
            self.start_group,
            self.size_group,
            self.darkening_group,
            self.style_group,
            self.geometry_group,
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

    def get_settings(self) -> dict:
        """Получение текущих настроек вкладки"""
        return {
            "selection": {
                "auto_start_screen_selectors": self.auto_start_screen_selectors_checkbox.isChecked(),
                "min_width": self.min_width_spin.value(),
                "min_height": self.min_height_spin.value(),
                "link_min_sizes": self.link_sizes_btn.isChecked(),
                "darkening_factor": self.darkening_slider.value() / 100.0,
                "style": {
                    "fixed_thickness": self.fixed_thickness_checkbox.isChecked(),
                    "default_width": self.default_width_spin.value(),
                    "selected_width": self.selected_width_spin.value(),
                    "highlight_width": self.highlight_width_spin.value(),
                    "edge_width": self.edge_width_spin.value(),
                    "dash_len_ratio": self.dash_len_spin.value(),
                    "dash_gap_ratio": self.dash_gap_spin.value(),
                    "default_color": self.default_color_edit.text() or "#000000",
                    "selected_color": self.selected_color_edit.text() or "#FF0000",
                    "highlight_color": self.highlight_color_edit.text() or "#00FF00",
                    "edge_color": self.edge_color_edit.text() or "#FFD700",
                },
                "geometry": {
                    "vertex_handle_size": self.vertex_handle_spin.value(),
                    "path_hit_width": self.path_hit_width_spin.value(),
                    "path_simplify_tolerance": self.path_simplify_spin.value(),
                    "close_snap_radius": self.close_snap_spin.value(),
                    "close_polygon_default": self.close_polygon_checkbox.isChecked(),
                    "always_close_lasso": self.always_close_lasso_checkbox.isChecked(),
                },
            }
        }
