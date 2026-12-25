"""Read-only project-object and code-location widgets for Screph Code."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from collections import Counter
from collections.abc import Iterable

from PySide6.QtCore import QEvent, QModelIndex, QSortFilterProxyModel, QTimer, Qt, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableView,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from ..navigation.contracts import CodeLink, ObjectCatalog, ObjectNode, ObjectRef
from ..navigation.index import NavigationIndex


OBJECT_REF_ROLE = int(Qt.ItemDataRole.UserRole) + 1
CODE_LINK_ROLE = int(Qt.ItemDataRole.UserRole) + 2
SEARCH_TEXT_ROLE = int(Qt.ItemDataRole.UserRole) + 3
MAX_VISIBLE_LOCATION_ROWS = 2_000


class _ObjectFilterProxy(QSortFilterProxyModel):
    """Case-insensitive recursive matching over catalog label and aliases."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._needle = ""
        self.setRecursiveFilteringEnabled(True)

    def set_search_text(self, text: str) -> None:
        self._needle = str(text or "").casefold().strip()
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        if not self._needle:
            return True
        index = self.sourceModel().index(source_row, 0, source_parent)
        value = str(index.data(SEARCH_TEXT_ROLE) or "").casefold()
        return self._needle in value


class ObjectsPanel(QWidget):
    """A local object-tree projection; navigation remains controller-owned."""

    links_requested = Signal(object)
    reveal_requested = Signal(object)
    refresh_requested = Signal()
    link_selection_requested = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._index: NavigationIndex | None = None
        self._link_counts: dict[str, int] = {}
        self._revealable_keys: set[str] = set()
        self._items_by_ref_key: dict[str, QStandardItem] = {}
        self.selected_ref: ObjectRef | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        header = QHBoxLayout()
        self.title_label = QLabel(self)
        self.title_label.setObjectName("codegenObjectsPanelTitle")
        header.addWidget(self.title_label)
        header.addStretch(1)
        self.refresh_button = QPushButton(self)
        self.refresh_button.setObjectName("codegenObjectsRefresh")
        self.refresh_button.clicked.connect(self.refresh_requested)
        header.addWidget(self.refresh_button)
        layout.addLayout(header)

        self.search_edit = QLineEdit(self)
        self.search_edit.setObjectName("codegenObjectsFilter")
        self.search_edit.setClearButtonEnabled(True)
        layout.addWidget(self.search_edit)

        self.status_label = QLabel(self)
        self.status_label.setObjectName("codegenObjectsStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status_label)

        self.model = QStandardItemModel(self)
        self.model.setColumnCount(2)
        self.proxy_model = _ObjectFilterProxy(self)
        self.proxy_model.setSourceModel(self.model)
        self.tree = QTreeView(self)
        self.tree.setObjectName("codegenObjectsTree")
        self.tree.setModel(self.proxy_model)
        self.tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.setAllColumnsShowFocus(True)
        self.tree.setAlternatingRowColors(False)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.tree, 1)

        # Compact secondary actions share the footer with the code count,
        # leaving the sidebar height available to the object tree.
        controls = QHBoxLayout()
        self.code_button = QPushButton(self)
        self.code_button.setObjectName("codegenObjectsCode")
        self.code_button.clicked.connect(self._request_links)
        controls.addWidget(self.code_button)
        self.reveal_button = QPushButton(self)
        self.reveal_button.setObjectName("codegenObjectsReveal")
        self.reveal_button.clicked.connect(self._request_reveal)
        controls.addWidget(self.reveal_button)
        self.link_selection_button = QPushButton(self)
        self.link_selection_button.setObjectName("codegenObjectsLinkSelection")
        self.link_selection_button.clicked.connect(self._request_link_selection)
        controls.addWidget(self.link_selection_button)
        controls.addStretch(1)
        layout.addLayout(controls)

        self.search_edit.textChanged.connect(self._filter_changed)
        self.tree.selectionModel().currentChanged.connect(self._current_changed)
        self.tree.clicked.connect(self._code_cell_clicked)
        self.tree.doubleClicked.connect(self._double_clicked)
        self.retranslate_ui()
        self._update_controls()

    def set_index(self, index: NavigationIndex) -> None:
        if not isinstance(index, NavigationIndex):
            raise TypeError("ObjectsPanel requires NavigationIndex.")
        selected = self.selected_ref
        self._index = index
        self._rebuild_model(index)
        if selected is not None:
            self.select_object(selected)
        else:
            self._update_controls()

    def set_status(self, text: str) -> None:
        self.status_label.setText(str(text or ""))

    def _code_cell_clicked(self, index: QModelIndex) -> None:
        if index.column() == 1:
            ref = index.data(OBJECT_REF_ROLE)
            if isinstance(ref, ObjectRef):
                self.links_requested.emit(ref)

    def select_object(self, ref: ObjectRef) -> bool:
        if not isinstance(ref, ObjectRef):
            raise TypeError("ObjectsPanel selection requires ObjectRef.")
        source_index = self._source_index_for_ref(ref)
        if not source_index.isValid():
            self.selected_ref = None
            self.tree.clearSelection()
            self._update_controls()
            return False
        proxy_index = self.proxy_model.mapFromSource(source_index)
        if not proxy_index.isValid():
            # A filter never silently changes the selected object.  Clearing it
            # makes the requested identity visible before setting current index.
            self.search_edit.clear()
            proxy_index = self.proxy_model.mapFromSource(source_index)
        parent = proxy_index.parent()
        while parent.isValid():
            self.tree.expand(parent)
            parent = parent.parent()
        self.tree.setCurrentIndex(proxy_index)
        self.tree.scrollTo(proxy_index)
        self.selected_ref = ref
        self._update_controls()
        return True

    def retranslate_ui(self) -> None:
        self.title_label.setText(self.tr("Объекты"))
        self.title_label.setAccessibleName(self.title_label.text())
        self.search_edit.setPlaceholderText(self.tr("Поиск объектов…"))
        self.search_edit.setAccessibleName(self.tr("Поиск объектов"))
        set_compact_icon(self.refresh_button, self.tr("Обновить список объектов"), glyph="refresh")
        set_compact_icon(self.reveal_button, self.tr("Показать объект в Selector"), glyph="target")
        set_compact_icon(self.link_selection_button, self.tr("Связать выделенный код с объектом"), glyph="link")
        self.model.setHorizontalHeaderLabels([self.tr("Объект"), self.tr("Код")])
        self._update_controls()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def _rebuild_model(self, index: NavigationIndex) -> None:
        self.model.removeRows(0, self.model.rowCount())
        self.model.setHorizontalHeaderLabels([self.tr("Объект"), self.tr("Код")])
        nodes = {node.key: node for node in index.catalog.nodes}
        self._link_counts = dict(Counter(link.object_ref.key for link in index.links))
        self._revealable_keys = {
            node.key for node in index.catalog.nodes if node.can_reveal
        }
        self._items_by_ref_key = {}
        parent_keys = _safe_parent_keys(nodes)
        children: dict[str, list[str]] = {key: [] for key in nodes}
        roots: list[str] = []
        for key, parent_key in parent_keys.items():
            if parent_key:
                children[parent_key].append(key)
            else:
                roots.append(key)
        sort_key = lambda key: (nodes[key].label.casefold(), key)
        for values in children.values():
            values.sort(key=sort_key)
        roots.sort(key=sort_key)
        rows: dict[str, list[QStandardItem]] = {}
        for key, node in nodes.items():
            name = QStandardItem(node.label)
            name.setEditable(False)
            name.setData(node.ref, OBJECT_REF_ROLE)
            name.setData(_search_text(node), SEARCH_TEXT_ROLE)
            name.setToolTip(node.detail or node.label)
            self._items_by_ref_key[key] = name
            count = self._link_counts.get(key, 0)
            code = QStandardItem(self.tr("Код · {count}").format(count=count))
            code.setEditable(False)
            code.setToolTip(self.tr("Открыть список мест в коде одним щелчком"))
            code.setData(node.ref, OBJECT_REF_ROLE)
            code.setData(_search_text(node), SEARCH_TEXT_ROLE)
            rows[key] = [name, code]

        root = self.model.invisibleRootItem()
        appended: set[str] = set()
        pending = [(key, root) for key in reversed(roots)]
        while pending:
            key, parent = pending.pop()
            if key in appended:
                continue
            appended.add(key)
            parent.appendRow(rows[key])
            pending.extend((child, rows[key][0]) for child in reversed(children[key]))
        # Keep malformed/cyclic catalog rows visible even if a future catalog
        # validation rule changes; never recurse indefinitely or discard data.
        for key in sorted(nodes, key=sort_key):
            if key not in appended:
                root.appendRow(rows[key])
                appended.add(key)

    def _filter_changed(self, text: str) -> None:
        self.proxy_model.set_search_text(text)
        if str(text or "").strip():
            self.tree.expandAll()

    def _current_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        ref = current.data(OBJECT_REF_ROLE) if current.isValid() else None
        self.selected_ref = ref if isinstance(ref, ObjectRef) else None
        self._update_controls()

    def _double_clicked(self, index: QModelIndex) -> None:
        if index.column() == 1:
            return  # The code cell already activates on a single click.
        ref = index.data(OBJECT_REF_ROLE) if index.isValid() else None
        if isinstance(ref, ObjectRef):
            self.links_requested.emit(ref)

    def _request_links(self) -> None:
        if self.selected_ref is not None:
            self.links_requested.emit(self.selected_ref)

    def _request_reveal(self) -> None:
        if self.selected_ref is not None:
            self.reveal_requested.emit(self.selected_ref)

    def _request_link_selection(self) -> None:
        if self.selected_ref is not None:
            self.link_selection_requested.emit(self.selected_ref)

    def _update_controls(self) -> None:
        ref = self.selected_ref
        count = self._link_counts.get(ref.key, 0) if ref is not None else 0
        self.code_button.setText(self.tr("Код · {count}").format(count=count))
        self.code_button.setToolTip(self.code_button.text())
        self.code_button.setAccessibleName(self.code_button.text())
        enabled = ref is not None
        self.code_button.setEnabled(enabled)
        self.link_selection_button.setEnabled(enabled)
        self.reveal_button.setEnabled(bool(enabled and ref.key in self._revealable_keys))

    def _source_index_for_ref(self, ref: ObjectRef) -> QModelIndex:
        item = self._items_by_ref_key.get(ref.key)
        return item.index() if item is not None else QModelIndex()


