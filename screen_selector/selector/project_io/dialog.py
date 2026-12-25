from __future__ import annotations

from ui_common import notifications

import logging
import shutil
from pathlib import Path
from typing import Callable

from PySide6.QtCore import (
    QCoreApplication,
    QFileSystemWatcher,
    QProcess,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QBrush, QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from screen_selector.capture.ui import capture_ui_tokens as tokens
from screen_selector.selector.application.project_name_prompt import ask_project_name
from screen_selector.selector.persistence.project_location import (
    free_project_name,
    project_file_is_occupied,
)

from .file_ops import (
    ProjectFileOperationError,
    duplicate_project,
    rename_project,
    restore_autosave,
)
from .graph_view import ProjectGraphView
from .history_store import ProjectHistoryStore, ProjectHistoryStoreError
from .metadata_store import (
    ProjectMetadataStore,
    ProjectMetadataStoreError,
    parse_tags_text,
)
from .minimap import ProjectMinimapWidget
from .models import (
    PROJECT_KIND_AUTOSAVE,
    PROJECT_KIND_CANONICAL,
    PROJECT_KIND_MISSING,
    PROJECT_KIND_UNKNOWN,
    PROJECT_KIND_WORKSPACE,
    PROJECT_STATUS_ERROR,
    ProjectEntry,
    ProjectScanResult,
)
from .project_graph import (
    ProjectGraph,
    ProjectGraphError,
    build_project_graph,
    export_graphml,
    export_project_graph_html,
    export_project_graph_json,
)
from .scanner import ProjectScanner
from .library import ProjectLibrary
from .table_model import ENTRY_ROLE, ProjectTableModel

logger = logging.getLogger(__name__)

OpenHandler = Callable[[str], bool]
SaveHandler = Callable[[str], bool]
ProjectOperationBlocker = Callable[[str, str], str | None]


class ProjectManagerDialog(QDialog):
    def __init__(
        self,
        *,
        default_project_dir: str,
        history_store: ProjectHistoryStore | None = None,
        metadata_store: ProjectMetadataStore | None = None,
        library: ProjectLibrary | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.default_project_dir = str(default_project_dir or "")
        self.library = library or ProjectLibrary(self.default_project_dir)
        self.history_store = history_store or ProjectHistoryStore()
        self.metadata_store = metadata_store or ProjectMetadataStore()
        self._open_handler: OpenHandler | None = None
        self._save_handler: SaveHandler | None = None
        self._project_operation_blocker: ProjectOperationBlocker | None = None
        self._scan_result = ProjectScanResult(self.default_project_dir, ())
        self._scanner: ProjectScanner | None = None
        self._history_entries: tuple[ProjectEntry, ...] = ()
        self._current_entry: ProjectEntry | None = None
        self._selected_tree: QTreeView | None = None
        self._current_graph: ProjectGraph | None = None
        self._projects_model = ProjectTableModel(self)
        self._history_model = ProjectTableModel(self)
        self._autosave_model = ProjectTableModel(self)
        self._problem_model = ProjectTableModel(self)
        self._projects_proxy = _make_proxy(self._projects_model, self)
        self._history_proxy = _make_proxy(self._history_model, self)
        self._autosave_proxy = _make_proxy(self._autosave_model, self)
        self._problem_proxy = _make_proxy(self._problem_model, self)
        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._schedule_watch_refresh)
        self._watcher.directoryChanged.connect(self._schedule_watch_refresh)
        self._watch_refresh_timer = QTimer(self)
        self._watch_refresh_timer.setSingleShot(True)
        self._watch_refresh_timer.setInterval(450)
        self._watch_refresh_timer.timeout.connect(self.refresh)
        self.setWindowTitle(self.tr("Менеджер проектов"))
        self.resize(1280, 760)
        self._init_ui()
        self.refresh()

    def set_operation_handlers(
        self,
        *,
        open_project: OpenHandler,
        save_project: SaveHandler,
        project_operation_blocker: ProjectOperationBlocker | None = None,
    ) -> None:
        self._open_handler = open_project
        self._save_handler = save_project
        self._project_operation_blocker = project_operation_blocker

    def _new_scanner(self, root: str = "") -> ProjectScanner:
        return self.library.scanner(
            root or self.root_dir_edit.text().strip() or self.default_project_dir,
            metadata_store=self.metadata_store,
        )

    def refresh(self) -> None:
        selected_path = self._current_entry.path if self._current_entry else ""
        selected_tree = self._selected_tree
        root = self.root_dir_edit.text().strip() or self.default_project_dir
        if not _same_file_path(root, self._scan_result.root_dir):
            selected_path = ""
            selected_tree = None
        scanner = self._new_scanner(root)
        self._scanner = scanner
        scan_metadata_error = False
        try:
            self._scan_result = self.library.include_workspaces(scanner.scan())
            if (
                self._scan_result.has_more
                and selected_path
                and selected_tree
                in (self.projects_tree, self.autosave_tree, self.problem_tree)
                and not any(
                    _same_file_path(entry.path, selected_path)
                    for entry in self._scan_result.entries
                )
            ):
                selected_entry = scanner.entry_from_path(selected_path, source="scan")
                if selected_entry.kind not in (
                    PROJECT_KIND_MISSING,
                    PROJECT_KIND_UNKNOWN,
                ):
                    self._scan_result = ProjectScanResult(
                        root_dir=self._scan_result.root_dir,
                        entries=(*self._scan_result.entries, selected_entry),
                        errors=self._scan_result.errors,
                        next_offset=self._scan_result.next_offset,
                        total_candidates=self._scan_result.total_candidates,
                    )
        except ProjectMetadataStoreError as exc:
            scan_metadata_error = True
            logger.error(
                "Could not load selector project metadata for manager dialog: %s",
                exc,
                exc_info=True,
            )
            notifications.critical(
                self,
                self.tr("Ошибка метаданных проектов"),
                str(exc),
            )
            self._scan_result = ProjectScanResult(root, (), (str(exc),))
        except Exception as exc:
            logger.error(
                "Unexpected Project Manager scan failure: %s",
                exc,
                exc_info=True,
            )
            notifications.critical(
                self,
                self.tr("Ошибка сканирования проектов"),
                self.tr("Не удалось просканировать проекты:\n{error}").format(
                    error=str(exc)
                ),
            )
            self._scan_result = ProjectScanResult(root, (), (str(exc),))
        if scan_metadata_error:
            self._history_entries = ()
            self._populate_trees()
            self._restore_refreshed_selection(selected_path, selected_tree)
            return
        try:
            self._history_entries = scanner.history_entries(self.history_store)
        except (ProjectHistoryStoreError, ProjectMetadataStoreError) as exc:
            logger.error("Could not load project history for manager dialog: %s", exc)
            notifications.critical(
                self,
                self.tr("Ошибка истории проектов"),
                str(exc),
            )
            self._history_entries = ()
        self._populate_trees()
        self._restore_refreshed_selection(selected_path, selected_tree)

    def load_more(self) -> None:
        root = self.root_dir_edit.text().strip() or self.default_project_dir
        if not _same_file_path(root, self._scan_result.root_dir):
            self.refresh()
            return
        if self._scanner is None or not self._scan_result.has_more:
            return
        selected_path = self._current_entry.path if self._current_entry else ""
        selected_tree = self._selected_tree
        try:
            page = self._scanner.scan_next()
        except Exception as exc:
            logger.error("Could not continue Project Manager scan: %s", exc, exc_info=True)
            notifications.critical(
                self,
                self.tr("Ошибка сканирования проектов"),
                self.tr("Не удалось продолжить сканирование:\n{error}").format(
                    error=str(exc)
                ),
            )
            return
        entries_by_path = {
            _path_key(entry.path): entry for entry in self._scan_result.entries
        }
        entries_by_path.update(
            (_path_key(entry.path), entry) for entry in page.entries
        )
        self._scan_result = ProjectScanResult(
            root_dir=page.root_dir,
            entries=tuple(entries_by_path.values()),
            errors=(*self._scan_result.errors, *page.errors),
            next_offset=page.next_offset,
            total_candidates=page.total_candidates,
        )
        self._populate_trees()
        self._restore_refreshed_selection(selected_path, selected_tree)

    def _init_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(*tokens.MARGINS)
        root.setSpacing(tokens.SPACING)

        top_row = QHBoxLayout()
        top_row.setSpacing(tokens.SPACING)
        self.home_btn = QPushButton(self.tr("Все проекты"), self)
        self.home_btn.setObjectName("projectManagerHomeButton")
        self.home_btn.clicked.connect(lambda: self.browse_directory(self.library.projects_root))
        top_row.addWidget(self.home_btn)
        top_row.addWidget(QLabel(self.tr("Папка проектов:"), self), 0)
        self.root_dir_edit = QLineEdit(self.default_project_dir, self)
        self.root_dir_edit.returnPressed.connect(self.refresh)
        top_row.addWidget(self.root_dir_edit, 1)
        self.browse_root_btn = QPushButton(self.tr("Выбрать..."), self)
        self.browse_root_btn.clicked.connect(self._browse_root_dir)
        top_row.addWidget(self.browse_root_btn, 0)
        self.refresh_btn = QPushButton(self.tr("Обновить"), self)
        self.refresh_btn.clicked.connect(self.refresh)
        top_row.addWidget(self.refresh_btn, 0)
        root.addLayout(top_row)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(tokens.SPACING)
        filter_row.addWidget(QLabel(self.tr("Фильтр:"), self), 0)
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText(
            self.tr("Имя, путь, роль, статус, ошибка или тег")
        )
        self.search_edit.textChanged.connect(self._set_filter_text)
        filter_row.addWidget(self.search_edit, 1)
        self.watch_status_label = QLabel(self)
        self.watch_status_label.setTextFormat(Qt.TextFormat.PlainText)
        filter_row.addWidget(self.watch_status_label, 0)
        self.load_more_btn = QPushButton(self.tr("Продолжить поиск"), self)
        self.load_more_btn.setObjectName("projectManagerLoadMoreButton")
        self.load_more_btn.clicked.connect(self.load_more)
        self.load_more_btn.hide()
        filter_row.addWidget(self.load_more_btn, 0)
        root.addLayout(filter_row)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        root.addWidget(splitter, 1)

        self.tabs = QTabWidget(splitter)
        self.projects_tree = self._make_tree(self._projects_proxy)
        self.autosave_tree = self._make_tree(self._autosave_proxy)
        self.problem_tree = self._make_tree(self._problem_proxy)
        self.tabs.addTab(self.projects_tree, self.tr("Проекты"))
        self.tabs.addTab(self.autosave_tree, self.tr("Автосейвы"))
        self.tabs.addTab(self.problem_tree, self.tr("Проблемные"))
        splitter.addWidget(self.tabs)

        right_panel = QWidget(splitter)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(tokens.SPACING, 0, 0, 0)
        right_layout.setSpacing(tokens.SPACING)

        self.right_tabs = QTabWidget(right_panel)
        right_layout.addWidget(self.right_tabs, 1)

        map_tab = QWidget(self.right_tabs)
        self.map_tab = map_tab
        map_tab_layout = QVBoxLayout(map_tab)
        map_tab_layout.setContentsMargins(0, 0, 0, 0)
        map_tab_layout.setSpacing(tokens.SPACING)

        history_group = QGroupBox(self.tr("История"), map_tab)
        history_layout = QVBoxLayout(history_group)
        history_layout.setContentsMargins(*tokens.MARGINS)
        history_layout.setSpacing(tokens.SPACING)
        self.history_tree = self._make_tree(self._history_proxy)
        self.history_tree.setMinimumHeight(132)
        history_layout.addWidget(self.history_tree, 1)
        map_tab_layout.addWidget(history_group, 0)

        map_group = QGroupBox(self.tr("Миникарта проекта"), map_tab)
        map_layout = QVBoxLayout(map_group)
        map_layout.setContentsMargins(*tokens.MARGINS)
        map_layout.setSpacing(tokens.SPACING)
        self.graph_tabs = QTabWidget(map_group)
        self.graph_view = ProjectGraphView(self.graph_tabs)
        self.minimap = ProjectMinimapWidget(map_group)
        self.minimap.project_activated.connect(self._open_path_from_minimap)
        self.graph_tabs.addTab(self.graph_view, self.tr("Граф"))
        self.graph_tabs.addTab(self.minimap, self.tr("Дерево"))
        map_layout.addWidget(self.graph_tabs, 1)
        map_tab_layout.addWidget(map_group, 1)

        details_tab = QWidget(self.right_tabs)
        self.details_tab = details_tab
        details_tab_layout = QVBoxLayout(details_tab)
        details_tab_layout.setContentsMargins(0, 0, 0, 0)
        details_tab_layout.setSpacing(tokens.SPACING)

        details_group = QGroupBox(self.tr("Детали"), details_tab)
        details_layout = QVBoxLayout(details_group)
        details_layout.setContentsMargins(*tokens.MARGINS)
        details_layout.setSpacing(tokens.SPACING)
        self.details_label = QLabel(details_group)
        self.details_label.setTextFormat(Qt.TextFormat.PlainText)
        self.details_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.details_label.setWordWrap(True)
        details_layout.addWidget(self.details_label)

        self.diagnostics_list = QListWidget(details_group)
        self.diagnostics_list.setMinimumHeight(72)
        details_layout.addWidget(self.diagnostics_list)

        metadata_row = QHBoxLayout()
        metadata_row.setSpacing(tokens.SPACING)
        metadata_row.addWidget(QLabel(self.tr("Теги:"), details_group), 0)
        self.tags_edit = QLineEdit(details_group)
        self.tags_edit.setPlaceholderText(self.tr("tag1, tag2"))
        metadata_row.addWidget(self.tags_edit, 1)
        self.save_metadata_btn = QPushButton(
            self.tr("Сохранить метаданные"), details_group
        )
        self.save_metadata_btn.clicked.connect(self._save_current_metadata)
        metadata_row.addWidget(self.save_metadata_btn, 0)
        details_layout.addLayout(metadata_row)

        self.notes_edit = QPlainTextEdit(details_group)
        self.notes_edit.setPlaceholderText(self.tr("Заметки по проекту"))
        self.notes_edit.setMaximumHeight(86)
        details_layout.addWidget(self.notes_edit)
        details_tab_layout.addWidget(details_group, 1)

        actions_group = QGroupBox(self.tr("Действия"), details_tab)
        actions_layout = QHBoxLayout(actions_group)
        actions_layout.setContentsMargins(*tokens.MARGINS)
        actions_layout.setSpacing(tokens.SPACING)
        self.save_new_btn = self._action_button(
            self.tr("Сохранить как новый"),
            self._save_current_as_new,
        )
        self.browse_file_btn = self._action_button(
            self.tr("Выбрать файл..."),
            self._browse_project_file,
        )
        self.clear_missing_history_btn = self._action_button(
            self.tr("Очистить пропавшие"),
            self._clear_missing_history,
        )
        buttons = [
            self.save_new_btn,
            self.browse_file_btn,
            self.clear_missing_history_btn,
        ]
        for button in buttons:
            actions_layout.addWidget(button, 0)
        actions_layout.addStretch(1)
        details_tab_layout.addWidget(actions_group, 0)

        self.right_tabs.addTab(map_tab, self.tr("Миникарта проекта"))
        self.right_tabs.addTab(details_tab, self.tr("Детали"))
        splitter.addWidget(right_panel)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Close,
            self,
        )
        self.open_btn = QPushButton(self.tr("Загрузить выбранный в селектор"), self)
        self.open_btn.setToolTip(
            self.tr("Открывает выбранный проект в основном окне селектора.")
        )
        self.open_btn.clicked.connect(self._open_current)
        self.button_box.addButton(
            self.open_btn,
            QDialogButtonBox.ButtonRole.ActionRole,
        )
        self.button_box.rejected.connect(self.reject)
        root.addWidget(self.button_box)

    def _make_tree(self, model: QSortFilterProxyModel) -> QTreeView:
        tree = QTreeView(self)
        tree.setModel(model)
        tree.setRootIsDecorated(False)
        tree.setAlternatingRowColors(True)
        tree.setUniformRowHeights(True)
        tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tree.selectionModel().currentChanged.connect(
            lambda current, _previous, tree=tree: self._on_tree_selection(
                tree,
                current,
            )
        )
        tree.customContextMenuRequested.connect(
            lambda pos, tree=tree: self._show_project_context_menu(tree, pos)
        )
        tree.doubleClicked.connect(lambda _index: self._open_current())
        return tree

    def _action_button(self, text: str, callback) -> QPushButton:
        button = QPushButton(text, self)
        button.clicked.connect(callback)
        return button

    def _set_filter_text(self, text: str) -> None:
        for proxy in (
            self._projects_proxy,
            self._history_proxy,
            self._autosave_proxy,
            self._problem_proxy,
        ):
            proxy.setFilterFixedString(str(text or ""))
        self._select_first_available()

    def _populate_trees(self) -> None:
        project_entries = [
            entry
            for entry in self._scan_result.entries
            if entry.kind in {PROJECT_KIND_CANONICAL, PROJECT_KIND_WORKSPACE} and not entry.is_problem
        ]
        autosave_entries = [
            entry
            for entry in self._scan_result.entries
            if entry.kind == PROJECT_KIND_AUTOSAVE
        ]
        problem_entries = list(self._scan_result.problem_entries)
        problem_entries.extend(
            entry
            for entry in self._history_entries
            if entry.kind == PROJECT_KIND_MISSING
        )

        self._projects_model.set_entries(project_entries)
        self._history_model.set_entries(self._history_entries)
        self._autosave_model.set_entries(autosave_entries)
        self._problem_model.set_entries(problem_entries)

        for tree in (
            self.projects_tree,
            self.history_tree,
            self.autosave_tree,
            self.problem_tree,
        ):
            for column in range(tree.model().columnCount()):
                tree.resizeColumnToContents(column)
        self._reset_watcher(
            self.root_dir_edit.text().strip() or self.default_project_dir
        )
        self.load_more_btn.setVisible(self._scan_result.has_more)
        if self._scan_result.errors:
            self.watch_status_label.setText(self.tr("Ошибка сканирования"))
            self.watch_status_label.setToolTip("\n".join(self._scan_result.errors))
        elif self._scan_result.has_more:
            self.watch_status_label.setText(
                self.tr("Проверено файлов: {count} из {total}").format(
                    count=self._scan_result.next_offset,
                    total=self._scan_result.total_candidates,
                )
            )
            self.watch_status_label.setToolTip(
                self.tr("Нажмите «Продолжить поиск» для следующей порции.")
            )
        else:
            self.watch_status_label.setToolTip("")

    def _restore_refreshed_selection(
        self, path: str, preferred_tree: QTreeView | None
    ) -> None:
        if path and self._select_entry_path(path, preferred_tree=preferred_tree):
            return
        self._select_first_available()

    def _select_first_available(self) -> None:
        for tree in (
            self.projects_tree,
            self.history_tree,
            self.autosave_tree,
            self.problem_tree,
        ):
            if tree.model().rowCount() > 0:
                self._activate_tree_container(tree)
                tree.setCurrentIndex(tree.model().index(0, 0))
                return
        self._selected_tree = None
        self._set_current_entry(None)

    def _select_entry_path(
        self, path: str, *, preferred_tree: QTreeView | None = None
    ) -> bool:
        trees = [
            self.projects_tree,
            self.history_tree,
            self.autosave_tree,
            self.problem_tree,
        ]
        if preferred_tree in trees:
            trees.remove(preferred_tree)
            trees.insert(0, preferred_tree)
        for tree in trees:
            model = tree.model()
            for row in range(model.rowCount()):
                index = model.index(row, 0)
                entry = index.data(ENTRY_ROLE)
                if isinstance(entry, ProjectEntry) and _same_file_path(
                    entry.path,
                    path,
                ):
                    self._activate_tree_container(tree)
                    tree.setCurrentIndex(index)
                    return True
        return False

    def _activate_tree_container(self, tree: QTreeView) -> None:
        for index in range(self.tabs.count()):
            if self.tabs.widget(index) is tree:
                self.tabs.setCurrentWidget(tree)
                return
        if tree is self.history_tree:
            self.right_tabs.setCurrentWidget(self.map_tab)

    def _on_tree_selection(self, tree: QTreeView, index) -> None:
        if not index.isValid():
            return
        self._selected_tree = tree
        for other in (
            self.projects_tree,
            self.history_tree,
            self.autosave_tree,
            self.problem_tree,
        ):
            if other is not tree:
                other.clearSelection()
        entry = index.data(ENTRY_ROLE)
        self._set_current_entry(entry if isinstance(entry, ProjectEntry) else None)

    def _show_project_context_menu(self, tree: QTreeView, pos) -> None:
        index = tree.indexAt(pos)
        if not index.isValid():
            return
        entry = index.data(ENTRY_ROLE)
        if not isinstance(entry, ProjectEntry):
            return

        tree.setCurrentIndex(index)
        self._set_current_entry(entry)

        has_existing_path = bool(entry.path and Path(entry.path).exists())
        is_regular_project = entry.kind == PROJECT_KIND_CANONICAL
        is_autosave = entry.kind == PROJECT_KIND_AUTOSAVE
        has_graph = self._current_graph is not None

        menu = QMenu(tree)
        self._add_context_action(
            menu,
            self.tr("Открыть"),
            self._open_current,
            enabled=bool(entry.open_path) or entry.kind == PROJECT_KIND_WORKSPACE,
        )
        self._add_context_action(
            menu,
            self.tr("Сохранить сюда"),
            self._save_current_here,
            enabled=_can_save_to_entry(entry),
        )
        menu.addSeparator()
        self._add_context_action(
            menu,
            self.tr("Дублировать"),
            self._duplicate_current,
            enabled=is_regular_project and has_existing_path,
        )
        self._add_context_action(
            menu,
            self.tr("Переименовать"),
            self._rename_current,
            enabled=is_regular_project and has_existing_path,
        )
        self._add_context_action(
            menu,
            self.tr("Восстановить автосейв"),
            self._restore_autosave,
            enabled=is_autosave and has_existing_path,
        )
        menu.addSeparator()
        self._add_context_action(
            menu,
            self.tr("Открыть папку"),
            self._open_folder,
            enabled=has_existing_path,
        )
        self._add_context_action(
            menu,
            self.tr("Открыть в VS Code"),
            self._open_in_vscode,
            enabled=has_existing_path,
        )
        menu.addSeparator()
        self._add_context_action(
            menu,
            self.tr("Экспорт GraphML"),
            self._export_graphml,
            enabled=has_graph,
        )
        self._add_context_action(
            menu,
            self.tr("Экспорт HTML"),
            self._export_html,
            enabled=has_graph,
        )
        self._add_context_action(
            menu,
            self.tr("Экспорт JSON-графа"),
            self._export_json,
            enabled=has_graph,
        )
        menu.addSeparator()
        self._add_context_action(
            menu,
            self.tr("Убрать из истории"),
            self._remove_from_history,
            enabled=True,
        )
        menu.exec(tree.viewport().mapToGlobal(pos))

    @staticmethod
    def _add_context_action(
        menu: QMenu,
        text: str,
        callback,
        *,
        enabled: bool,
    ) -> None:
        action = menu.addAction(text)
        action.setEnabled(enabled)
        action.triggered.connect(callback)

    def _set_current_entry(self, entry: ProjectEntry | None) -> None:
        self._current_entry = entry
        if entry is None:
            self.details_label.setText(self.tr("Проект не выбран."))
            self._populate_diagnostics(None)
            self._set_metadata_fields(None)
            self.minimap.set_map(None)
            self.graph_view.set_graph(None)
            self._current_graph = None
            self._update_action_state()
            return
        self.details_label.setText(self._details_text(entry))
        self._populate_diagnostics(entry)
        self._set_metadata_fields(entry)
        if entry.kind == PROJECT_KIND_WORKSPACE:
            self.details_label.setText(self.tr(
                "Рабочая папка: {name}\n{path}\n\nОткройте папку, чтобы выбрать проект разметки. "
                "Исходники и другие файлы остаются на своих местах."
            ).format(name=entry.name, path=entry.path))
            self.minimap.set_map(None)
            self.graph_view.set_graph(None)
            self._current_graph = None
            self._update_action_state()
            return
        scanner = self._new_scanner()
        self.minimap.set_map(
            scanner.build_project_map(entry, self._scan_result.entries)
        )
        self._current_graph = build_project_graph(
            selected=entry,
            entries=self._scan_result.entries,
            default_project_dir=(
                self.root_dir_edit.text().strip() or self.default_project_dir
            ),
        )
        self.graph_view.set_graph(self._current_graph)
        self._update_action_state()

    def _update_action_state(self) -> None:
        entry = self._current_entry
        has_entry = entry is not None
        can_open = bool(entry and (entry.open_path or entry.kind == PROJECT_KIND_WORKSPACE))
        self.open_btn.setText(self.tr("Просмотреть проекты") if entry and entry.kind == PROJECT_KIND_WORKSPACE
                              else self.tr("Открыть"))
        self.open_btn.setEnabled(can_open)
        self.save_new_btn.setEnabled(True)
        self.browse_file_btn.setEnabled(True)
        self.clear_missing_history_btn.setEnabled(True)
        self.save_metadata_btn.setEnabled(has_entry and bool(entry and entry.path))

    def _open_current(self) -> None:
        entry = self._current_entry
        if entry is None:
            return
        if entry.kind == PROJECT_KIND_WORKSPACE:
            self.browse_directory(entry.path)
            return
        path = entry.open_path
        if not path:
            notifications.critical(
                self,
                self.tr("Проект не может быть открыт"),
                self._details_text(entry),
            )
            return
        self._open_project_path(path)

    def _open_path_from_minimap(self, path: str) -> None:
        if path and Path(path).is_absolute() and Path(path).exists():
            entry = self._new_scanner().entry_from_path(path)
            if entry.open_path:
                self._open_project_path(entry.open_path)

    def _open_project_path(self, path: str) -> None:
        if self._open_handler is None:
            logger.error("ProjectManagerDialog open handler is not configured.")
            notifications.critical(
                self,
                self.tr("Ошибка менеджера проектов"),
                self.tr("Обработчик открытия проекта не настроен."),
            )
            return
        if self._open_handler(path):
            self.accept()

    def _save_current_here(self) -> None:
        entry = self._current_entry
        if not _can_save_to_entry(entry):
            return
        answer = QMessageBox.question(
            self,
            self.tr("Перезаписать проект"),
            self.tr("Сохранить текущий проект в файл?\n{path}").format(path=entry.path),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._save_project_path(entry.path)

    def _save_current_as_new(self) -> None:
        path = Path(self.root_dir_edit.text().strip() or self.default_project_dir)
        project_name = ask_project_name(
            self,
            self.tr("Новый проект"),
            self.tr("Имя нового проекта:"),
            free_project_name(path),
        )
        if project_name is None:
            return
        project_json = path / project_name / f"{project_name}.json"
        if project_file_is_occupied(project_json):
            notifications.critical(
                self,
                self.tr("Проект уже существует"),
                self.tr("В этой папке уже есть проект:\n{path}").format(
                    path=str(project_json.parent)
                ),
            )
            return
        self._save_project_path(str(project_json))

    def _save_project_path(self, path: str) -> None:
        if self._save_handler is None:
            logger.error("ProjectManagerDialog save handler is not configured.")
            notifications.critical(
                self,
                self.tr("Ошибка менеджера проектов"),
                self.tr("Обработчик сохранения проекта не настроен."),
            )
            return
        if self._save_handler(path):
            self.refresh()

    def _set_metadata_fields(self, entry: ProjectEntry | None) -> None:
        enabled = bool(entry and entry.path)
        self.tags_edit.setEnabled(enabled)
        self.notes_edit.setEnabled(enabled)
        self.save_metadata_btn.setEnabled(enabled)
        self.tags_edit.blockSignals(True)
        self.notes_edit.blockSignals(True)
        try:
            self.tags_edit.setText(", ".join(entry.tags) if entry else "")
            self.notes_edit.setPlainText(entry.notes if entry else "")
        finally:
            self.notes_edit.blockSignals(False)
            self.tags_edit.blockSignals(False)

    def _populate_diagnostics(self, entry: ProjectEntry | None) -> None:
        self.diagnostics_list.clear()
        if entry is None:
            self.diagnostics_list.addItem(QListWidgetItem(self.tr("Проект не выбран.")))
            return
        if not entry.diagnostics:
            item = QListWidgetItem(self.tr("Диагностик нет."))
            item.setForeground(QBrush(QColor("#047857")))
            self.diagnostics_list.addItem(item)
            return
        for diagnostic in entry.diagnostics:
            text = "[{severity}] {code}: {message}".format(
                severity=diagnostic.severity,
                code=diagnostic.code,
                message=diagnostic.message,
            )
            item = QListWidgetItem(text)
            tooltip = "\n".join(
                part
                for part in (
                    diagnostic.path,
                    diagnostic.details,
                )
                if part
            )
            item.setToolTip(tooltip)
            if diagnostic.severity == "error":
                item.setForeground(QBrush(QColor("#b91c1c")))
            elif diagnostic.severity == "warning":
                item.setForeground(QBrush(QColor("#b45309")))
            self.diagnostics_list.addItem(item)

    def _save_current_metadata(self) -> None:
        entry = self._current_entry
        if entry is None:
            return
        target_path = entry.path
        try:
            self.metadata_store.set_metadata(
                target_path,
                tags=parse_tags_text(self.tags_edit.text()),
                notes=self.notes_edit.toPlainText(),
            )
        except ProjectMetadataStoreError as exc:
            logger.error(
                "Could not save selector project metadata: %s", exc, exc_info=True
            )
            notifications.critical(
                self,
                self.tr("Ошибка метаданных проектов"),
                str(exc),
            )
            return
        self.watch_status_label.setText(self.tr("Метаданные сохранены"))
        self.refresh()
        self._select_entry_path(target_path)

    def _duplicate_current(self) -> None:
        entry = self._current_entry
        if entry is None:
            return
        name = ask_project_name(
            self,
            self.tr("Дублировать проект"),
            self.tr("Имя копии проекта:"),
            f"{entry.name}_copy",
        )
        if name is None:
            return
        try:
            new_path = duplicate_project(entry, name)
            self.history_store.record_project(
                new_path, Path(new_path).stem, source="duplicate"
            )
        except (ProjectFileOperationError, ProjectHistoryStoreError) as exc:
            notifications.critical(self, self.tr("Ошибка дублирования"), str(exc))
            return
        self.refresh()

    def _rename_current(self) -> None:
        entry = self._current_entry
        if entry is None:
            return
        name = ask_project_name(
            self,
            self.tr("Переименовать проект"),
            self.tr("Новое имя проекта:"),
            entry.name,
        )
        if name is None:
            return
        try:
            self._require_project_operation_allowed("rename", entry.path)
            new_path = rename_project(entry, name)
            self.history_store.remove_project(entry.path)
            self.history_store.record_project(
                new_path, Path(new_path).stem, source="rename"
            )
        except (ProjectFileOperationError, ProjectHistoryStoreError) as exc:
            notifications.critical(self, self.tr("Ошибка переименования"), str(exc))
            return
        self.refresh()

    def _require_project_operation_allowed(
        self,
        operation: str,
        project_path: str,
    ) -> None:
        blocker = self._project_operation_blocker
        if blocker is None:
            return
        try:
            message = blocker(operation, project_path)
        except Exception as error:
            raise ProjectFileOperationError(
                QCoreApplication.translate(
                    "SelectorMessages",
                    "Не удалось проверить фоновые операции проекта: {error}",
                ).format(error=error)
            ) from error
        if message:
            raise ProjectFileOperationError(str(message))

    def _restore_autosave(self) -> None:
        entry = self._current_entry
        if entry is None:
            return
        name = ask_project_name(
            self,
            self.tr("Восстановить автосейв"),
            self.tr("Имя восстановленного проекта:"),
            "restored_autosave",
        )
        if name is None:
            return
        try:
            new_path = restore_autosave(
                entry,
                name,
                self.root_dir_edit.text().strip() or self.default_project_dir,
            )
            self.history_store.record_project(
                new_path, Path(new_path).stem, source="restore"
            )
        except (ProjectFileOperationError, ProjectHistoryStoreError) as exc:
            notifications.critical(self, self.tr("Ошибка восстановления"), str(exc))
            return
        self.refresh()

    def _open_folder(self) -> None:
        entry = self._current_entry
        if entry is None:
            return
        path = Path(entry.path)
        folder = path.parent if path.is_file() else path
        if not folder.exists():
            notifications.critical(
                self,
                self.tr("Папка не найдена"),
                self.tr("Папка проекта не найдена:\n{path}").format(path=str(folder)),
            )
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _open_in_vscode(self) -> None:
        entry = self._current_entry
        if entry is None:
            return
        path = Path(entry.open_path or entry.path)
        workspace = path.parent if path.is_file() else path
        executable = shutil.which("codium") or shutil.which("code")
        if not executable:
            logger.error("Could not find codium/code executable for project open.")
            notifications.critical(
                self,
                self.tr("Редактор не найден"),
                self.tr(
                    "Не найден исполняемый файл codium или code в PATH. "
                    "Откройте папку проекта вручную или настройте PATH."
                ),
            )
            return
        if not QProcess.startDetached(executable, [str(workspace)]):
            logger.error(
                "Could not start external editor: %s %s", executable, workspace
            )
            notifications.critical(
                self,
                self.tr("Ошибка запуска редактора"),
                self.tr("Не удалось открыть проект в редакторе:\n{path}").format(
                    path=str(workspace)
                ),
            )

    def _export_graphml(self) -> None:
        graph = self._current_graph
        if graph is None:
            return
        default_path = self._default_export_path(".graphml")
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            self.tr("Экспорт GraphML"),
            default_path,
            self.tr("GraphML Files (*.graphml);;All Files (*)"),
        )
        if not file_path:
            return
        try:
            written = export_graphml(graph, file_path)
        except ProjectGraphError as exc:
            notifications.critical(self, self.tr("Ошибка экспорта GraphML"), str(exc))
            return
        notifications.information(
            self,
            self.tr("GraphML экспортирован"),
            self.tr("Файл графа сохранен:\n{path}").format(path=written),
        )

    def _export_html(self) -> None:
        graph = self._current_graph
        if graph is None:
            return
        default_path = self._default_export_path(".project_graph.html")
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            self.tr("Экспорт HTML-графа"),
            default_path,
            self.tr("HTML Files (*.html);;All Files (*)"),
        )
        if not file_path:
            return
        try:
            written = export_project_graph_html(graph, file_path)
        except Exception as exc:
            logger.exception("Could not export project graph HTML: %s", file_path)
            notifications.critical(
                self,
                self.tr("Ошибка экспорта HTML"),
                self.tr("Не удалось сохранить HTML-граф:\n{error}").format(
                    error=str(exc)
                ),
            )
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(written))

    def _export_json(self) -> None:
        graph = self._current_graph
        if graph is None:
            return
        default_path = self._default_export_path(".project_graph.json")
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            self.tr("Экспорт JSON-графа"),
            default_path,
            self.tr("JSON Files (*.json);;All Files (*)"),
        )
        if not file_path:
            return
        try:
            written = export_project_graph_json(graph, file_path)
        except Exception as exc:
            logger.exception("Could not export project graph JSON: %s", file_path)
            notifications.critical(
                self,
                self.tr("Ошибка экспорта JSON-графа"),
                self.tr("Не удалось сохранить JSON-граф:\n{error}").format(
                    error=str(exc)
                ),
            )
            return
        notifications.information(
            self,
            self.tr("JSON-граф экспортирован"),
            self.tr("Файл графа сохранен:\n{path}").format(path=written),
        )

    def _default_export_path(self, suffix: str) -> str:
        entry = self._current_entry
        if entry is None:
            base_dir = Path(
                self.root_dir_edit.text().strip() or self.default_project_dir
            )
            return str(base_dir / f"project{suffix}")
        path = Path(entry.open_path or entry.path)
        base_dir = (
            path.parent if path.parent.exists() else Path(self.default_project_dir)
        )
        return str(base_dir / f"{path.stem}{suffix}")

    def _browse_project_file(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            self.tr("Открыть JSON проекта"),
            self.root_dir_edit.text().strip() or self.default_project_dir,
            self.tr("JSON Files (*.json);;All Files (*)"),
        )
        if not file_path:
            return
        entry = self._new_scanner().entry_from_path(file_path)
        if not entry.open_path:
            notifications.critical(
                self,
                self.tr("JSON не является открываемым проектом"),
                self._details_text(entry),
            )
            return
        self._open_project_path(entry.open_path)

    def _remove_from_history(self) -> None:
        entry = self._current_entry
        if entry is None:
            return
        try:
            self.history_store.remove_project(entry.path)
        except ProjectHistoryStoreError as exc:
            notifications.critical(self, self.tr("Ошибка истории проектов"), str(exc))
            return
        self.refresh()

    def _clear_missing_history(self) -> None:
        try:
            removed = self.history_store.clear_missing()
        except ProjectHistoryStoreError as exc:
            notifications.critical(self, self.tr("Ошибка истории проектов"), str(exc))
            return
        notifications.information(
            self,
            self.tr("История очищена"),
            self.tr("Удалено записей: {count}").format(count=removed),
        )
        self.refresh()

    def _browse_root_dir(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self,
            self.tr("Папка проектов"),
            self.root_dir_edit.text().strip() or self.default_project_dir,
        )
        if not directory:
            return
        self.browse_directory(directory)

    def browse_directory(self, directory: str) -> None:
        self.root_dir_edit.setText(directory)
        self.search_edit.clear()
        self.tabs.setCurrentWidget(self.projects_tree)
        self.refresh()

    def _schedule_watch_refresh(self, path: str) -> None:
        logger.info("Project Manager watcher noticed change: %s", path)
        self.watch_status_label.setText(self.tr("Изменения обнаружены..."))
        self._watch_refresh_timer.start()

    def _reset_watcher(self, root_dir: str) -> None:
        existing_files = list(self._watcher.files())
        existing_dirs = list(self._watcher.directories())
        if existing_files:
            self._watcher.removePaths(existing_files)
        if existing_dirs:
            self._watcher.removePaths(existing_dirs)

        root = Path(root_dir).expanduser()
        dirs: list[str] = []
        files: list[str] = []
        if root.exists() and root.is_dir():
            dirs.append(str(root))
        for entry in self._scan_result.entries:
            path = Path(entry.path)
            if path.exists() and path.is_file():
                files.append(str(path))
                parent = str(path.parent)
                if parent not in dirs:
                    dirs.append(parent)
        watched = 0
        for path in dirs[:256]:
            if self._watcher.addPath(path):
                watched += 1
        for path in files[:512]:
            if self._watcher.addPath(path):
                watched += 1
        self.watch_status_label.setText(
            self.tr("Наблюдение: {count}").format(count=watched)
        )

    @staticmethod
    def _entry_tooltip(entry: ProjectEntry) -> str:
        lines = [
            entry.name,
            entry.path,
            f"role={entry.json_role or '-'}",
            f"status={entry.status}",
        ]
        if entry.issue:
            lines.append(f"issue={entry.issue}")
        if entry.linked_project_path:
            lines.append(f"linked={entry.linked_project_path}")
        return "\n".join(lines)

    @staticmethod
    def _details_text(entry: ProjectEntry) -> str:
        lines = [
            QCoreApplication.translate("SelectorMessages", "Проект: {name}").format(name=entry.name),
            QCoreApplication.translate("SelectorMessages", "Файл: {path}").format(path=entry.path),
            QCoreApplication.translate(
                "SelectorMessages",
                "Тип: {kind_label}",
            ).format(kind_label=_kind_label(entry)),
            f"JSON role: {entry.json_role or '-'}",
            QCoreApplication.translate(
                "SelectorMessages",
                "Статус: {status_label}",
            ).format(status_label=_status_label(entry)),
            QCoreApplication.translate(
                "SelectorMessages",
                "Элементы: {elements_count}",
            ).format(elements_count=entry.elements_count),
            QCoreApplication.translate(
                "SelectorMessages",
                "Связи: {edges_count}",
            ).format(edges_count=entry.edges_count),
            QCoreApplication.translate(
                "SelectorMessages",
                "Признаки: {features_count}",
            ).format(features_count=entry.features_count),
            f"Feature matches: {entry.feature_matches_count}",
            QCoreApplication.translate(
                "ProjectManagerDialog", "Эксперименты последовательностей: {count}"
            ).format(count=entry.sequence_experiments_count),
            f"Tree modules: {len(entry.tree_modules)}",
            f"Base screenshot: {entry.base_screenshot_ref or '-'}",
        ]
        if entry.issue:
            lines.append(QCoreApplication.translate(
                "SelectorMessages",
                "Ошибка/предупреждение: {issue}",
            ).format(issue=entry.issue))
        if entry.tags:
            lines.append(QCoreApplication.translate(
                "SelectorMessages",
                "Теги: {items}",
            ).format(items=', '.join(entry.tags)))
        if entry.notes:
            lines.append(QCoreApplication.translate(
                "SelectorMessages",
                "Заметки: {notes}",
            ).format(notes=entry.notes))
        if entry.diagnostics:
            lines.append(f"Diagnostics: {len(entry.diagnostics)}")
        if entry.linked_project_path:
            lines.append(QCoreApplication.translate(
                "SelectorMessages",
                "Связанный canonical project: {linked_project_path}",
            ).format(linked_project_path=entry.linked_project_path))
        if entry.open_path and entry.open_path != entry.path:
            lines.append(QCoreApplication.translate(
                "SelectorMessages",
                "Будет открыт: {open_path}",
            ).format(open_path=entry.open_path))
        return "\n".join(lines)


