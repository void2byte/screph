from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from screen_selector.selector.domain.models import EdgeType
from screen_selector.selector.domain.relation_types import (
    relation_type_specs_for_endpoints,
)
from screen_selector.selector.domain.selection_subject import (
    SelectionSubject,
)
from screen_selector.selector.ui.relation_type_presenter import (
    relation_type_description,
    relation_type_label,
)


@dataclass(frozen=True)
class RelationCreationChoice:
    source: SelectionSubject
    target: SelectionSubject
    edge_type: EdgeType


class RelationCreationDialog(QDialog):
    def __init__(
        self,
        *,
        source: SelectionSubject,
        target: SelectionSubject,
        default_type: EdgeType = EdgeType.ASSOCIATION,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._source = source
        self._target = target
        self.setWindowTitle(self.tr("Создание связи"))
        self.setModal(True)
        self.setMinimumWidth(360)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.source_label = QLabel(self)
        self.source_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.target_label = QLabel(self)
        self.target_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.type_combo = QComboBox(self)
        for spec in relation_type_specs_for_endpoints(
            self._source.kind,
            self._target.kind,
        ):
            self._add_type(spec.edge_type)
        default_index = self.type_combo.findData(default_type.value)
        self.type_combo.setCurrentIndex(default_index if default_index >= 0 else 0)
        self.type_description_label = QLabel(self)
        self.type_description_label.setWordWrap(True)
        self.type_description_label.setObjectName("RelationTypeDescription")
        self.type_combo.currentIndexChanged.connect(self._refresh_type_description)

        form.addRow(self.tr("Источник"), self.source_label)
        form.addRow(self.tr("Цель"), self.target_label)
        form.addRow(self.tr("Тип"), self.type_combo)
        form.addRow("", self.type_description_label)
        layout.addLayout(form)

        self.reverse_check = QCheckBox(self.tr("Поменять направление"), self)
        self.reverse_check.toggled.connect(self._refresh_endpoint_labels)
        layout.addWidget(self.reverse_check)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._refresh_endpoint_labels()
        self._refresh_type_description()

    def choice(self) -> RelationCreationChoice:
        source = self._target if self.reverse_check.isChecked() else self._source
        target = self._source if self.reverse_check.isChecked() else self._target
        edge_type = EdgeType.from_string(str(self.type_combo.currentData() or ""))
        return RelationCreationChoice(
            source=source,
            target=target,
            edge_type=edge_type,
        )

    def _add_type(self, edge_type: EdgeType) -> None:
        self.type_combo.addItem(relation_type_label(edge_type), edge_type.value)
        index = self.type_combo.count() - 1
        self.type_combo.setItemData(
            index,
            relation_type_description(edge_type),
            Qt.ItemDataRole.ToolTipRole,
        )

    def _refresh_type_description(self) -> None:
        edge_type = EdgeType.from_string(str(self.type_combo.currentData() or ""))
        self.type_description_label.setText(relation_type_description(edge_type))

    def _refresh_endpoint_labels(self) -> None:
        choice = self.choice()
        self.source_label.setText(_subject_text(choice.source))
        self.target_label.setText(_subject_text(choice.target))


def choose_relation_creation(
    *,
    parent: QWidget | None,
    source: SelectionSubject,
    target: SelectionSubject,
    default_type: EdgeType = EdgeType.ASSOCIATION,
) -> RelationCreationChoice | None:
    dialog = RelationCreationDialog(
        source=source,
        target=target,
        default_type=default_type,
        parent=parent,
    )
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    return dialog.choice()


def _subject_text(subject: SelectionSubject) -> str:
    return f"{subject.kind.value}:{subject.id}"
