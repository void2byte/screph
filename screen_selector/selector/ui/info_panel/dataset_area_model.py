"""Dataset tree backed by Python nodes with one Qt model-reset boundary.

Avoid C++ QStandardItem trees here: on the supported PySide runtime rebuilding
their nested rows can leave stale wrappers in other, subsequently opened UI.
Nodes contain presentation data only; visibility changes are requested from
the canonical Canvas owner through a queued signal in DatasetAreasWidget.
"""

from dataclasses import dataclass, field

from PySide6.QtCore import QAbstractItemModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QFont

from screen_selector.selector.domain.dataset_annotations import dataset_annotation
from .dataset_projection import area_dataset_key
from .dataset_references import dataset_icon

SUBJECT_ROLE = Qt.ItemDataRole.UserRole


@dataclass(eq=False)
class DatasetNode:
    label: str = ""
    subject: tuple[str, str] | None = None
    size: str = ""
    tooltip: str = ""
    dataset_id: str = ""
    checked: bool | None = None
    parent: "DatasetNode | None" = None
    children: list["DatasetNode"] = field(default_factory=list)
    row: int = 0

    def append(self, child):
        child.parent = self
        child.row = len(self.children)
        self.children.append(child)
        return child


class DatasetAreaModel(QAbstractItemModel):
    visibility_changed = Signal(str, str, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._root = DatasetNode()
        self._subjects = {}

    @property
    def subjects(self):
        return tuple(self._subjects)

    def rebuild(self, areas, features, hidden_element_ids, hidden_feature_ids, references):
        # Build first: failure leaves the currently displayed model valid.
        root, subjects, datasets, classes, counts = DatasetNode(), {}, {}, {}, {}
        for key, reference in references.items():
            group = root.append(DatasetNode(reference.name or self.tr("Ожидают импорта"),
                subject=("dataset", key), dataset_id=reference.dataset_id))
            subjects[("dataset", key)] = datasets[key] = group
            counts[key] = 0
        for identity, element in areas.items():
            annotation = dataset_annotation(element)
            key = area_dataset_key(element)
            class_id = annotation["class_id"] if annotation else ""
            counts[key] += 1
            class_key = (key, class_id)
            if class_key not in classes:
                label = annotation["class_name"] if annotation else self.tr("Класс не указан")
                classes[class_key] = datasets[key].append(DatasetNode(label, dataset_id=references[key].dataset_id))
            label = str(element.display_id or element.name or identity)
            subjects[("element", identity)] = classes[class_key].append(DatasetNode(
                label, subject=("element", identity), size=f"{element.width:g}×{element.height:g}",
                tooltip=str(element.name or label), checked=identity not in hidden_element_ids,
            ))
        for identity, feature in features.items():
            parent = subjects.get(("element", str(feature.owner_element_id)))
            if parent is not None:
                subjects[("feature", identity)] = parent.append(DatasetNode(
                    str(feature.name or identity), subject=("feature", identity),
                    checked=identity not in hidden_feature_ids,
                ))
        for key, group in datasets.items():
            group.label += f" · {counts[key]}"
        for group in classes.values():
            group.label += f" · {len(group.children)}"
        self.beginResetModel()
        self._root, self._subjects = root, subjects
        self.endResetModel()

    def index(self, row, column, parent=QModelIndex()):
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        node = parent.internalPointer() if parent.isValid() else self._root
        return self.createIndex(row, column, node.children[row])

    def parent(self, index=QModelIndex()):
        if not index.isValid():
            return QModelIndex()
        node = index.internalPointer().parent
        if node is None or node is self._root:
            return QModelIndex()
        return self.createIndex(node.row, 0, node)

    def rowCount(self, parent=QModelIndex()):
        if parent.isValid() and parent.column() != 0:
            return 0
        node = parent.internalPointer() if parent.isValid() else self._root
        return len(node.children)

    def columnCount(self, parent=QModelIndex()):
        return 2

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return (self.tr("Датасет / класс / область"), self.tr("Размер"))[section] if 0 <= section < 2 else None
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        node = index.internalPointer()
        if role == Qt.ItemDataRole.DisplayRole:
            return node.label if index.column() == 0 else node.size
        if index.column() != 0:
            return None
        if role == SUBJECT_ROLE:
            return node.subject
        if role == Qt.ItemDataRole.CheckStateRole and node.checked is not None:
            return Qt.CheckState.Checked.value if node.checked else Qt.CheckState.Unchecked.value
        if role == Qt.ItemDataRole.ToolTipRole:
            return node.tooltip or node.label
        if role == Qt.ItemDataRole.DecorationRole and node.dataset_id:
            return dataset_icon(node.dataset_id)
        if role == Qt.ItemDataRole.FontRole and node.checked is None:
            font = QFont()
            font.setBold(True)
            return font
        return None

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        node = index.internalPointer()
        flags = Qt.ItemFlag.ItemIsEnabled
        if node.subject is not None:
            flags |= Qt.ItemFlag.ItemIsSelectable
        if index.column() == 0 and node.checked is not None:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if not index.isValid() or index.column() != 0 or role != Qt.ItemDataRole.CheckStateRole:
            return False
        node = index.internalPointer()
        if node.checked is None or node.subject is None:
            return False
        checked = value in (Qt.CheckState.Checked, Qt.CheckState.Checked.value)
        if checked != node.checked:
            node.checked = checked
            self.dataChanged.emit(index, index, [Qt.ItemDataRole.CheckStateRole])
            self.visibility_changed.emit(*node.subject, checked)
        return True

    def subject_index(self, kind, identity):
        node = self._subjects.get((kind, str(identity or "")))
        return self.createIndex(node.row, 0, node) if node is not None else QModelIndex()
