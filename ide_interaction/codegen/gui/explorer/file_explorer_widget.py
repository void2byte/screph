from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from ui_common import notifications

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QDir, QModelIndex, QPoint, Qt, Signal, Slot, QTimer, QEvent, QByteArray
from PySide6.QtGui import QAction, QShortcut, QKeySequence, QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFileSystemModel,
    QHeaderView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from ...local_state_service import CodegenLocalStateService
from ...target_files import resolve_codegen_target_profile
from ...editor_documents.file_operations import WorkspaceFileOperations
from .file_operations import file_operation_dispatcher


class _ExplorerModel(QFileSystemModel):
    def supportedDragActions(self):
        return Qt.DropAction.CopyAction


class FileExplorerWidget(QWidget):
    file_open_requested = Signal(Path)
    file_operation_completed = Signal(object)
    _DEFAULT_VISIBLE_COLUMNS = (0,)
    _SHARED_LOCAL_STATE = None
    _LOCAL_STATE_FACTORY = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self._root: Optional[Path] = None
        self._header_state_restored = False
        self._operations = WorkspaceFileOperations()
        self._operation_id = ""
        self._status = ""
        self._mutations_enabled = True
        self._dispatcher = file_operation_dispatcher()
        self._dispatcher.completed.connect(self._on_operation_completed)
        self._dispatcher.changed.connect(self._on_workspace_structure_changed)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        header = QWidget(self)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 2, 0, 0)
        header_layout.setSpacing(6)

        self._title = QLabel(self.tr("Проводник"))
        self._title.setStyleSheet("font-weight: 600;")
        header_layout.addWidget(self._title)

        self._filter_edit = QLineEdit(self)
        self._filter_edit.setObjectName("codegenFileFilter")
        self._filter_edit.setPlaceholderText(self.tr("Фильтр…"))
        self._filter_edit.setClearButtonEnabled(True)
        header_layout.addStretch(1)

        self._choose_root_btn = QPushButton(self.tr("…"))
        self._choose_root_btn.setFixedWidth(28)
        self._choose_root_btn.clicked.connect(self._choose_root)
        header_layout.addWidget(self._choose_root_btn)

        self._refresh_btn = QPushButton(self.tr("⟳"))
        self._refresh_btn.setFixedWidth(28)
        self._refresh_btn.clicked.connect(self.refresh)
        header_layout.addWidget(self._refresh_btn)

        self._columns_btn = QPushButton(self.tr("≡"))
        self._columns_btn.setFixedWidth(28)
        self._columns_btn.clicked.connect(self._open_header_context_menu_from_button)
        header_layout.addWidget(self._columns_btn)

        layout.addWidget(header)
        layout.addWidget(self._filter_edit)

        self._operation_status = QLabel(self)
        self._operation_status.setWordWrap(True)
        self._operation_status.setTextFormat(Qt.TextFormat.PlainText)
        self._operation_status.setObjectName("codegen_file_operation_status")
        layout.addWidget(self._operation_status)

        self._model = _ExplorerModel(self)
        self._model.setFilter(QDir.Filter.AllEntries | QDir.Filter.NoDotAndDotDot)
        self._model.setReadOnly(True)
        self._model.setNameFilterDisables(False)

        self._view = QTreeView(self)
        self._view.setModel(self._model)
        self._view.setHeaderHidden(False)
        self._view.setUniformRowHeights(True)
        self._view.setAnimated(True)
        self._view.setAlternatingRowColors(False)
        self._view.setAllColumnsShowFocus(True)
        self._view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._view.setSortingEnabled(True)
        self._view.setDragEnabled(True)
        self._view.setDragDropMode(QTreeView.DragDropMode.DragOnly)
        self._view.setDefaultDropAction(Qt.DropAction.CopyAction)
        self._view.setEditTriggers(QTreeView.EditTrigger.NoEditTriggers)
        self._rename_shortcut = QShortcut(QKeySequence("F2"), self._view)
        self._rename_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._rename_shortcut.activated.connect(lambda: self._rename_index(self._selected_index()))
        self._delete_shortcut = QShortcut(QKeySequence.StandardKey.Delete, self._view)
        self._delete_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._delete_shortcut.activated.connect(self._delete_selected)
        self._view.doubleClicked.connect(self._on_double_click)
        self._view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._view.customContextMenuRequested.connect(self._open_context_menu)
        self._configure_header()
        layout.addWidget(self._view, 1)

        self._filter_edit.textChanged.connect(self._apply_filter)
        self._restore_header_state()
        self.retranslate_ui()

    def _configure_header(self) -> None:
        header = self._view.header()
        header.setSectionsMovable(True)
        header.setSectionsClickable(True)
        header.setHighlightSections(True)
        header.setSortIndicatorShown(True)
        header.setCascadingSectionResizes(True)
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(48)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._open_header_context_menu)
        header.sortIndicatorChanged.connect(lambda *_args: self._save_header_state())
        header.sectionMoved.connect(lambda *_args: self._save_header_state())
        header.sectionResized.connect(lambda *_args: self._save_header_state())

    def _local_state(self) -> CodegenLocalStateService:
        cls = type(self)
        factory = CodegenLocalStateService
        if cls._SHARED_LOCAL_STATE is None or cls._LOCAL_STATE_FACTORY is not factory:
            cls._SHARED_LOCAL_STATE = factory()
            cls._LOCAL_STATE_FACTORY = factory
        return cls._SHARED_LOCAL_STATE

    def _save_header_state(self) -> None:
        try:
            header = self._view.header()
            hidden_columns = [
                column
                for column in range(self._model.columnCount())
                if self._view.isColumnHidden(column)
            ]
            self._local_state().save_file_explorer_state(
                header_state=bytes(header.saveState()),
                hidden_columns=hidden_columns,
                sort_column=int(header.sortIndicatorSection()),
                sort_order=int(
                    getattr(
                        header.sortIndicatorOrder(),
                        "value",
                        header.sortIndicatorOrder(),
                    )
                ),
            )
        except Exception:
            return

    def _restore_header_state(self) -> None:
        header = self._view.header()
        restored = False
        try:
            state = self._local_state().load_file_explorer_state()
            if state.header_state is not None:
                restored = bool(header.restoreState(QByteArray(state.header_state)))
            for column in range(self._model.columnCount()):
                if column == 0:
                    self._view.setColumnHidden(column, False)
                else:
                    self._view.setColumnHidden(column, column in state.hidden_columns)
            self._view.sortByColumn(
                int(state.sort_column),
                Qt.SortOrder(int(state.sort_order)),
            )
        except Exception:
            restored = False

        if not restored:
            self._apply_default_header_layout()

        self._header_state_restored = True

    def _apply_default_header_layout(self) -> None:
        try:
            header = self._view.header()
            for column in range(self._model.columnCount()):
                self._view.setColumnHidden(column, column not in self._DEFAULT_VISIBLE_COLUMNS)
            self._view.setColumnWidth(0, 280)
            self._view.setColumnWidth(1, 110)
            self._view.setColumnWidth(2, 140)
            self._view.setColumnWidth(3, 170)
            header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
            self._view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        except Exception:
            return

    def _column_label(self, column: int) -> str:
        try:
            text = self._model.headerData(column, Qt.Orientation.Horizontal)
        except Exception:
            text = ""
        return str(text or self.tr("Колонка %1").replace("%1", str(column + 1)))

    def _toggle_column_visibility(self, column: int, visible: bool) -> None:
        if column == 0 and not visible:
            return
        try:
            self._view.setColumnHidden(column, not visible)
            self._save_header_state()
        except Exception:
            return

    def _reset_header_layout(self) -> None:
        self._apply_default_header_layout()
        self._save_header_state()

    def _open_header_context_menu(self, pos: QPoint) -> None:
        header = self._view.header()
        menu = QMenu(self)

        for column in range(self._model.columnCount()):
            action = QAction(self._column_label(column), menu)
            action.setCheckable(True)
            action.setChecked(not self._view.isColumnHidden(column))
            if column == 0:
                action.setEnabled(False)
                action.setToolTip(self.tr("Колонка имени обязательна"))
            action.toggled.connect(
                lambda checked, col=column: self._toggle_column_visibility(col, checked)
            )
            menu.addAction(action)

        menu.addSeparator()

        reset_action = QAction(self.tr("Сбросить колонки"), menu)
        reset_action.triggered.connect(self._reset_header_layout)
        menu.addAction(reset_action)

        menu.exec(header.mapToGlobal(pos))
        menu.deleteLater()

    def _open_header_context_menu_from_button(self) -> None:
        header = self._view.header()
        anchor = self._columns_btn.rect().bottomLeft()
        mapped = self._columns_btn.mapToGlobal(anchor)
        self._open_header_context_menu(header.mapFromGlobal(mapped))

    def _apply_filter(self, text: str) -> None:
        value = (text or "").strip()
        if not value:
            self._model.setNameFilters([])
            return
        self._model.setNameFilters([f"*{value}*"])

    def root_path(self) -> Optional[Path]:
        return self._root

    def set_root_path(self, root: Path) -> None:
        root = Path(root).resolve()
        if root != self._root:
            self.cancel_file_operation()
        self._root = root
        if self._status == "root_removed":
            self._status = ""
            self._update_operation_status()
        self._view.show()
        self._model.setRootPath(str(root))
        self._view.setRootIndex(self._model.index(str(root)))
        self._update_title()
        self._view.expandToDepth(1)
        self._restore_header_state()
        QTimer.singleShot(0, self._restore_header_state)

    @Slot(object)
    def _on_workspace_structure_changed(self, result) -> None:
        if self._root is None:
            return
        try:
            relative = self._root.relative_to(result.plan.source)
        except ValueError:
            return
        if result.plan.destination is not None:
            self.set_root_path(result.plan.destination / relative)
        else:
            self.cancel_file_operation()
            self._root = None
            self._view.hide()
            self._update_title()
            self._status = "root_removed"
            self._update_operation_status()

    def _update_title(self) -> None:
        # Folder names can be arbitrarily long; they must not impose the
        # minimum width of the entire workspace sidebar.
        self._title.setText(self.tr("Проводник"))
        self._title.setToolTip(str(self._root) if self._root is not None else "")

    def retranslate_ui(self) -> None:
        self._update_title()
        self._filter_edit.setPlaceholderText(self.tr("Фильтр…"))
        set_compact_icon(self._choose_root_btn, self.tr("Выбрать корневую папку"), glyph="folder-open")
        set_compact_icon(self._refresh_btn, self.tr("Обновить список файлов"), glyph="refresh")
        set_compact_icon(self._columns_btn, self.tr("Колонки и сортировка"), glyph="list")
        self._update_operation_status()

    def _update_operation_status(self) -> None:
        messages = {
            "running": self.tr("Выполняется файловая операция…"),
            "completed": self.tr("Файловая операция завершена."),
            "root_removed": self.tr("Корневая папка перемещена в корзину. Выберите другую папку."),
        }
        self._operation_status.setText(messages.get(self._status, ""))

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def refresh(self) -> None:
        if self._root is None:
            return
        self.set_root_path(self._root)

    def select_path(self, path: Path) -> None:
        try:
            resolved = Path(path).resolve()
        except Exception:
            resolved = Path(path)
        index = self._model.index(str(resolved))
        if not index.isValid():
            return
        self._view.setCurrentIndex(index)
        self._view.scrollTo(index)

    def selected_path(self) -> Optional[Path]:
        index = self._selected_index()
        return self._index_path(index)

    def _choose_root(self) -> None:
        initial_dir = str(self._root) if self._root else ""
        chosen = QFileDialog.getExistingDirectory(
            self,
            self.tr("Выберите корневую папку"),
            initial_dir,
        )
        if chosen:
            self.set_root_path(Path(chosen))

    def _selected_index(self) -> QModelIndex:
        index = self._view.currentIndex()
        if index.isValid():
            return index
        return self._view.rootIndex()

    def _index_path(self, index: QModelIndex) -> Optional[Path]:
        if not index.isValid():
            return None
        file_path = self._model.filePath(index)
        if not file_path:
            return None
        return Path(file_path)

    def _on_double_click(self, index: QModelIndex) -> None:
        path = self._index_path(index)
        if path is None:
            return
        if path.is_dir():
            if self._view.isExpanded(index):
                self._view.collapse(index)
            else:
                self._view.expand(index)
            return
        self.file_open_requested.emit(path)

    def _open_context_menu(self, pos) -> None:
        index = self._view.indexAt(pos)
        if not index.isValid():
            index = self._view.rootIndex()

        path = self._index_path(index)
        if path is None:
            return
        self._view.setCurrentIndex(index)

        menu = QMenu(self)

        open_action = QAction(self.tr("Открыть"), menu)
        open_action.triggered.connect(lambda: self._open_path(path))
        menu.addAction(open_action)

        menu.addSeparator()

        new_file_action = QAction(self.tr("Новый файл…"), menu)
        new_file_action.triggered.connect(lambda: self._create_file(path))
        menu.addAction(new_file_action)

        new_folder_action = QAction(self.tr("Новая папка…"), menu)
        new_folder_action.triggered.connect(lambda: self._create_folder(path))
        menu.addAction(new_folder_action)

        rename_action = QAction(self.tr("Переименовать"), menu)
        rename_action.setObjectName("codegen_explorer_rename")
        rename_action.triggered.connect(lambda: self._rename_index(index))
        menu.addAction(rename_action)

        delete_action = QAction(self.tr("В корзину…"), menu)
        delete_action.setObjectName("codegen_explorer_trash")
        delete_action.triggered.connect(lambda: self._delete_path(path))
        menu.addAction(delete_action)

        menu.addSeparator()

        for action in (new_file_action, new_folder_action, rename_action, delete_action):
            action.setEnabled(self._can_mutate())
        if path == self._root:
            rename_action.setEnabled(False)
            delete_action.setEnabled(False)

        reveal_action = QAction(self.tr("Показать в проводнике ОС"), menu)
        reveal_action.triggered.connect(lambda: self._reveal_in_os(path))
        menu.addAction(reveal_action)

        menu.exec(self._view.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def _open_path(self, path: Path) -> None:
        if path.is_dir():
            index = self._model.index(str(path))
            if index.isValid():
                if self._view.isExpanded(index):
                    self._view.collapse(index)
                else:
                    self._view.expand(index)
            return
        self.file_open_requested.emit(path)

    def _create_file(self, selected: Path) -> None:
        captured = self._capture_operation(selected)
        if captured is None:
            return
        base_dir = selected if selected.is_dir() else selected.parent
        profile = resolve_codegen_target_profile(
            project_dir=base_dir,
            current_file=(selected if selected.is_file() else None),
        )
        name, ok = QInputDialog.getText(
            self,
            self.tr("Новый файл"),
            self.tr("Имя файла:"),
            QLineEdit.EchoMode.Normal,
            profile.primary_filename,
        )
        if not ok:
            return
        self._submit_operation("create_file", selected, name=name, captured=captured)

    def _create_folder(self, selected: Path) -> None:
        captured = self._capture_operation(selected)
        if captured is None:
            return
        name, ok = QInputDialog.getText(
            self,
            self.tr("Новая папка"),
            self.tr("Имя папки:"),
            QLineEdit.EchoMode.Normal,
            "src",
        )
        if not ok:
            return
        self._submit_operation("create_folder", selected, name=name, captured=captured)

    def _rename_index(self, index: QModelIndex) -> None:
        path = self._index_path(index)
        if path is None or path == self._root:
            return
        captured = self._capture_operation(path)
        if captured is None:
            return
        name, ok = QInputDialog.getText(self, self.tr("Переименовать"), self.tr("Новое имя:"),
                                        QLineEdit.EchoMode.Normal, path.name)
        if ok:
            self._submit_operation("rename", path, name=name, captured=captured)

    def _delete_path(self, path: Path) -> None:
        if path == self._root:
            return
        captured = self._capture_operation(path)
        if captured is None:
            return
        confirm = QMessageBox.question(
            self,
            self.tr("В корзину"),
            self.tr("Переместить в системную корзину? Открытые документы останутся черновиками. Файлы можно восстановить через корзину ОС.") + f"\n\n{path}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        self._submit_operation("trash", path, captured=captured)

    def _delete_selected(self):
        path = self._index_path(self._selected_index())
        if path is not None:
            self._delete_path(path)

    def set_mutations_enabled(self, enabled: bool) -> None:
        self._mutations_enabled = bool(enabled)

    def _can_mutate(self) -> bool:
        return self._mutations_enabled and not self._operation_id and self._root is not None

    def _capture_operation(self, path):
        if not self._can_mutate():
            return None
        try:
            return self._operations.capture(self._root, path)
        except Exception as exc:
            self._show_operation_error(getattr(exc, "code", "io_error"), str(exc))
            return None

    def _submit_operation(self, operation, path, *, name="", captured=None):
        if not self._can_mutate():
            return
        try:
            plan = self._operations.prepare(self._root, operation, path, name=name, captured=captured)
            self._dispatcher.submit(plan, owner=self)
        except Exception as exc:
            self._show_operation_error(getattr(exc, "code", "io_error"), str(exc))
            return
        self._operation_id = plan.operation_id
        self._choose_root_btn.setEnabled(False)
        self._status = "running"
        self._update_operation_status()

    def cancel_file_operation(self):
        if self._operation_id:
            self._dispatcher.cancel(self._operation_id)

    def closeEvent(self, event):
        self.cancel_file_operation()
        super().closeEvent(event)

    @Slot(object)
    def _on_operation_completed(self, result):
        if result.plan.operation_id != self._operation_id:
            return
        self._operation_id = ""
        self._choose_root_btn.setEnabled(True)
        self._status = "completed" if result.success else ""
        self._update_operation_status()
        self.file_operation_completed.emit(result)
        if self._root == result.plan.root:
            self.refresh()
            if result.success and result.plan.destination is not None:
                self.select_path(result.plan.destination)
                if result.plan.operation == "create_file":
                    self.file_open_requested.emit(result.plan.destination)
        if not result.success and result.code != "cancelled":
            self._show_operation_error(result.code, result.error)

    def _show_operation_error(self, code, details):
        messages = {
            "invalid_name": self.tr("Укажите одно имя без пути, служебных символов и зарезервированных имён."),
            "dirty_buffer": self.tr("Сохраните или закройте изменённые документы перед удалением."),
            "destination_exists": self.tr("Файл или папка с таким именем уже существует."),
            "linked_path": self.tr("Операции через символические ссылки и junction запрещены."),
            "stale_path": self.tr("Файл или его родительская папка изменились. Повторите операцию."),
            "busy": self.tr("Другая файловая операция ещё выполняется."),
            "root_protected": self.tr("Корневую папку проводника нельзя переименовать или удалить."),
            "outside_root": self.tr("Путь находится вне корневой папки проводника."),
            "trash_failed": self.tr("Не удалось переместить в корзину. Проверьте исходную папку и корзину ОС."),
            "same_name": self.tr("Имя не изменилось."),
            "unsupported_entry": self.tr("Поддерживаются только обычные файлы и папки."),
            "unsupported_rename": self.tr("На этой системе недоступно переименование без перезаписи."),
            "stale_operation": self.tr("Файловая операция больше не активна. Повторите её."),
        }
        message = messages.get(code) or self.tr("Файловая операция не выполнена: {error}").format(error=details)
        notifications.warning(self, self.tr("Ошибка"), message)

    def _reveal_in_os(self, path: Path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path if path.is_dir() else path.parent)))
