from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QCoreApplication, QEvent, QModelIndex, Qt, QT_TRANSLATE_NOOP
from PySide6.QtGui import QBrush, QColor

from .models import PROJECT_KIND_WORKSPACE, PROJECT_STATUS_ERROR, PROJECT_STATUS_WARNING, ProjectEntry

ENTRY_ROLE = Qt.ItemDataRole.UserRole + 42


class ProjectTableModel(QAbstractTableModel):
    HEADERS = (
        QT_TRANSLATE_NOOP('ProjectTableModel', "Проект"),
        QT_TRANSLATE_NOOP('ProjectTableModel', "Тип"),
        QT_TRANSLATE_NOOP('ProjectTableModel', "Статус"),
        QT_TRANSLATE_NOOP('ProjectTableModel', "Теги"),
        QT_TRANSLATE_NOOP('ProjectTableModel', "Изменен"),
        QT_TRANSLATE_NOOP('ProjectTableModel', "Путь"),
    )

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._entries: tuple[ProjectEntry, ...] = ()
        if parent is not None:
            parent.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(self.HEADERS) - 1)
        return super().eventFilter(watched, event)

    def set_entries(self, entries) -> None:
        self.beginResetModel()
        self._entries = tuple(entries or ())
        self.endResetModel()

    def entries(self) -> tuple[ProjectEntry, ...]:
        return self._entries

    def entry_at(self, row: int) -> ProjectEntry | None:
        if row < 0 or row >= len(self._entries):
            return None
        return self._entries[row]

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._entries)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self.HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            if 0 <= section < len(self.HEADERS):
                return self.tr(self.HEADERS[section])
        return None

    def data(self, index: QModelIndex, role: int):
        if not index.isValid():
            return None
        entry = self.entry_at(index.row())
        if entry is None:
            return None
        if role == ENTRY_ROLE:
            return entry
        if role == Qt.ItemDataRole.DisplayRole:
            return _cell_text(entry, index.column())
        if role == Qt.ItemDataRole.ToolTipRole:
            return _tooltip(entry)
        if role == Qt.ItemDataRole.ForegroundRole and index.column() == 2:
            if entry.status == PROJECT_STATUS_ERROR:
                return QBrush(QColor("#b91c1c"))
            if entry.status == PROJECT_STATUS_WARNING or entry.issue:
                return QBrush(QColor("#b45309"))
            return QBrush(QColor("#047857"))
        return None


def _cell_text(entry: ProjectEntry, column: int) -> str:
    if column == 0:
        return entry.name
    if column == 1:
        if entry.kind == PROJECT_KIND_WORKSPACE:
            return QCoreApplication.translate("ProjectTableModel", "Рабочая папка")
        return entry.kind
    if column == 2:
        return f"{entry.status}: {entry.issue}" if entry.issue else entry.status
    if column == 3:
        return ", ".join(entry.tags)
    if column == 4:
        return entry.modified_at
    if column == 5:
        return entry.relative_path or entry.path
    return ""


def _tooltip(entry: ProjectEntry) -> str:
    lines = [
        entry.name,
        entry.path,
        f"role={entry.json_role or '-'}",
        f"kind={entry.kind}",
        f"status={entry.status}",
    ]
    if entry.issue:
        lines.append(f"issue={entry.issue}")
    if entry.linked_project_path:
        lines.append(f"linked={entry.linked_project_path}")
    if entry.tags:
        lines.append(f"tags={', '.join(entry.tags)}")
    if entry.notes:
        lines.append(f"notes={entry.notes}")
    for diagnostic in entry.diagnostics:
        lines.append(
            f"{diagnostic.severity}:{diagnostic.code}: {diagnostic.message}"
        )
    return "\n".join(lines)
