from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QLabel,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


class MethodFlowModuleSettingsDialog(QDialog):
    def __init__(
        self,
        *,
        workspace_width: int,
        workspace_height: int,
        snap_to_grid: bool,
        grid_size: int,
        show_minimap: bool,
        minimap_width: int,
        minimap_height: int,
        show_edge_labels: bool,
        show_runtime_badges: bool,
        show_validation_badges: bool,
        auto_layout_horizontal_spacing: int,
        auto_layout_vertical_spacing: int,
        protect_required_nodes: bool,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Настройки редактора графа"))
        self.setModal(True)
        self.resize(460, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(10)

        intro = QLabel(
            self.tr(
                "Эти настройки управляют холстом расширенного редактора графа обработки, "
                "рабочей областью по умолчанию и отображением метаданных графа."
            ),
            self,
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        self.width_spin = QSpinBox(self)
        self.width_spin.setRange(640, 960)
        self.width_spin.setSingleStep(20)
        self.width_spin.setValue(max(640, min(int(workspace_width or 960), 960)))

        self.height_spin = QSpinBox(self)
        self.height_spin.setRange(360, 540)
        self.height_spin.setSingleStep(20)
        self.height_spin.setValue(max(360, min(int(workspace_height or 540), 540)))

        self.snap_to_grid_chk = QCheckBox(self.tr("Привязывать узлы к сетке"), self)
        self.snap_to_grid_chk.setChecked(bool(snap_to_grid))

        self.grid_size_spin = QSpinBox(self)
        self.grid_size_spin.setRange(8, 80)
        self.grid_size_spin.setSingleStep(2)
        self.grid_size_spin.setValue(max(8, min(int(grid_size or 20), 80)))

        self.show_minimap_chk = QCheckBox(self.tr("Показывать миникарту"), self)
        self.show_minimap_chk.setChecked(bool(show_minimap))

        self.minimap_width_spin = QSpinBox(self)
        self.minimap_width_spin.setRange(160, 360)
        self.minimap_width_spin.setSingleStep(10)
        self.minimap_width_spin.setValue(max(160, min(int(minimap_width or 220), 360)))

        self.minimap_height_spin = QSpinBox(self)
        self.minimap_height_spin.setRange(100, 260)
        self.minimap_height_spin.setSingleStep(10)
        self.minimap_height_spin.setValue(max(100, min(int(minimap_height or 150), 260)))

        self.show_edge_labels_chk = QCheckBox(self.tr("Показывать подписи связей"), self)
        self.show_edge_labels_chk.setChecked(bool(show_edge_labels))

        self.show_runtime_badges_chk = QCheckBox(self.tr("Показывать runtime-бейджи"), self)
        self.show_runtime_badges_chk.setChecked(bool(show_runtime_badges))

        self.show_validation_badges_chk = QCheckBox(self.tr("Показывать validation-бейджи"), self)
        self.show_validation_badges_chk.setChecked(bool(show_validation_badges))

        self.protect_required_nodes_chk = QCheckBox(
            self.tr("Защищать обязательные узлы «Входное изображение» и «Выход результата»"),
            self,
        )
        self.protect_required_nodes_chk.setChecked(bool(protect_required_nodes))

        self.auto_layout_h_spacing_spin = QSpinBox(self)
        self.auto_layout_h_spacing_spin.setRange(180, 520)
        self.auto_layout_h_spacing_spin.setSingleStep(20)
        self.auto_layout_h_spacing_spin.setValue(
            max(180, min(int(auto_layout_horizontal_spacing or 280), 520))
        )

        self.auto_layout_v_spacing_spin = QSpinBox(self)
        self.auto_layout_v_spacing_spin.setRange(120, 360)
        self.auto_layout_v_spacing_spin.setSingleStep(20)
        self.auto_layout_v_spacing_spin.setValue(
            max(120, min(int(auto_layout_vertical_spacing or 180), 360))
        )

        root.addWidget(self._build_section(
            self.tr("Рабочая область"),
            [
                (self.tr("Ширина"), self.width_spin),
                (self.tr("Высота"), self.height_spin),
            ],
        ))
        root.addWidget(self._build_section(
            self.tr("Сетка"),
            [
                (self.tr("Привязка к сетке"), self.snap_to_grid_chk),
                (self.tr("Размер сетки"), self.grid_size_spin),
            ],
        ))
        root.addWidget(self._build_section(
            self.tr("Миникарта"),
            [
                (self.tr("Видимость"), self.show_minimap_chk),
                (self.tr("Ширина миникарты"), self.minimap_width_spin),
                (self.tr("Высота миникарты"), self.minimap_height_spin),
            ],
        ))
        root.addWidget(self._build_section(
            self.tr("Отображение"),
            [
                (self.tr("Подписи связей"), self.show_edge_labels_chk),
                (self.tr("Runtime-бейджи"), self.show_runtime_badges_chk),
                (self.tr("Validation-бейджи"), self.show_validation_badges_chk),
            ],
        ))
        root.addWidget(self._build_section(
            self.tr("Автораскладка"),
            [
                (self.tr("Горизонтальный интервал"), self.auto_layout_h_spacing_spin),
                (self.tr("Вертикальный интервал"), self.auto_layout_v_spacing_spin),
            ],
        ))
        root.addWidget(self._build_section(
            self.tr("Обязательные ноды"),
            [
                (self.tr("Защита"), self.protect_required_nodes_chk),
            ],
        ))

        hint = QLabel(
            self.tr(
                "Рекомендуемый предел рабочей области: примерно половина экрана 1920x1080. "
                "Большие существующие графы всё равно могут расширять поле, чтобы контент не обрезался."
            ),
            self,
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.show_minimap_chk.toggled.connect(self._sync_enabled_state)
        self.snap_to_grid_chk.toggled.connect(self._sync_enabled_state)
        self._sync_enabled_state()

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
        for label, widget in rows:
            form.addRow(label, widget)
        layout.addWidget(form_host)
        return box

    def _sync_enabled_state(self) -> None:
        minimap_enabled = bool(self.show_minimap_chk.isChecked())
        self.minimap_width_spin.setEnabled(minimap_enabled)
        self.minimap_height_spin.setEnabled(minimap_enabled)
        self.grid_size_spin.setEnabled(bool(self.snap_to_grid_chk.isChecked()))

    def get_result(self) -> dict:
        return {
            "workspace_width": int(self.width_spin.value()),
            "workspace_height": int(self.height_spin.value()),
            "snap_to_grid": bool(self.snap_to_grid_chk.isChecked()),
            "grid_size": int(self.grid_size_spin.value()),
            "show_minimap": bool(self.show_minimap_chk.isChecked()),
            "minimap_width": int(self.minimap_width_spin.value()),
            "minimap_height": int(self.minimap_height_spin.value()),
            "show_edge_labels": bool(self.show_edge_labels_chk.isChecked()),
            "show_runtime_badges": bool(self.show_runtime_badges_chk.isChecked()),
            "show_validation_badges": bool(self.show_validation_badges_chk.isChecked()),
            "auto_layout_horizontal_spacing": int(self.auto_layout_h_spacing_spin.value()),
            "auto_layout_vertical_spacing": int(self.auto_layout_v_spacing_spin.value()),
            "protect_required_nodes": bool(self.protect_required_nodes_chk.isChecked()),
        }


MethodFlowWorkspaceSettingsDialog = MethodFlowModuleSettingsDialog
