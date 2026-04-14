from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QFrame,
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


class PipelineMethodFlowSettingsTab(QWidget):
    settings_changed = Signal()

    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self._panel_proxy = SimpleNamespace(mw=SimpleNamespace(settings_manager=settings_manager))
        self._building = False
        self._setup_ui()
        self.load_settings()
        self._connect_signals()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        layout.addWidget(scroll)

        content = QWidget(scroll)
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(12, 12, 12, 12)
        self.content_layout.setSpacing(8)

        intro = QLabel(
            self.tr(
                "Настройки расширенного редактора CV method-flow. "
                "Они управляют канвой графа методов, рабочей областью и защитой обязательных нод."
            ),
            content,
        )
        intro.setWordWrap(True)
        self.content_layout.addWidget(intro)

        self.workspace_width_spin = QSpinBox(content)
        self.workspace_width_spin.setRange(640, 960)
        self.workspace_width_spin.setSingleStep(20)

        self.workspace_height_spin = QSpinBox(content)
        self.workspace_height_spin.setRange(360, 540)
        self.workspace_height_spin.setSingleStep(20)

        self.snap_to_grid_chk = QCheckBox(self.tr("Привязывать узлы к сетке"), content)

        self.grid_size_spin = QSpinBox(content)
        self.grid_size_spin.setRange(8, 80)
        self.grid_size_spin.setSingleStep(2)

        self.show_minimap_chk = QCheckBox(self.tr("Показывать миникарту"), content)

        self.minimap_width_spin = QSpinBox(content)
        self.minimap_width_spin.setRange(160, 360)
        self.minimap_width_spin.setSingleStep(10)

        self.minimap_height_spin = QSpinBox(content)
        self.minimap_height_spin.setRange(100, 260)
        self.minimap_height_spin.setSingleStep(10)

        self.show_edge_labels_chk = QCheckBox(self.tr("Показывать подписи связей"), content)
        self.show_runtime_badges_chk = QCheckBox(self.tr("Показывать runtime-бейджи"), content)
        self.show_validation_badges_chk = QCheckBox(self.tr("Показывать validation-бейджи"), content)

        self.auto_layout_h_spacing_spin = QSpinBox(content)
        self.auto_layout_h_spacing_spin.setRange(180, 520)
        self.auto_layout_h_spacing_spin.setSingleStep(20)

        self.auto_layout_v_spacing_spin = QSpinBox(content)
        self.auto_layout_v_spacing_spin.setRange(120, 360)
        self.auto_layout_v_spacing_spin.setSingleStep(20)

        self.protect_required_nodes_chk = QCheckBox(
            self.tr("Защищать обязательные ноды Input Image и Result Output"),
            content,
        )
        self.linear_pipeline_auto_update_chk = QCheckBox(
            self.tr("Автоматически обновлять результат линейного пайплайна"),
            content,
        )
        self.linear_pipeline_auto_update_chk.setToolTip(
            self.tr(
                "Если включено, изменения шагов линейного пайплайна сразу переприменяются "
                "к текущей выделенной области и перезаписывают уже полученный результат. "
                "Если выключено, обновление выполняется только по кнопке «Применить»."
            )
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
                    (self.tr("Привязка к сетке"), self.snap_to_grid_chk),
                    (self.tr("Размер сетки"), self.grid_size_spin),
                ],
            )
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Миникарта"),
                [
                    (self.tr("Видимость"), self.show_minimap_chk),
                    (self.tr("Ширина миникарты"), self.minimap_width_spin),
                    (self.tr("Высота миникарты"), self.minimap_height_spin),
                ],
            )
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Отображение"),
                [
                    (self.tr("Подписи связей"), self.show_edge_labels_chk),
                    (self.tr("Runtime-бейджи"), self.show_runtime_badges_chk),
                    (self.tr("Validation-бейджи"), self.show_validation_badges_chk),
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
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Линейный пайплайн"),
                [
                    (
                        self.tr("Автообновление результата"),
                        self.linear_pipeline_auto_update_chk,
                    ),
                ],
            )
        )

        required_group = QGroupBox(self.tr("Обязательные ноды"), content)
        required_layout = QVBoxLayout(required_group)
        required_layout.setContentsMargins(8, 8, 8, 8)
        required_layout.setSpacing(6)
        required_layout.addWidget(self.protect_required_nodes_chk)
        required_hint = QLabel(
            self.tr(
                "Когда защита включена, Input Image и Result Output автоматически добавляются в граф, "
                "остаются включёнными и не удаляются."
            ),
            required_group,
        )
        required_hint.setWordWrap(True)
        required_layout.addWidget(required_hint)
        self.content_layout.addWidget(required_group)

        footer = QLabel(
            self.tr(
                "Эти параметры сохраняются глобально и используются при открытии расширенного редактора method-flow."
            ),
            content,
        )
        footer.setWordWrap(True)
        self.content_layout.addWidget(footer)
        self.content_layout.addStretch(1)

        scroll.setWidget(content)

    def _build_section(self, title: str, rows: list[tuple[str, QWidget]]) -> QWidget:
        box = QFrame(self)
        box.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        heading = QLabel(title, box)
        layout.addWidget(heading)
        form_host = QWidget(box)
        form = QFormLayout(form_host)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(6)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for label, widget in rows:
            form.addRow(label, widget)
        layout.addWidget(form_host)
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
            self.linear_pipeline_auto_update_chk,
        ):
            widget.toggled.connect(self._save_settings)
        self.snap_to_grid_chk.toggled.connect(self._sync_enabled_state)
        self.show_minimap_chk.toggled.connect(self._sync_enabled_state)

    def load_settings(self) -> None:
        self._building = True
        try:
            settings = load_method_flow_module_settings(self._panel_proxy)
            self._apply_settings(settings)
            self.linear_pipeline_auto_update_chk.setChecked(
                bool(self.settings_manager.get_setting("cv_panel.pipeline.apply_on_fly", True))
            )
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
        self.settings_manager.set_setting(
            "cv_panel.pipeline.apply_on_fly",
            bool(self.linear_pipeline_auto_update_chk.isChecked()),
        )
        self.settings_changed.emit()
