"""Inspector widget for element relations."""

from __future__ import annotations

import json

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.domain.models import Edge, EdgeType
from screen_selector.selector.domain.dataset_relations import DATASET_MODEL_RELATION_KEY
from screen_selector.selector.domain.relation_types import (
    RELATION_TYPE_SPECS,
    relation_type_specs_for_endpoints,
)
from screen_selector.selector.ui.relation_type_presenter import (
    relation_type_description,
    relation_type_label,
)


class EdgePropertiesWidget(QWidget):
    edge_type_changed = Signal(str)
    description_changed = Signal(str)
    endpoint_repoint_requested = Signal(str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._edge_id: str | None = None
        self._edge: Edge | None = None
        self._init_ui()
        self.set_enabled_state(False)

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.form = form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(6)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)

        self.id_label = QLabel(self)
        self.id_label.setWordWrap(True)
        self.id_label.setTextFormat(Qt.TextFormat.PlainText)
        self.id_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        form.addRow(self.tr("ID"), self.id_label)

        self.source_label = QLabel(self)
        self.source_label.setTextFormat(Qt.TextFormat.PlainText)
        self.source_label.setWordWrap(True)
        self.source_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        form.addRow(self.tr("Источник"), self.source_label)

        self.target_label = QLabel(self)
        self.target_label.setTextFormat(Qt.TextFormat.PlainText)
        self.target_label.setWordWrap(True)
        self.target_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        form.addRow(self.tr("Цель"), self.target_label)

        self.type_combo = QComboBox(self)
        self.type_combo.setObjectName("InfoPanelRelationType")
        self.type_combo.setAccessibleName(self.tr("Тип связи"))
        self.type_combo.setMinimumContentsLength(12)
        self.type_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._populate_edge_types()
        self.type_combo.currentIndexChanged.connect(self._emit_edge_type_changed)
        form.addRow(self.tr("Тип"), self.type_combo)

        layout.addLayout(form)

        self.endpoint_combo = QComboBox(self)
        self.endpoint_combo.setObjectName("InfoPanelRelationEndpoint")
        self.endpoint_combo.setAccessibleName(self.tr("Новая конечная точка связи"))
        self.endpoint_combo.setMinimumContentsLength(12)
        self.endpoint_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.endpoint_combo.currentTextChanged.connect(self.endpoint_combo.setToolTip)
        form.addRow(self.tr("Конечная точка"), self.endpoint_combo)

        endpoint_actions = QHBoxLayout()
        endpoint_actions.setContentsMargins(0, 0, 0, 0)
        endpoint_actions.setSpacing(6)
        self.repoint_source_button = QPushButton(self.tr("Назначить источник"), self)
        self.repoint_target_button = QPushButton(self.tr("Назначить цель"), self)
        self.repoint_source_button.clicked.connect(
            lambda: self._emit_endpoint_repoint_requested("source")
        )
        self.repoint_target_button.clicked.connect(
            lambda: self._emit_endpoint_repoint_requested("target")
        )
        endpoint_actions.addWidget(self.repoint_source_button)
        endpoint_actions.addWidget(self.repoint_target_button)
        layout.addLayout(endpoint_actions)

        self.description_label = QLabel(self.tr("Описание"), self)
        layout.addWidget(self.description_label)

        self.description_edit = QTextEdit(self)
        self.description_edit.setObjectName("InfoPanelRelationDescription")
        self.description_edit.setAcceptRichText(False)
        self.description_edit.setAccessibleName(self.tr("Описание связи"))
        self.description_edit.setPlaceholderText(self.tr("Опишите назначение связи…"))
        self.description_edit.setMinimumHeight(72)
        self.description_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        self.description_edit.textChanged.connect(self._emit_description_changed)
        layout.addWidget(self.description_edit, 3)

        self.properties_label = QLabel(self.tr("Свойства"), self)
        layout.addWidget(self.properties_label)

        self.properties_edit = QPlainTextEdit(self)
        self.properties_edit.setReadOnly(True)
        self.properties_edit.setMinimumHeight(72)
        self.properties_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.properties_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        layout.addWidget(self.properties_edit, 2)

    def retranslate_ui(self) -> None:
        for field, text in (
            (self.id_label, self.tr("ID")),
            (self.source_label, self.tr("Источник")),
            (self.target_label, self.tr("Цель")),
            (self.type_combo, self.tr("Тип")),
            (self.endpoint_combo, self.tr("Конечная точка")),
        ):
            self.form.labelForField(field).setText(text)
        self.type_combo.setAccessibleName(self.tr("Тип связи"))
        self.endpoint_combo.setAccessibleName(self.tr("Новая конечная точка связи"))
        self.repoint_source_button.setText(self.tr("Назначить источник"))
        self.repoint_target_button.setText(self.tr("Назначить цель"))
        self.description_label.setText(self.tr("Описание"))
        self.description_edit.setAccessibleName(self.tr("Описание связи"))
        self.description_edit.setPlaceholderText(self.tr("Опишите назначение связи…"))
        self.properties_label.setText(self.tr("Свойства"))
        with QSignalBlocker(self.type_combo):
            self._populate_edge_types(self._edge)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def set_edge(
        self,
        edge: Edge | None,
        *,
        source_text: str = "",
        target_text: str = "",
        endpoint_options: list[tuple[str, str, str]] | None = None,
    ) -> None:
        next_edge_id = str(edge.id) if edge is not None else None
        subject_changed = next_edge_id != self._edge_id
        self._edge_id = next_edge_id
        self._edge = edge
        blockers = [
            QSignalBlocker(self.type_combo),
            QSignalBlocker(self.description_edit),
            QSignalBlocker(self.endpoint_combo),
        ]
        self._set_endpoint_options(endpoint_options or [])
        if edge is None:
            self._populate_edge_types()
            self.id_label.setText("")
            self.source_label.setText("")
            self.target_label.setText("")
            self._select_edge_type(EdgeType.ASSOCIATION.value)
            self.description_edit.setPlainText("")
            self.properties_edit.setPlainText("")
            self.properties_label.hide()
            self.properties_edit.hide()
            self.set_enabled_state(False)
            del blockers
            return

        self._populate_edge_types(edge)
        self.source_label.setToolTip("")
        self.target_label.setToolTip("")
        edge_type = (
            edge.edge_type.value
            if hasattr(edge.edge_type, "value")
            else str(edge.edge_type)
        )
        self.id_label.setText(str(edge.id or ""))
        self.source_label.setText(
            str(source_text or f"{edge.source.kind.value}:{edge.source.id}")
        )
        self.target_label.setText(
            str(target_text or f"{edge.target.kind.value}:{edge.target.id}")
        )
        if edge.edge_type == EdgeType.DATASET_MODEL:
            for role, binding in edge.properties[DATASET_MODEL_RELATION_KEY]["endpoints"].items():
                label = self.source_label if role == "source" else self.target_label
                resolved_text = source_text if role == "source" else target_text
                label.setText(str(resolved_text or self.tr("Датасет «{name}» → основная модель").format(name=binding["name"])))
                label.setToolTip(binding["dataset_id"])
        self._select_edge_type(edge_type)
        description = str(edge.description or "")
        if subject_changed or self.description_edit.toPlainText() != description:
            self.description_edit.setPlainText(description)
        properties = self._format_properties(edge.properties)
        if self.properties_edit.toPlainText() != properties:
            self.properties_edit.setPlainText(properties)
        self.properties_label.setVisible(bool(edge.properties))
        self.properties_edit.setVisible(bool(edge.properties))
        self.set_enabled_state(True)
        del blockers

    def _populate_edge_types(self, edge: Edge | None = None) -> None:
        current = str(self.type_combo.currentData() or "")
        specs = (
            relation_type_specs_for_endpoints(edge.source.kind, edge.target.kind,
                include_dataset_model=edge.edge_type == EdgeType.DATASET_MODEL)
            if edge is not None
            else tuple(spec for spec in RELATION_TYPE_SPECS if spec.manual_tool)
        )
        self.type_combo.clear()
        for spec in specs:
            self.type_combo.addItem(
                relation_type_label(spec.edge_type),
                spec.edge_type.value,
            )
            index = self.type_combo.count() - 1
            self.type_combo.setItemData(
                index,
                relation_type_description(spec.edge_type),
                Qt.ItemDataRole.ToolTipRole,
            )
        if current:
            index = self.type_combo.findData(current)
            if index >= 0:
                self.type_combo.setCurrentIndex(index)

    def set_enabled_state(self, enabled: bool) -> None:
        self.setEnabled(bool(enabled))
        has_endpoint = self.endpoint_combo.count() > 0
        self.repoint_source_button.setEnabled(bool(enabled and has_endpoint))
        self.repoint_target_button.setEnabled(bool(enabled and has_endpoint))

    def _select_edge_type(self, edge_type: str) -> None:
        index = self.type_combo.findData(str(edge_type or ""))
        if index < 0:
            index = self.type_combo.findData(EdgeType.ASSOCIATION.value)
        self.type_combo.setCurrentIndex(max(0, index))

    def _emit_edge_type_changed(self) -> None:
        self.edge_type_changed.emit(str(self.type_combo.currentData() or ""))

    def _emit_description_changed(self) -> None:
        self.description_changed.emit(self.description_edit.toPlainText())

    def _emit_endpoint_repoint_requested(self, role: str) -> None:
        data = self.endpoint_combo.currentData()
        if not isinstance(data, tuple) or len(data) != 2:
            return
        kind, subject_id = data
        self.endpoint_repoint_requested.emit(
            str(role or ""),
            str(kind or ""),
            str(subject_id or ""),
        )

    def _set_endpoint_options(
        self,
        options: list[tuple[str, str, str]],
    ) -> None:
        selected = self.endpoint_combo.currentData()
        self.endpoint_combo.clear()
        for kind, subject_id, label in options:
            if not kind or not subject_id:
                continue
            self.endpoint_combo.addItem(
                str(label or f"{kind}:{subject_id}"),
                (str(kind), str(subject_id)),
            )
        if selected is not None:
            for index in range(self.endpoint_combo.count()):
                if self.endpoint_combo.itemData(index) == selected:
                    self.endpoint_combo.setCurrentIndex(index)
                    break
        self.endpoint_combo.setToolTip(self.endpoint_combo.currentText())

    @staticmethod
    def _format_properties(properties: dict | None) -> str:
        payload = dict(properties or {})
        if not payload:
            return "{}"
        return json.dumps(payload, ensure_ascii=False, indent=2, default=str)