class CodeLocationsDialog(QDialog):
    """Non-modal list of supplied links, with no domain or editor callbacks."""

    link_activated = Signal(object)
    reveal_requested = Signal(object)
    remove_link_requested = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("codegenCodeLocationsDialog")
        self.setWindowFlag(Qt.WindowType.Tool, True)
        self.setModal(False)
        self._links: tuple[CodeLink, ...] = ()
        self._total_link_count = 0
        self._catalog: ObjectCatalog | None = None
        self._reverse = False
        self._title = ""
        self._originating_focus: QWidget | None = None

        layout = QVBoxLayout(self)
        self.status_label = QLabel(self)
        self.status_label.setObjectName("codegenCodeLocationsStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status_label)

        self.model = QStandardItemModel(self)
        self.table = QTableView(self)
        self.table.setObjectName("codegenCodeLocationsTable")
        self.table.setModel(self.model)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table, 1)

        self.preview_edit = QPlainTextEdit(self)
        self.preview_edit.setObjectName("codegenCodeLocationsPreview")
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setMaximumBlockCount(128)
        self.preview_edit.setMinimumHeight(72)
        layout.addWidget(self.preview_edit)

        controls = QHBoxLayout()
        self.open_code_button = QPushButton(self)
        self.open_code_button.setObjectName("codegenCodeLocationsOpenCode")
        self.open_code_button.clicked.connect(self._activate_current)
        controls.addWidget(self.open_code_button)
        self.reveal_button = QPushButton(self)
        self.reveal_button.setObjectName("codegenCodeLocationsReveal")
        self.reveal_button.clicked.connect(self._reveal_current)
        controls.addWidget(self.reveal_button)
        self.remove_manual_button = QPushButton(self)
        self.remove_manual_button.setObjectName("codegenCodeLocationsRemoveManual")
        self.remove_manual_button.clicked.connect(self._remove_current)
        controls.addWidget(self.remove_manual_button)
        controls.addStretch(1)
        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.button_box.rejected.connect(self.close)
        self.button_box.accepted.connect(self.close)
        controls.addWidget(self.button_box)
        layout.addLayout(controls)

        self.table.selectionModel().currentChanged.connect(self._current_changed)
        self.table.doubleClicked.connect(self._double_clicked)
        self.retranslate_ui()
        self._update_controls()

    def set_links(
        self,
        links: Iterable[CodeLink],
        catalog: ObjectCatalog,
        title: str = "",
        reverse: bool = False,
    ) -> None:
        if not isinstance(catalog, ObjectCatalog):
            raise TypeError("CodeLocationsDialog requires ObjectCatalog.")
        values = tuple(links)
        if any(not isinstance(link, CodeLink) for link in values):
            raise TypeError("Code location rows require CodeLink.")
        self._total_link_count = len(values)
        self._links = values[:MAX_VISIBLE_LOCATION_ROWS]
        self._catalog = catalog
        self._title = str(title or "")
        self._reverse = bool(reverse)
        self.retranslate_ui()
        if self.model.rowCount():
            self.table.setCurrentIndex(self.model.index(0, 0))
        else:
            self.preview_edit.clear()
            self._update_controls()

    def set_status(self, message: str) -> None:
        self.status_label.setText(message)

    def retranslate_ui(self) -> None:
        title = self._title or self.tr("Связи с кодом")
        previous_row = self.table.currentIndex().row()
        self._rebuild_model()
        if 0 <= previous_row < self.model.rowCount():
            self.table.setCurrentIndex(self.model.index(previous_row, 0))
        self.setWindowTitle(title)
        self.setAccessibleName(title)
        if not self._total_link_count:
            status = self.tr("Связи не найдены в текущем охвате. Полнота не гарантируется.")
        elif self._total_link_count > len(self._links):
            status = self.tr(
                "Показаны первые {visible} из {total} известных связей в текущем охвате. Полнота не гарантируется."
            ).format(visible=len(self._links), total=self._total_link_count)
        else:
            status = self.tr("Показаны {total} известных связей в текущем охвате. Полнота не гарантируется.").format(
                total=self._total_link_count
            )
        self.status_label.setText(status)
        self.model.setHorizontalHeaderLabels(
            [
                self.tr("Роль"),
                self.tr("Объект") if self._reverse else self.tr("Документ"),
                self.tr("Строка"),
                self.tr("Версия"),
                self.tr("Источник"),
                self.tr("Связь"),
            ]
        )
        set_compact_icon(self.open_code_button, self.tr("Открыть связанный код"), glyph="file-code")
        set_compact_icon(self.reveal_button, self.tr("Показать объект в Selector"), glyph="target")
        self.remove_manual_button.setText(self.tr("Удалить ручную связь"))
        self.remove_manual_button.setToolTip(self.remove_manual_button.text())
        self.remove_manual_button.setAccessibleName(self.remove_manual_button.text())
        self.preview_edit.setPlaceholderText(self.tr("Предпросмотр привязки"))
        self._update_controls()

    def showEvent(self, event) -> None:
        self._capture_originating_focus()
        super().showEvent(event)

    def show(self) -> None:
        self._capture_originating_focus()
        super().show()

    def reject(self) -> None:
        # QDialog's default reject path may hide the Tool window directly,
        # bypassing closeEvent for a Tool window.
        self._restore_originating_focus()
        super().reject()

    def closeEvent(self, event) -> None:
        self._restore_originating_focus()
        super().closeEvent(event)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def _rebuild_model(self) -> None:
        self.model.removeRows(0, self.model.rowCount())
        nodes = {node.key: node for node in self._catalog.nodes} if self._catalog else {}
        for link in self._links:
            node = nodes.get(link.object_ref.key)
            role = {
                "definition": self.tr("Объявление"), "read": self.tr("Чтение"),
                "call": self.tr("Вызов"), "output_use": self.tr("Использование результата"),
                "implementation": self.tr("Реализация"), "instruction": self.tr("Инструкция ИИ"),
                "manual": self.tr("Ручная связь"), "history": self.tr("История"),
            }.get(link.role, link.role)
            line = f"{link.anchor.range.start_line}:{link.anchor.range.start_column}"
            revision = link.object_ref.revision or (self._catalog.revision if self._catalog else "") or "—"
            values = (
                role,
                (node.label if node is not None else link.object_ref.object_id) if self._reverse else link.anchor.display_path,
                line,
                revision[:12],
                {"generated": self.tr("Сгенерированный код"), "cv_manifest": self.tr("Код обработки"),
                 "python_ast": self.tr("Анализ Python"), "manual": self.tr("Ручная связь"),
                 "owner_snapshot": self.tr("Сохранённая операция")}.get(link.provenance, link.provenance),
                self.tr("Косвенная") if link.indirect else self.tr("Прямая"),
            )
            row = [QStandardItem(str(value)) for value in values]
            for item in row:
                item.setEditable(False)
                item.setData(link, CODE_LINK_ROLE)
            row[0].setToolTip(node.label if node is not None else link.object_ref.object_id)
            if self._reverse:
                parent = nodes.get(node.parent_key) if node is not None else None
                details = [item.label for item in (parent, node) if item is not None]
                row[1].setToolTip(" / ".join(details) + "\n" + link.anchor.display_path)
            if link.label:
                row[0].setToolTip(row[0].toolTip() + "\n" + link.label)
            row[3].setToolTip(revision)
            self.model.appendRow(row)

    def _current_link(self) -> CodeLink | None:
        index = self.table.currentIndex()
        link = index.data(CODE_LINK_ROLE) if index.isValid() else None
        return link if isinstance(link, CodeLink) else None

    def _current_changed(self, _current: QModelIndex, _previous: QModelIndex) -> None:
        link = self._current_link()
        self.preview_edit.setPlainText(link.anchor.excerpt if link is not None else "")
        self._update_controls()

    def _double_clicked(self, index: QModelIndex) -> None:
        if index.isValid():
            self.table.setCurrentIndex(index)
        if self._reverse:
            self._reveal_current()
        else:
            self._activate_current()

    def _activate_current(self) -> None:
        link = self._current_link()
        if link is not None:
            self.link_activated.emit(link)

    def _reveal_current(self) -> None:
        link = self._current_link()
        if link is not None:
            self.reveal_requested.emit(link.object_ref)

    def _remove_current(self) -> None:
        link = self._current_link()
        if link is not None and link.provenance == "manual":
            self.remove_link_requested.emit(link)

    def _update_controls(self) -> None:
        link = self._current_link()
        self.open_code_button.setEnabled(link is not None)
        self.reveal_button.setEnabled(link is not None)
        self.remove_manual_button.setEnabled(bool(link is not None and link.provenance == "manual"))

    def _restore_originating_focus(self) -> None:
        origin = self._originating_focus
        self._originating_focus = None
        if origin is not None and origin.isVisible() and origin.isEnabled():
            # QDialog::reject can clear focus after returning.  Queue the
            # restoration behind that teardown without retaining any domain
            # state or invoking a controller callback.
            QTimer.singleShot(
                0,
                lambda widget=origin: widget.isVisible()
                and widget.isEnabled()
                and widget.setFocus(Qt.FocusReason.OtherFocusReason),
            )

    def _capture_originating_focus(self) -> None:
        if self._originating_focus is not None:
            return
        origin = QApplication.focusWidget()
        parent = self.parentWidget()
        if origin is None and parent is not None:
            origin = parent.focusWidget() or parent
        self._originating_focus = origin


