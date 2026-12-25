from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import Qt, Signal

from gui.base_tab import BaseTab
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.pipeline.method_graph_ui.persistence import (
    MethodFlowModuleSettings,
    load_method_flow_module_settings,
    save_method_flow_module_settings,
)
from ui_common.scroll_area import install_scroll_area_content_guard


class PipelineMethodFlowSettingsTab(BaseTab):
    settings_changed = Signal()

    def __init__(self, settings_manager, parent=None):
        super().__init__(parent, settings_manager=settings_manager)
        self.settings_manager = settings_manager
        self._panel_proxy = SimpleNamespace(mw=SimpleNamespace(settings_manager=settings_manager))
        self._building = False
        self._section_headings = []
        self._form_labels = {}
        self._setup_ui()
        self.load_settings()
        self._connect_signals()

    def _setup_ui(self) -> None:
        self.layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.layout.addWidget(scroll)

        content = QWidget(scroll)
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(12, 12, 12, 12)
        self.content_layout.setSpacing(8)

        self.intro_label = QLabel(
            self.tr(
                "Настройки редактора графа обработки. "
                "Они управляют холстом графа, рабочей областью и защитой обязательных узлов."
            ),
            content,
        )
        self.intro_label.setWordWrap(True)
        self.content_layout.addWidget(self.intro_label)

        self.workspace_width_spin = QSpinBox(content)
        self.workspace_width_spin.setRange(640, 960)
        self.workspace_width_spin.setSingleStep(20)
        self.workspace_width_spin.setToolTip(self.tr("Ширина рабочей области канвы графа (640–960 px)"))

        self.workspace_height_spin = QSpinBox(content)
        self.workspace_height_spin.setRange(360, 540)
        self.workspace_height_spin.setSingleStep(20)
        self.workspace_height_spin.setToolTip(self.tr("Высота рабочей области канвы графа (360–540 px)"))

        self.snap_to_grid_chk = QCheckBox(self.tr("Привязывать узлы к сетке"), content)

        self.grid_size_spin = QSpinBox(content)
        self.grid_size_spin.setRange(8, 80)
        self.grid_size_spin.setSingleStep(2)
        self.grid_size_spin.setToolTip(self.tr("Шаг сетки привязки узлов (8–80 px)"))

        self.show_minimap_chk = QCheckBox(self.tr("Показывать миникарту"), content)

        self.minimap_width_spin = QSpinBox(content)
        self.minimap_width_spin.setRange(160, 360)
        self.minimap_width_spin.setSingleStep(10)
        self.minimap_width_spin.setToolTip(self.tr("Ширина виджета миникарты (160–360 px)"))

        self.minimap_height_spin = QSpinBox(content)
        self.minimap_height_spin.setRange(100, 260)
        self.minimap_height_spin.setSingleStep(10)
        self.minimap_height_spin.setToolTip(self.tr("Высота виджета миникарты (100–260 px)"))

        self.show_edge_labels_chk = QCheckBox(self.tr("Показывать подписи соединений"), content)
        self.show_runtime_badges_chk = QCheckBox(self.tr("Показывать состояние выполнения"), content)
        self.show_validation_badges_chk = QCheckBox(self.tr("Показывать результаты проверки схемы"), content)

        self.auto_layout_h_spacing_spin = QSpinBox(content)
        self.auto_layout_h_spacing_spin.setRange(180, 520)
        self.auto_layout_h_spacing_spin.setSingleStep(20)
        self.auto_layout_h_spacing_spin.setToolTip(self.tr("Горизонтальное расстояние между узлами при автораскладке (180–520 px)"))

        self.auto_layout_v_spacing_spin = QSpinBox(content)
        self.auto_layout_v_spacing_spin.setRange(120, 360)
        self.auto_layout_v_spacing_spin.setSingleStep(20)
        self.auto_layout_v_spacing_spin.setToolTip(self.tr("Вертикальное расстояние между узлами при автораскладке (120–360 px)"))

        self.protect_required_nodes_chk = QCheckBox(
            self.tr("Защищать обязательные узлы входа изображения и выхода результата"),
            content,
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Рабочая область"),
                [
                    (self.tr("Ширина"), self.workspace_width_spin),
                    (self.tr("Высота"), self.workspace_height_spin),
                ],
            )
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Сетка"),
                [
                    (None, self.snap_to_grid_chk),
                    (self.tr("Размер сетки"), self.grid_size_spin),
                ],
            )
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Миникарта"),
                [
                    (None, self.show_minimap_chk),
                    (self.tr("Ширина миникарты"), self.minimap_width_spin),
                    (self.tr("Высота миникарты"), self.minimap_height_spin),
                ],
            )
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Отображение"),
                [
                    (None, self.show_edge_labels_chk),
                    (None, self.show_runtime_badges_chk),
                    (None, self.show_validation_badges_chk),
                ],
            )
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Автораскладка"),
                [
                    (self.tr("Горизонтальный интервал"), self.auto_layout_h_spacing_spin),
                    (self.tr("Вертикальный интервал"), self.auto_layout_v_spacing_spin),
                ],
            )
        )
        self.required_group = QGroupBox(self.tr("Обязательные узлы"), content)
        required_layout = QVBoxLayout(self.required_group)
        required_layout.setContentsMargins(8, 8, 8, 8)
        required_layout.setSpacing(6)
        required_layout.addWidget(self.protect_required_nodes_chk)
        self.required_hint_label = QLabel(
            self.tr(
                "Когда защита включена, узлы входа изображения и выхода результата автоматически добавляются в граф, "
                "остаются включёнными и не удаляются."
            ),
            self.required_group,
        )
        self.required_hint_label.setWordWrap(True)
        required_layout.addWidget(self.required_hint_label)
        self.content_layout.addWidget(self.required_group)

        self.footer_label = QLabel(
            self.tr(
                "Эти параметры сохраняются глобально и используются при открытии редактора графа обработки."
            ),
            content,
        )
        self.footer_label.setWordWrap(True)
        self.content_layout.addWidget(self.footer_label)
        self.content_layout.addStretch(1)

        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)

    def retranslate_ui(self) -> None:
        if not hasattr(self, "footer_label"):
            return
        self.intro_label.setText(self.tr(
            "Настройки редактора графа обработки. "
            "Они управляют холстом графа, рабочей областью и защитой обязательных узлов."
        ))
        self.footer_label.setText(self.tr(
            "Эти параметры сохраняются глобально и используются при открытии редактора графа обработки."
        ))
        self.required_group.setTitle(self.tr("Обязательные узлы"))
        self.required_hint_label.setText(self.tr(
            "Когда защита включена, узлы входа изображения и выхода результата автоматически добавляются в граф, "
            "остаются включёнными и не удаляются."
        ))
        self.protect_required_nodes_chk.setText(self.tr(
            "Защищать обязательные узлы входа изображения и выхода результата"
        ))
        self.snap_to_grid_chk.setText(self.tr("Привязывать узлы к сетке"))
        self.show_minimap_chk.setText(self.tr("Показывать миникарту"))
        self.show_edge_labels_chk.setText(self.tr("Показывать подписи соединений"))
        self.show_runtime_badges_chk.setText(self.tr("Показывать состояние выполнения"))
        self.show_validation_badges_chk.setText(self.tr("Показывать результаты проверки схемы"))
        for heading, title in zip(self._section_headings, (
            self.tr("Рабочая область"), self.tr("Сетка"), self.tr("Миникарта"),
            self.tr("Отображение"), self.tr("Автораскладка"),
        )):
            heading.setTitle(title)
        for widget, label in (
            (self.workspace_width_spin, self.tr("Ширина")),
            (self.workspace_height_spin, self.tr("Высота")),
            (self.grid_size_spin, self.tr("Размер сетки")),
            (self.minimap_width_spin, self.tr("Ширина миникарты")),
            (self.minimap_height_spin, self.tr("Высота миникарты")),
            (self.auto_layout_h_spacing_spin, self.tr("Горизонтальный интервал")),
            (self.auto_layout_v_spacing_spin, self.tr("Вертикальный интервал")),
        ):
            self._form_labels[widget].setText(label)
        self.workspace_width_spin.setToolTip(self.tr("Ширина рабочей области канвы графа (640–960 px)"))
        self.workspace_height_spin.setToolTip(self.tr("Высота рабочей области канвы графа (360–540 px)"))
        self.grid_size_spin.setToolTip(self.tr("Шаг сетки привязки узлов (8–80 px)"))
        self.minimap_width_spin.setToolTip(self.tr("Ширина виджета миникарты (160–360 px)"))
        self.minimap_height_spin.setToolTip(self.tr("Высота виджета миникарты (100–260 px)"))
        self.auto_layout_h_spacing_spin.setToolTip(self.tr("Горизонтальное расстояние между узлами при автораскладке (180–520 px)"))
        self.auto_layout_v_spacing_spin.setToolTip(self.tr("Вертикальное расстояние между узлами при автораскладке (120–360 px)"))

    def _build_section(self, title: str, rows: list[tuple[str | None, QWidget]]) -> QWidget:
        # The same group box as "Required nodes" below. A checkbox row has
        # no caption: its own text says what it does, a second caption only
        # repeated it ("Grid snapping" + "Snap nodes to grid").
        box = QGroupBox(title, self)
        self._section_headings.append(box)
        form = QFormLayout(box)
        form.setSpacing(6)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for label, widget in rows:
            if label is None:
                form.addRow(widget)
                continue
            form.addRow(label, widget)
            self._form_labels[widget] = form.labelForField(widget)
        return box

    def _connect_signals(self) -> None:
        for widget in (
            self.workspace_width_spin,
            self.workspace_height_spin,
            self.grid_size_spin,
            self.minimap_width_spin,
            self.minimap_height_spin,
            self.auto_layout_h_spacing_spin,
            self.auto_layout_v_spacing_spin,
        ):
            widget.valueChanged.connect(self._save_settings)
        for widget in (
            self.snap_to_grid_chk,
            self.show_minimap_chk,
            self.show_edge_labels_chk,
            self.show_runtime_badges_chk,
            self.show_validation_badges_chk,
            self.protect_required_nodes_chk,
        ):
            widget.toggled.connect(self._save_settings)
        self.snap_to_grid_chk.toggled.connect(self._sync_enabled_state)
        self.show_minimap_chk.toggled.connect(self._sync_enabled_state)

    def load_settings(self) -> None:
        self._building = True
        try:
            settings = load_method_flow_module_settings(self._panel_proxy)
            self._apply_settings(settings)
            self._sync_enabled_state()
        finally:
            self._building = False

    def _apply_settings(self, settings: MethodFlowModuleSettings) -> None:
        self.workspace_width_spin.setValue(int(settings.workspace_width))
        self.workspace_height_spin.setValue(int(settings.workspace_height))
        self.snap_to_grid_chk.setChecked(bool(settings.snap_to_grid))
        self.grid_size_spin.setValue(int(settings.grid_size))
        self.show_minimap_chk.setChecked(bool(settings.show_minimap))
        self.minimap_width_spin.setValue(int(settings.minimap_width))
        self.minimap_height_spin.setValue(int(settings.minimap_height))
        self.show_edge_labels_chk.setChecked(bool(settings.show_edge_labels))
        self.show_runtime_badges_chk.setChecked(bool(settings.show_runtime_badges))
        self.show_validation_badges_chk.setChecked(bool(settings.show_validation_badges))
        self.auto_layout_h_spacing_spin.setValue(int(settings.auto_layout_horizontal_spacing))
        self.auto_layout_v_spacing_spin.setValue(int(settings.auto_layout_vertical_spacing))
        self.protect_required_nodes_chk.setChecked(bool(getattr(settings, "protect_required_nodes", True)))

    def _sync_enabled_state(self) -> None:
        self.grid_size_spin.setEnabled(bool(self.snap_to_grid_chk.isChecked()))
        minimap_enabled = bool(self.show_minimap_chk.isChecked())
        self.minimap_width_spin.setEnabled(minimap_enabled)
        self.minimap_height_spin.setEnabled(minimap_enabled)

    def _save_settings(self, *args) -> None:
        if self._building or self.settings_manager is None:
            return
        save_method_flow_module_settings(
            self._panel_proxy,
            workspace_width=int(self.workspace_width_spin.value()),
            workspace_height=int(self.workspace_height_spin.value()),
            snap_to_grid=bool(self.snap_to_grid_chk.isChecked()),
            grid_size=int(self.grid_size_spin.value()),
            show_minimap=bool(self.show_minimap_chk.isChecked()),
            minimap_width=int(self.minimap_width_spin.value()),
            minimap_height=int(self.minimap_height_spin.value()),
            show_edge_labels=bool(self.show_edge_labels_chk.isChecked()),
            show_runtime_badges=bool(self.show_runtime_badges_chk.isChecked()),
            show_validation_badges=bool(self.show_validation_badges_chk.isChecked()),
            auto_layout_horizontal_spacing=int(self.auto_layout_h_spacing_spin.value()),
            auto_layout_vertical_spacing=int(self.auto_layout_v_spacing_spin.value()),
            protect_required_nodes=bool(self.protect_required_nodes_chk.isChecked()),
        )
        self.settings_changed.emit()