def _kind_label(entry: ProjectEntry) -> str:
    if entry.kind == PROJECT_KIND_CANONICAL:
        return "canonical"
    if entry.kind == PROJECT_KIND_AUTOSAVE:
        return "autosave"
    if entry.kind == PROJECT_KIND_MISSING:
        return "missing"
    return entry.kind


def _status_label(entry: ProjectEntry) -> str:
    if entry.status == PROJECT_STATUS_ERROR:
        return "error"
    if entry.issue:
        return f"{entry.status}: {entry.issue}"
    return entry.status


def _can_save_to_entry(entry: ProjectEntry | None) -> bool:
    if entry is None:
        return False
    # The next autosave would replace a project saved over the recovery copy.
    if entry.kind != PROJECT_KIND_CANONICAL:
        return False
    if entry.status == PROJECT_STATUS_ERROR:
        return False
    return bool(entry.path)


def _make_proxy(model: ProjectTableModel, parent) -> QSortFilterProxyModel:
    proxy = QSortFilterProxyModel(parent)
    proxy.setSourceModel(model)
    proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    proxy.setSortCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    proxy.setFilterKeyColumn(-1)
    proxy.setDynamicSortFilter(True)
    return proxy


def _same_file_path(left: str, right: str) -> bool:
    return _path_key(left) == _path_key(right)


def _path_key(path: str) -> str:
    text = str(path or "").strip()
    if not text:
        return ""
    try:
        return str(Path(text).expanduser().resolve(strict=False)).casefold()
    except Exception:
        logger.exception("Could not normalize Project Manager path: %s", text)
        return text.casefold()