def _safe_parent_keys(nodes: dict[str, ObjectNode]) -> dict[str, str]:
    """Resolve valid parent links in linear time for arbitrarily deep catalogs."""
    raw = {key: node.parent_key for key, node in nodes.items()}
    safe: dict[str, bool] = {}
    for key in nodes:
        if key in safe:
            continue
        chain: list[str] = []
        positions: dict[str, int] = {}
        current = key
        while current and current not in safe and current not in positions:
            positions[current] = len(chain)
            chain.append(current)
            parent = raw[current]
            current = parent if parent in nodes else ""
            if parent and parent not in nodes:
                # A missing parent makes the full dependent chain a root.
                current = ""
                outcome = False
                break
        else:
            outcome = safe.get(current, current == "")
            if current in positions:
                outcome = False
        for item in reversed(chain):
            safe[item] = bool(outcome)
    return {
        key: raw[key] if raw[key] and safe.get(key, False) else ""
        for key in nodes
    }


def _search_text(node: ObjectNode) -> str:
    return " ".join((node.label, node.detail, *node.aliases, node.ref.kind))


__all__ = [
    "CODE_LINK_ROLE",
    "MAX_VISIBLE_LOCATION_ROWS",
    "OBJECT_REF_ROLE",
    "CodeLocationsDialog",
    "ObjectsPanel",
]
