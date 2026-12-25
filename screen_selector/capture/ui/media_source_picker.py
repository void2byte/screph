"""Media source picker, project history and owned validation jobs."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from ui_common import notifications

import logging
from dataclasses import replace
from html import escape
from pathlib import Path
from queue import Empty, Queue
from threading import Event, Lock
from typing import Iterable, Optional
from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QT_TRANSLATE_NOOP,
    QSize,
    Qt,
    QThreadPool,
    QTimer,
)
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from runtime.qt_jobs import JobCancelled, JobResult, JobStatus, QtJobController
from screen_selector.capture.domain.media_source_history import (
    GLOBAL_MEDIA_SOURCE_PROJECT_KEY,
    MediaSourceHistoryStore,
    media_source_project_label,
)
from screen_selector.capture.domain.external_sources import (
    SOURCE_KIND_IMAGE_FILE,
    SOURCE_KIND_IMAGE_FOLDER,
    SOURCE_KIND_UNKNOWN,
    SOURCE_KIND_VIDEO_FILE,
    SOURCE_STATUS_ERROR,
    SOURCE_STATUS_MISSING,
    SOURCE_STATUS_PENDING,
    SOURCE_STATUS_SCANNING,
    SOURCE_STATUS_VALID,
    SOURCE_STATUS_WARNING,
    MediaSourceSpec,
    MediaSourceValidation,
    MediaSourceValidationCancelled,
    media_source_spec_from_path,
    normalize_media_source_specs,
    serialize_media_source_specs,
    validate_media_source_spec,
)
from . import capture_ui_tokens as tokens
from .source_thumbnails import (
    MEDIA_PICKER_ICON_SIZE,
    MediaSourceIconProvider,
    ThumbnailRunnable,
)
from .source_presentation import plain_tooltip_html


logger = logging.getLogger(__name__)


SUPPORTED_IMAGE_PATTERNS = "*.png *.jpg *.jpeg *.bmp"


SUPPORTED_VIDEO_PATTERNS = "*.mkv *.avi *.mp4 *.mov *.m4v *.webm *.mpeg *.mpg"


SUPPORTED_MEDIA_FILTER = QT_TRANSLATE_NOOP(
    "CaptureSourcePanel",
    "Поддерживаемые файлы ({patterns})",
)


MEDIA_PICKER_GRID_SIZE = QSize(140, 132)


class _ValidationUpdates:
    """Coalesce worker progress without retaining or signalling a Qt owner."""

    def __init__(self, revision: int) -> None:
        self.revision = revision
        self._lock = Lock()
        self._progress: dict[int, tuple[int, int]] = {}
        self._results: list[tuple[int, MediaSourceSpec, MediaSourceValidation]] = []

    def progress(self, row_id: int, scanned: int, found: int) -> None:
        with self._lock:
            self._progress[row_id] = scanned, found

    def result(self, row_id: int, spec: MediaSourceSpec, value: MediaSourceValidation) -> None:
        with self._lock:
            self._progress.pop(row_id, None)
            self._results.append((row_id, spec, value))

    def take(self):
        with self._lock:
            progress, self._progress = self._progress, {}
            results, self._results = self._results, []
            return progress, results


class _MediaSourcePickerDialog(QDialog):
    def __init__(
        self,
        start_directory: str,
        initial_sources: object = None,
        backend: str = "auto",
        history_store: MediaSourceHistoryStore | None = None,
        project_key: str = "",
        project_label: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._last_directory = start_directory or ""
        self._backend = backend or "auto"
        self._history_store = history_store or MediaSourceHistoryStore()
        self._project_key = project_key or GLOBAL_MEDIA_SOURCE_PROJECT_KEY
        self._project_label = project_label or media_source_project_label(None, "")
        self._sources: dict[int, MediaSourceSpec] = {}
        self._validations: dict[int, MediaSourceValidation] = {}
        self._next_row_id = 1
        self._validation_jobs = QtJobController(self)
        self._validation_jobs.finished.connect(self._on_validation_finished)
        self._validation_revision = 0
        self._validation_updates: _ValidationUpdates | None = None
        self._pending_validation = False
        self._closed = Event()
        self.destroyed.connect(self._closed.set)
        self._thumbnail_cancelled = Event()
        self._thumbnail_results: Queue = Queue(maxsize=64)
        self._updates_timer = QTimer(self)
        self._updates_timer.setInterval(100)
        self._updates_timer.timeout.connect(self._drain_updates)
        self._icon_provider = MediaSourceIconProvider(MEDIA_PICKER_ICON_SIZE)
        self.setWindowTitle(self.tr("Выбрать файлы и папки"))
        self.resize(860, 520)
        self.setAcceptDrops(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(*tokens.MARGINS)
        layout.setSpacing(tokens.SPACING)

        content_layout = QHBoxLayout()
        content_layout.setSpacing(tokens.SPACING)
        layout.addLayout(content_layout, 1)

        self.history_group = QGroupBox(self.tr("История проекта"), self)
        self.history_group.setMinimumWidth(220)
        self.history_group.setMaximumWidth(280)
        history_layout = QVBoxLayout(self.history_group)
        history_layout.setContentsMargins(*tokens.MARGINS)
        history_layout.setSpacing(tokens.SPACING)

        self.history_project_label = QLabel(self._project_label, self.history_group)
        self.history_project_label.setWordWrap(True)
        history_layout.addWidget(self.history_project_label)

        self.history_list = QListWidget(self.history_group)
        self.history_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.history_list.currentItemChanged.connect(
            lambda _current, _previous: self._update_history_actions()
        )
        self.history_list.itemDoubleClicked.connect(
            lambda _item: self._load_selected_history_entry()
        )
        history_layout.addWidget(self.history_list, 1)

        history_actions = QHBoxLayout()
        history_actions.setSpacing(tokens.SPACING)
        self.history_load_btn = QPushButton(self.tr("Загрузить"), self.history_group)
        set_compact_icon(
            self.history_load_btn,
            self.tr("Загрузить источник из истории"),
            glyph="folder-open",
        )
        self.history_load_btn.clicked.connect(self._load_selected_history_entry)
        history_actions.addWidget(self.history_load_btn)
        self.history_remove_btn = QPushButton(self.tr("Удалить"), self.history_group)
        self.history_remove_btn.clicked.connect(self._remove_selected_history_entry)
        history_actions.addWidget(self.history_remove_btn)
        history_actions.addStretch(1)
        history_layout.addLayout(history_actions)

        content_layout.addWidget(self.history_group)

        self.source_list = QListWidget(self)
        self.source_list.setObjectName("mediaSourceIconList")
        self.source_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.source_list.setIconSize(MEDIA_PICKER_ICON_SIZE)
        self.source_list.setGridSize(MEDIA_PICKER_GRID_SIZE)
        self.source_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.source_list.setMovement(QListWidget.Movement.Static)
        self.source_list.setWordWrap(True)
        self.source_list.setSpacing(8)
        self.source_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.source_list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.source_list.itemSelectionChanged.connect(self._on_selection_changed)
        self._remove_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.source_list)
        self._remove_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        self._remove_shortcut.activated.connect(self._remove_selected)
        source_column = QVBoxLayout()
        source_column.setSpacing(tokens.SPACING)
        source_column.addWidget(self.source_list, 1)
        content_layout.addLayout(source_column, 1)

        self.placeholder_label = QLabel(
            self.tr("Перетащите файлы или папки сюда\nили используйте кнопки добавления"),
            self.source_list,
        )
        self.placeholder_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder_label.setStyleSheet("color: #64748b; font-size: 13px; font-weight: 500; text-align: center;")
        self.placeholder_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.selection_details = QLineEdit(self)
        self.selection_details.setObjectName("mediaSourceSelectionDetails")
        self.selection_details.setReadOnly(True)
        self.selection_details.setFrame(False)
        self.selection_details.setStyleSheet("QLineEdit { background: transparent; }")
        self.selection_details.hide()
        layout.addWidget(self.selection_details)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        layout.addWidget(self.summary_label)

        self.progress_bar = QProgressBar(self)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)

        actions_layout = QHBoxLayout()
        actions_layout.setSpacing(tokens.SPACING)

        self.add_files_btn = QPushButton(self.tr("Добавить файлы"), self)
        set_compact_icon(
            self.add_files_btn, self.tr("Добавить файлы"), glyph="file-add"
        )
        self.add_files_btn.clicked.connect(self._add_files)
        actions_layout.addWidget(self.add_files_btn)

        self.add_folder_btn = QPushButton(self.tr("Добавить папку"), self)
        set_compact_icon(
            self.add_folder_btn, self.tr("Добавить папку"), glyph="folder-add"
        )
        self.add_folder_btn.clicked.connect(self._add_folder)
        actions_layout.addWidget(self.add_folder_btn)

        self.remove_btn = QPushButton(self.tr("Убрать"), self)
        set_compact_icon(
            self.remove_btn,
            self.tr("Убрать выбранные источники из списка"),
            glyph="remove",
        )
        self.remove_btn.clicked.connect(self._remove_selected)
        actions_layout.addWidget(self.remove_btn)

        self.clear_btn = QPushButton(self.tr("Очистить"), self)
        self.clear_btn.clicked.connect(self._clear_sources)
        actions_layout.addWidget(self.clear_btn)

        self.revalidate_btn = QPushButton(self.tr("Повторить проверку"), self)
        set_compact_icon(
            self.revalidate_btn, self.tr("Повторить проверку файлов"), glyph="refresh"
        )
        self.revalidate_btn.clicked.connect(lambda: self._validate_rows())
        actions_layout.addWidget(self.revalidate_btn)

        actions_layout.addStretch(1)
        source_column.insertLayout(0, actions_layout)

        options_layout = QHBoxLayout()
        options_layout.setSpacing(tokens.SPACING)
        self.recursive_chk = QCheckBox(self.tr("Включая подпапки"), self)
        self.recursive_chk.toggled.connect(self._on_recursive_toggled)
        options_layout.addWidget(self.recursive_chk)
        self.ignore_unsupported_chk = QCheckBox(
            self.tr("Игнорировать неподдерживаемые файлы в папках"),
            self,
        )
        self.ignore_unsupported_chk.setChecked(True)
        self.ignore_unsupported_chk.toggled.connect(lambda _: self._validate_rows())
        options_layout.addWidget(self.ignore_unsupported_chk)
        options_layout.addStretch(1)
        layout.addLayout(options_layout)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

        self._apply_tooltips()

        self._refresh_history()
        self._add_specs(normalize_media_source_specs(initial_sources), validate=False)
        self._validate_rows()
        self._update_accept_state()
        self._updates_timer.start()

    def selected_sources(self) -> list[MediaSourceSpec]:
        return [
            spec
            for row_id, spec in self._sources.items()
            if self._validations.get(row_id) is not None
            and self._validations[row_id].is_usable
        ]

    def selected_paths(self) -> list[str]:
        return [spec.path for spec in self.selected_sources()]

    def accept(self) -> None:
        if self._closed.is_set() or self._validation_jobs.is_running or self._pending_validation:
            return
        sources = self.selected_sources()
        if not sources:
            return
        try:
            self._history_store.record_selection(
                self._project_key,
                self._project_label,
                sources,
            )
        except Exception as exc:
            notifications.critical(
                self,
                self.tr("Ошибка истории файлов"),
                self.tr("Не удалось сохранить выбор файлов.\n{error}").format(
                    error=str(exc)
                ),
            )
            return
        super().accept()

    def _refresh_history(self) -> None:
        self.history_project_label.setText(self._project_label)
        self.history_list.clear()

        history_entries = self._history_store.history(self._project_key)

        for entry in history_entries:
            specs = normalize_media_source_specs(entry.get("sources", []))
            if not specs:
                continue
            item = QListWidgetItem(str(entry.get("label") or ""))
            item.setData(Qt.ItemDataRole.UserRole + 1, serialize_media_source_specs(specs))
            tooltip = "\n".join(spec.path for spec in specs)
            item.setToolTip(plain_tooltip_html(tooltip))
            self.history_list.addItem(item)

        if self.history_list.count() > 0:
            self.history_list.setCurrentRow(0)
        self._update_history_actions()

    def _update_history_actions(self) -> None:
        has_selection = self.history_list.currentItem() is not None
        self.history_load_btn.setEnabled(has_selection)
        self.history_remove_btn.setEnabled(has_selection)

    def _load_selected_history_entry(self) -> None:
        item = self.history_list.currentItem()
        if item is None:
            return
        specs = normalize_media_source_specs(
            item.data(Qt.ItemDataRole.UserRole + 1) or []
        )
        if not specs:
            return
        self._replace_sources(specs, validate=True)

    def _remove_selected_history_entry(self) -> None:
        item = self.history_list.currentItem()
        if item is None:
            return
        sources = item.data(Qt.ItemDataRole.UserRole + 1)
        if not sources:
            return
        try:
            self._history_store.remove_history_entry(self._project_key, sources)
        except Exception as exc:
            notifications.critical(
                self,
                self.tr("Ошибка истории файлов"),
                self.tr("Не удалось сохранить выбор файлов.\n{error}").format(
                    error=str(exc)
                ),
            )
            return
        self._refresh_history()

    def _replace_sources(
        self,
        specs: Iterable[MediaSourceSpec],
        *,
        validate: bool,
    ) -> None:
        self._clear_sources()
        self._add_specs(specs, validate=validate)

    def _add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            self.tr("Добавить файлы"),
            self._last_directory,
            QCoreApplication.translate(
                "CaptureSourcePanel",
                SUPPORTED_MEDIA_FILTER,
            ).format(
                patterns=f"{SUPPORTED_IMAGE_PATTERNS} {SUPPORTED_VIDEO_PATTERNS}",
            )
            + ";;"
            + self.tr("Все файлы (*)"),
        )
        if paths:
            self._last_directory = str(Path(paths[0]).parent)
            self._add_specs(
                [media_source_spec_from_path(path) for path in paths],
                validate=True,
            )

    def _add_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            self.tr("Добавить папку с кадрами"),
            self._last_directory,
        )
        if path:
            self._last_directory = path
            self._add_specs(
                [
                    media_source_spec_from_path(
                        path,
                        recursive=self.recursive_chk.isChecked(),
                    )
                ],
                validate=True,
            )

    def _add_specs(
        self,
        specs: Iterable[MediaSourceSpec],
        *,
        validate: bool,
    ) -> None:
        existing = {
            spec.clip_id
            for spec in self._sources.values()
        }
        added_row_ids: list[int] = []
        for spec in normalize_media_source_specs(list(specs)):
            key = spec.clip_id
            if not spec.path or key in existing:
                continue
            row_id = self._next_row_id
            self._next_row_id += 1
            self._sources[row_id] = spec
            self._insert_source_row(row_id, spec)
            existing.add(key)
            added_row_ids.append(row_id)
            # Start background loading of the thumbnail
            self._queue_thumbnail_loading(row_id, spec)
        if validate and added_row_ids:
            self._validate_rows(added_row_ids)
        self._update_accept_state()

    def _insert_source_row(self, row_id: int, spec: MediaSourceSpec) -> None:
        item = QListWidgetItem(
            self._icon_provider.default_icon_for_spec(spec),
            self._source_item_text(
                spec,
                SOURCE_STATUS_PENDING,
                self.tr("Ожидает проверки"),
                "",
            ),
        )
        item.setData(Qt.ItemDataRole.UserRole, row_id)
        item.setData(Qt.ItemDataRole.UserRole + 1, SOURCE_STATUS_PENDING)
        item.setData(Qt.ItemDataRole.UserRole + 2, self.tr("Ожидает проверки"))
        item.setData(Qt.ItemDataRole.UserRole + 3, "")
        item.setToolTip(self._source_item_tooltip(spec, self.tr("Ожидает проверки"), ""))
        self.source_list.addItem(item)
        self._update_item_icon(row_id)

    def _remove_selected(self) -> None:
        rows = sorted(
            {self.source_list.row(item) for item in self.source_list.selectedItems()},
            reverse=True,
        )
        for row in rows:
            row_id = self._row_id_at(row)
            self._sources.pop(row_id, None)
            self._validations.pop(row_id, None)
            self.source_list.takeItem(row)
        self._update_accept_state()

    def _clear_sources(self) -> None:
        self._validation_revision += 1
        self._pending_validation = False
        self._validation_jobs.cancel("Source selection cleared.")
        self._thumbnail_cancelled.set()
        self._thumbnail_cancelled = Event()
        self._sources.clear()
        self._validations.clear()
        self.source_list.clear()
        self._update_accept_state()

    def _validate_rows(self, row_ids: Iterable[int] | None = None) -> None:
        if self._closed.is_set():
            return
        target_ids = list(self._sources if row_ids is None else row_ids)
        if not target_ids:
            return
        self._validation_revision += 1
        for row_id in target_ids:
            self._validations.pop(row_id, None)
        self._pending_validation = True
        if self._validation_jobs.is_running:
            self._validation_jobs.cancel("Source selection changed.")
        else:
            self._start_validation()
        self._update_accept_state()

    def _start_validation(self) -> None:
        self._pending_validation = False
        items = [
            (row_id, spec)
            for row_id, spec in self._sources.items()
            if row_id not in self._validations
        ]
        if not items:
            self._update_accept_state()
            return

        for row_id, _spec in items:
            self._set_row_status(row_id, SOURCE_STATUS_SCANNING, self.tr("Проверяется"), "")

        self.progress_bar.show()
        self.button_box.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)

        updates = _ValidationUpdates(self._validation_revision)
        self._validation_updates = updates
        backend = self._backend
        strict = not self.ignore_unsupported_chk.isChecked()
        closed = self._closed

        def execute(_request, token):
            def cancelled():
                return closed.is_set() or token.is_cancelled

            for row_id, spec in items:
                token.checkpoint()
                try:
                    validation = validate_media_source_spec(
                        spec,
                        backend=backend,
                        strict_folder_contents=strict,
                        progress=lambda scanned, found, row_id=row_id: updates.progress(
                            row_id, scanned, found
                        ),
                        cancelled=cancelled,
                    )
                except MediaSourceValidationCancelled as exc:
                    raise JobCancelled(str(exc)) from exc
                token.checkpoint()
                if closed.is_set():
                    raise JobCancelled("Source picker closed.")
                updates.result(row_id, spec, validation)

        self._validation_jobs.start("capture.validate_media_sources", execute)

    def _drain_updates(self) -> None:
        if self._closed.is_set():
            return
        updates = self._validation_updates
        if updates is not None:
            progress, results = updates.take()
            if updates.revision == self._validation_revision:
                for row_id, (scanned, found) in progress.items():
                    self._on_validation_progress(row_id, scanned, found)
                for row_id, original, validation in results:
                    if self._sources.get(row_id) == original:
                        self._on_validation_result(row_id, validation)
        for _ in range(64):
            try:
                row_id, key, image = self._thumbnail_results.get_nowait()
            except Empty:
                break
            self._on_thumbnail_ready(row_id, key, image)

    def _on_validation_progress(self, row_id: int, scanned: int, found: int) -> None:
        self._set_row_status(
            row_id,
            SOURCE_STATUS_SCANNING,
            self.tr("Проверяется"),
            self.tr("{scanned} файлов · {found} кадров").format(
                scanned=scanned,
                found=found,
            ),
        )

    def _on_validation_result(
        self,
        row_id: int,
        validation: MediaSourceValidation,
    ) -> None:
        if row_id not in self._sources:
            return
        previous_kind = self._sources[row_id].kind
        self._validations[row_id] = validation
        self._sources[row_id] = validation.spec
        if previous_kind != validation.spec.kind:
            self._queue_thumbnail_loading(row_id, validation.spec)
        self._set_row_status(
            row_id,
            validation.status,
            validation.message,
            validation.summary(),
        )
        self._update_accept_state()

    def _on_validation_finished(self, result: JobResult) -> None:
        if self._closed.is_set():
            return
        self._drain_updates()
        updates, self._validation_updates = self._validation_updates, None
        if (
            updates is not None
            and updates.revision == self._validation_revision
            and result.status is JobStatus.FAILED
        ):
            message = result.error.message if result.error else self.tr("Ошибка проверки")
            for row_id, spec in list(self._sources.items()):
                if row_id not in self._validations:
                    self._on_validation_result(
                        row_id,
                        MediaSourceValidation(spec=spec, status=SOURCE_STATUS_ERROR, message=message),
                    )
        if self._pending_validation:
            self._start_validation()
        self.progress_bar.setVisible(self._validation_jobs.is_running)
        self._update_accept_state()

    def _set_row_status(
        self,
        row_id: int,
        status: str,
        message: str,
        summary: str,
    ) -> None:
        row = self._row_for_id(row_id)
        if row < 0:
            return
        spec = self._sources.get(row_id)
        item = self.source_list.item(row)
        if spec is None or item is None:
            return
        item.setText(self._source_item_text(spec, status, message, summary))
        self._update_item_icon(row_id)
        item.setToolTip(self._source_item_tooltip(spec, message, summary))
        item.setForeground(self._status_color(status))
        item.setData(Qt.ItemDataRole.UserRole + 1, status)
        item.setData(Qt.ItemDataRole.UserRole + 2, message)
        item.setData(Qt.ItemDataRole.UserRole + 3, summary)
        if item.isSelected():
            self._update_selection_details()

    def _update_accept_state(self) -> None:
        if hasattr(self, "placeholder_label") and self.placeholder_label is not None:
            self.placeholder_label.setVisible(not bool(self._sources))
        usable_count = sum(
            1 for validation in self._validations.values() if validation.is_usable
        )
        error_count = sum(
            1
            for validation in self._validations.values()
            if validation.status in {SOURCE_STATUS_ERROR, SOURCE_STATUS_MISSING}
        )
        scanning = self._validation_jobs.is_running or self._pending_validation
        if scanning:
            text = self.tr("Проверка источников…")
        elif not self._sources:
            text = self.tr("Источники не выбраны")
        elif usable_count:
            text = self.tr("{usable} готово, ошибок: {errors}").format(
                usable=usable_count,
                errors=error_count,
            )
        else:
            text = self.tr("Нет источников с доступными кадрами")
        self.summary_label.setText(text)
        self.remove_btn.setEnabled(bool(self.source_list.selectedItems()))
        self.clear_btn.setEnabled(bool(self._sources))
        self.revalidate_btn.setEnabled(bool(self._sources) and not scanning)
        ok_button = self.button_box.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setEnabled(bool(usable_count) and not scanning)

    def _row_for_id(self, row_id: int) -> int:
        for row in range(self.source_list.count()):
            if self._row_id_at(row) == row_id:
                return row
        return -1

    def _row_id_at(self, row: int) -> int:
        item = self.source_list.item(row)
        if item is None:
            return -1
        row_id = item.data(Qt.ItemDataRole.UserRole)
        return -1 if row_id is None else int(row_id)

    def _source_item_text(
        self,
        spec: MediaSourceSpec,
        status: str,
        message: str,
        summary: str,
    ) -> str:
        # UX: Keep only the file or folder name for a clean grid
        return Path(spec.path).name or spec.path

    def _source_item_tooltip(
        self,
        spec: MediaSourceSpec,
        message: str,
        summary: str,
    ) -> str:
        # UX: Structured, attractive HTML tooltip without duplication
        kind_text = self._kind_label(spec.kind)
        status_text = str(message or "").strip()

        parts = [
            self.tr("<b>Путь:</b> {path}").format(path=escape(spec.path)),
            self.tr("<b>Тип:</b> {kind}").format(kind=escape(kind_text)),
            self.tr("<b>Статус:</b> {status}").format(status=escape(status_text)),
        ]

        normalized_summary = str(summary or "").strip()
        if normalized_summary and normalized_summary != status_text:
            parts.append(
                self.tr("<b>Информация:</b> {summary}").format(
                    summary=escape(normalized_summary),
                )
            )

        return "<qt>" + "<br>".join(parts) + "</qt>"

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        event.ignore()

    def dropEvent(self, event) -> None:
        urls = event.mimeData().urls()
        paths = [url.toLocalFile() for url in urls if url.isLocalFile()]
        specs = []
        for path in paths:
            path_obj = Path(path)
            specs.append(
                media_source_spec_from_path(
                    path,
                    recursive=self.recursive_chk.isChecked()
                    if path_obj.is_dir()
                    else False,
                )
            )
        self._add_specs(specs, validate=True)
        event.acceptProposedAction()

    def closeEvent(self, event) -> None:
        self._stop_jobs()
        super().closeEvent(event)

    def done(self, result: int) -> None:
        self._stop_jobs()
        super().done(result)

    def _stop_jobs(self) -> None:
        self._closed.set()
        self._thumbnail_cancelled.set()
        self._pending_validation = False
        self._updates_timer.stop()
        self._validation_jobs.cancel("Source picker closed.")

    def _kind_label(self, kind: str) -> str:
        labels = {
            SOURCE_KIND_IMAGE_FILE: self.tr("Изображение"),
            SOURCE_KIND_VIDEO_FILE: self.tr("Видео"),
            SOURCE_KIND_IMAGE_FOLDER: self.tr("Папка"),
            SOURCE_KIND_UNKNOWN: self.tr("Неизвестно"),
        }
        return labels.get(kind, kind or self.tr("Неизвестно"))

    @staticmethod
    def _status_color(status: str) -> QColor:
        if status == SOURCE_STATUS_VALID:
            return QColor("#15803d")
        if status == SOURCE_STATUS_WARNING:
            return QColor("#b45309")
        if status in {SOURCE_STATUS_ERROR, SOURCE_STATUS_MISSING}:
            return QColor("#b91c1c")
        return QColor("#334155")

    def _queue_thumbnail_loading(self, row_id: int, spec: MediaSourceSpec) -> None:
        if self._closed.is_set():
            return
        key = self._icon_provider.cache_key_for_spec(spec)
        if self._icon_provider.get_cached_image(key) is not None:
            self._update_item_icon(row_id)
            return
        runnable = ThumbnailRunnable(
            row_id, spec, key, self._thumbnail_results, self._thumbnail_cancelled, self._closed
        )
        QThreadPool.globalInstance().start(runnable)

    def _on_thumbnail_ready(self, row_id: int, key: str, image: QImage) -> None:
        spec = self._sources.get(row_id)
        if spec is None or self._closed.is_set():
            return
        if key != self._icon_provider.cache_key_for_spec(spec):
            return
        self._icon_provider.set_cached_image(key, image)
        self._update_item_icon(row_id)

    def _update_item_icon(self, row_id: int) -> None:
        spec = self._sources.get(row_id)
        if spec is None:
            return
        row = self._row_for_id(row_id)
        if row < 0:
            return
        item = self.source_list.item(row)
        if item is None:
            return
        status = SOURCE_STATUS_PENDING
        if row_id in self._validations:
            status = self._validations[row_id].status

        key = self._icon_provider.cache_key_for_spec(spec)
        image = self._icon_provider.get_cached_image(key) if key else None

        if image is not None:
            icon = self._create_status_icon(image, status)
        else:
            default_icon = self._icon_provider.default_icon_for_spec(spec)
            default_pixmap = default_icon.pixmap(MEDIA_PICKER_ICON_SIZE)
            icon = self._create_status_icon(default_pixmap.toImage(), status)

        item.setIcon(icon)

    def _create_status_icon(self, image: QImage, status: str) -> QIcon:
        thumbnail = QPixmap(MEDIA_PICKER_ICON_SIZE)
        thumbnail.fill(Qt.GlobalColor.transparent)

        content = QPixmap.fromImage(image).scaled(
            MEDIA_PICKER_ICON_SIZE,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

        painter = QPainter(thumbnail)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        x = (MEDIA_PICKER_ICON_SIZE.width() - content.width()) // 2
        y = (MEDIA_PICKER_ICON_SIZE.height() - content.height()) // 2
        painter.drawPixmap(x, y, content)

        indicator_size = 16
        margin = 4
        cx = MEDIA_PICKER_ICON_SIZE.width() - indicator_size - margin
        cy = MEDIA_PICKER_ICON_SIZE.height() - indicator_size - margin

        color = self._status_color(status)

        painter.setBrush(Qt.GlobalColor.white)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(cx, cy, indicator_size, indicator_size)

        painter.setBrush(color)
        painter.drawEllipse(cx + 2, cy + 2, indicator_size - 4, indicator_size - 4)

        painter.end()
        return QIcon(thumbnail)

    def _on_selection_changed(self) -> None:
        selected_items = self.source_list.selectedItems()
        self.remove_btn.setEnabled(bool(selected_items))
        selected_folders = [
            spec for item in selected_items
            if (spec := self._sources.get(item.data(Qt.ItemDataRole.UserRole))) is not None
            and spec.kind == SOURCE_KIND_IMAGE_FOLDER
        ]
        self.recursive_chk.setEnabled(all(self._can_edit_recursive(spec) for spec in selected_folders))
        if len(selected_items) == 1:
            row_id = selected_items[0].data(Qt.ItemDataRole.UserRole)
            spec = self._sources.get(row_id)
            if spec is not None and spec.kind == SOURCE_KIND_IMAGE_FOLDER:
                self.recursive_chk.blockSignals(True)
                self.recursive_chk.setChecked(spec.recursive)
                self.recursive_chk.blockSignals(False)
        self._update_selection_details()

    def _update_selection_details(self) -> None:
        items = self.source_list.selectedItems()
        parts = []
        if len(items) == 1:
            for role in (Qt.ItemDataRole.UserRole + 2, Qt.ItemDataRole.UserRole + 3):
                value = str(items[0].data(role) or "").strip()
                if value and value not in parts:
                    parts.append(value)
        self.selection_details.setText(" · ".join(parts))
        self.selection_details.setCursorPosition(0)
        self.selection_details.setToolTip(plain_tooltip_html("\n".join(parts)) if parts else "")
        self.selection_details.setVisible(bool(parts))

    @staticmethod
    def _can_edit_recursive(spec: MediaSourceSpec) -> bool:
        # Rescanning a loaded/trimmed clip would change the meaning of its frame
        # indices. Add a new folder source to request a different sequence.
        return not (
            spec.resolved_frame_paths or spec.source_start_frame
            or spec.segment_frame_count or spec.fingerprint_digest
        )

    def _on_recursive_toggled(self, checked: bool) -> None:
        selected_items = self.source_list.selectedItems()
        if not selected_items:
            return
        row_ids_to_validate = []
        for item in selected_items:
            row_id = item.data(Qt.ItemDataRole.UserRole)
            spec = self._sources.get(row_id)
            if (
                spec is not None
                and spec.kind == SOURCE_KIND_IMAGE_FOLDER
                and self._can_edit_recursive(spec)
                and spec.recursive != checked
            ):
                new_spec = replace(spec, recursive=checked)
                self._sources[row_id] = new_spec
                row_ids_to_validate.append(row_id)
                self._queue_thumbnail_loading(row_id, new_spec)
        if row_ids_to_validate:
            self._validate_rows(row_ids_to_validate)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "placeholder_label") and self.placeholder_label is not None:
            self.placeholder_label.setGeometry(self.source_list.rect())

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "button_box"):
            self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Выбрать файлы и папки"))
        self.history_group.setTitle(self.tr("История проекта"))
        set_compact_icon(
            self.history_load_btn,
            self.tr("Загрузить источник из истории"),
            glyph="folder-open",
        )
        self.history_remove_btn.setText(self.tr("Удалить"))
        set_compact_icon(
            self.add_files_btn, self.tr("Добавить файлы"), glyph="file-add"
        )
        set_compact_icon(
            self.add_folder_btn, self.tr("Добавить папку"), glyph="folder-add"
        )
        set_compact_icon(
            self.remove_btn,
            self.tr("Убрать выбранные источники из списка"),
            glyph="remove",
        )
        self.clear_btn.setText(self.tr("Очистить"))
        set_compact_icon(
            self.revalidate_btn, self.tr("Повторить проверку файлов"), glyph="refresh"
        )
        self.recursive_chk.setText(self.tr("Включая подпапки"))
        self.ignore_unsupported_chk.setText(self.tr("Игнорировать неподдерживаемые файлы в папках"))
        self.placeholder_label.setText(
            self.tr("Перетащите файлы или папки сюда\nили используйте кнопки добавления")
        )
        self._apply_tooltips()
        self._update_accept_state()

    def _apply_tooltips(self) -> None:
        set_compact_icon(
            self.add_files_btn,
            self.tr("Добавить файлы"),
            glyph="file-add",
            tooltip=self.tr(
                "Добавить один или несколько файлов изображений или видео."
            ),
        )
        set_compact_icon(
            self.add_folder_btn,
            self.tr("Добавить папку"),
            glyph="folder-add",
            tooltip=self.tr(
                "Добавить папку, которая содержит поддерживаемые изображения."
            ),
        )
        set_compact_icon(
            self.remove_btn,
            self.tr("Убрать выбранные источники из списка"),
            glyph="remove",
            tooltip=self.tr("Убрать выбранные строки из списка."),
        )
        self.clear_btn.setToolTip(self.tr("Очистить список выбранных источников."))
        set_compact_icon(
            self.revalidate_btn,
            self.tr("Повторить проверку файлов"),
            glyph="refresh",
            tooltip=self.tr("Повторить проверку всех источников."),
        )
        self.history_group.setToolTip(
            self.tr("Недавние наборы файлов для текущего проекта.")
        )
        set_compact_icon(
            self.history_load_btn,
            self.tr("Загрузить источник из истории"),
            glyph="folder-open",
            tooltip=self.tr(
                "Заменить текущий список источников выбранной записью истории."
            ),
        )
        self.history_remove_btn.setToolTip(
            self.tr("Удалить выбранную запись из истории проекта.")
        )
        self.recursive_chk.setToolTip(
            self.tr(
                "Искать изображения в подпапках новых и выбранных папок. "
                "Для уже загруженных кадров добавьте папку как новый источник."
            )
        )
        self.ignore_unsupported_chk.setToolTip(
            self.tr("Не считать ошибкой неподдерживаемые файлы внутри папки.")
        )
