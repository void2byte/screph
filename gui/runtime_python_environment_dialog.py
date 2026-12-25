"""Read-only Python discovery and explicit selection for one runtime component."""

from __future__ import annotations

from settings_modules.history_ui_actions import user_settings_action

import json

from PySide6.QtCore import QEvent, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from runtime.dependencies.probes import ProbeResult
from runtime.dependencies.service import RuntimeDependencyService, RuntimeDependencyServiceError
from runtime.qt_jobs import QtJobController
from ui_common.non_blocking_dialogs import show_non_blocking_dialog


class RuntimePythonEnvironmentDialog(QDialog):
    python_selected = Signal(str)

    def __init__(
        self,
        service: RuntimeDependencyService,
        component_id: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.component_id = component_id
        self._service = service
        self._component = service.manifest.component(component_id)
        self._candidates: tuple[ProbeResult, ...] = ()
        self._candidates_revision = ""
        self._request = None
        self._pending_paths: tuple[str, ...] | None = None
        self._closed = False
        self._message = "ready"
        self._error = ""
        self._job = QtJobController(self, current_context_revision=self._policy_revision)
        self._job.finished.connect(self._on_discovery_finished)
        self.setObjectName("runtimePythonEnvironmentDialog")
        self.resize(900, 480)

        layout = QVBoxLayout(self)
        self.explanation_label = QLabel(self)
        self.explanation_label.setWordWrap(True)
        layout.addWidget(self.explanation_label)
        self.cv_note_label = QLabel(self)
        self.cv_note_label.setWordWrap(True)
        has_cv2 = "cv2" in self._component.required_imports or any(
            "cv2" in package.import_names for package in self._component.packages
        )
        self.cv_note_label.setVisible(has_cv2)
        layout.addWidget(self.cv_note_label)

        self.candidates_table = QTableWidget(0, 4, self)
        self.candidates_table.setObjectName("runtimePythonCandidates")
        self.candidates_table.setWordWrap(False)
        self.candidates_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.candidates_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.candidates_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.candidates_table.verticalHeader().setVisible(False)
        header = self.candidates_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.candidates_table.itemSelectionChanged.connect(self._update_selection)
        self.candidates_table.itemDoubleClicked.connect(lambda _item: self._select_python())
        layout.addWidget(self.candidates_table)

        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(self)
        self.path_edit.setObjectName("runtimePythonManualPath")
        self.path_edit.textEdited.connect(self.candidates_table.clearSelection)
        self.path_edit.returnPressed.connect(self.refresh_candidates)
        path_row.addWidget(self.path_edit)
        self.browse_button = QPushButton(self)
        self.browse_button.setObjectName("runtimePythonBrowse")
        self.browse_button.clicked.connect(self._browse_python)
        path_row.addWidget(self.browse_button)
        self.check_path_button = QPushButton(self)
        self.check_path_button.setObjectName("runtimePythonCheckPath")
        self.check_path_button.clicked.connect(self.refresh_candidates)
        path_row.addWidget(self.check_path_button)
        layout.addLayout(path_row)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        buttons_row = QHBoxLayout()
        self.refresh_button = QPushButton(self)
        self.refresh_button.setObjectName("runtimePythonRefresh")
        self.refresh_button.clicked.connect(self.refresh_candidates)
        buttons_row.addWidget(self.refresh_button)
        buttons_row.addStretch(1)
        self.buttons = QDialogButtonBox(self)
        self.select_button = QPushButton(self.buttons)
        self.select_button.setDefault(True)
        self.cancel_button = QPushButton(self.buttons)
        self.buttons.addButton(self.select_button, QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.addButton(self.cancel_button, QDialogButtonBox.ButtonRole.RejectRole)
        self.select_button.setObjectName("runtimePythonSelect")
        self.buttons.accepted.connect(self._select_python)
        self.buttons.rejected.connect(self.reject)
        buttons_row.addWidget(self.buttons)
        layout.addLayout(buttons_row)
        self.retranslate_ui()

    def _policy_revision(self) -> str:
        return json.dumps(self._service.load_policy(), sort_keys=True, ensure_ascii=False)

    def refresh_candidates(self) -> None:
        if self._closed:
            return
        path = self.path_edit.text().strip()
        paths = (path,) if path else ()
        self._candidates = ()
        self._populate_candidates()
        self._message = "checking"
        self._error = ""
        self._update_message()
        if self._job.is_running:
            self._pending_paths = paths
            self._job.cancel("A newer Python discovery was requested.")
            return
        self._start_discovery(paths)

    def _start_discovery(self, paths: tuple[str, ...]) -> None:
        service, component_id = self._service, self.component_id
        try:
            revision = self._policy_revision()

            def execute(_request, token):
                token.checkpoint()
                return service.python_candidates_for_component(
                    component_id, additional_paths=paths, cancel_check=token.checkpoint
                )

            self._request = self._job.start(
                "runtime_python_candidates", execute, context_revision=revision
            )
        except Exception as exc:
            self._request = self._job.active_request
            self._message, self._error = "error", str(exc)
        self._update_selection()
        self._update_message()

    def _on_discovery_finished(self, result) -> None:
        if self._closed or self._request is None or result.request.job_id != self._request.job_id:
            return
        self._request = None
        if self._pending_paths is not None:
            paths, self._pending_paths = self._pending_paths, None
            self._start_discovery(paths)
            return
        if result.status.value == "stale":
            self.refresh_candidates()
            return
        if not result.ok:
            self._message = "cancelled" if result.status.value == "cancelled" else "error"
            self._error = result.error.message if result.error else ""
        else:
            self._candidates = result.value
            self._candidates_revision = result.request.context_revision
            self._message = "ready" if self._candidates else "empty"
            self._populate_candidates()
        self._update_selection()
        self._update_message()

    def _populate_candidates(self) -> None:
        selected_path = self._selected_candidate().path if self._selected_candidate() else ""
        self.candidates_table.setRowCount(len(self._candidates))
        selected_row = -1
        for row, candidate in enumerate(self._candidates):
            status = {
                "valid": self.tr("Подходит"),
                "missing": self.tr("Файл отсутствует"),
                "broken": self.tr("Не подходит"),
                "unknown": self.tr("Не проверено"),
            }.get(candidate.status, candidate.status)
            reason = candidate.error or (
                self.tr("Подходит для выбранной функции.") if candidate.is_valid else status
            )
            for column, text in enumerate((candidate.path, candidate.version or "—", status, reason)):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.candidates_table.setItem(row, column, item)
            if candidate.path == selected_path:
                selected_row = row
        if selected_row >= 0:
            self.candidates_table.selectRow(selected_row)
        self._update_selection()

    def _selected_candidate(self) -> ProbeResult | None:
        rows = self.candidates_table.selectionModel().selectedRows()
        if not rows or rows[0].row() >= len(self._candidates):
            return None
        return self._candidates[rows[0].row()]

    def _update_selection(self) -> None:
        candidate = self._selected_candidate()
        self.select_button.setEnabled(
            not self._job.is_running and candidate is not None and candidate.is_valid and bool(candidate.path)
        )

    @user_settings_action
    def _select_python(self) -> None:
        candidate = self._selected_candidate()
        if self._closed or self._job.is_running or candidate is None or not candidate.is_valid or not candidate.path:
            return
        try:
            if self._candidates_revision != self._policy_revision():
                self.refresh_candidates()
                return
            self._service.set_component_custom_path(self.component_id, candidate.path)
        except RuntimeDependencyServiceError as exc:
            self._message, self._error = "error", str(exc)
            self._update_message()
            return
        self.python_selected.emit(candidate.path)
        self.accept()

    def _browse_python(self) -> None:
        dialog = QFileDialog(self, self.tr("Выберите Python"), self.path_edit.text())
        dialog.setFileMode(QFileDialog.FileMode.ExistingFile)
        dialog.setNameFilter(self.tr("Все файлы (*)"))
        dialog.filesSelected.connect(self._on_python_browsed)
        show_non_blocking_dialog(dialog, owner=self)

    def _on_python_browsed(self, paths: list[str]) -> None:
        if not paths or self._closed:
            return
        self.path_edit.setText(paths[0])
        self.refresh_candidates()

    def done(self, result: int) -> None:
        self._closed = True
        self._pending_paths = None
        self._job.shutdown()
        super().done(result)

    def closeEvent(self, event) -> None:
        self._closed = True
        self._pending_paths = None
        self._job.shutdown()
        super().closeEvent(event)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def _update_message(self) -> None:
        messages = {
            "ready": self.tr("Выберите подходящую среду или укажите путь к Python."),
            "checking": self.tr("Проверяем Python и необходимые модули…"),
            "empty": self.tr("Python не найден. Укажите путь к существующему интерпретатору."),
            "cancelled": self.tr("Проверка отменена."),
            "error": self.tr("Не удалось проверить или выбрать Python: {}").format(self._error),
        }
        self.status_label.setText(messages[self._message])

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Python для: {}").format(self._component.title))
        self.explanation_label.setText(
            self.tr("Выберите существующий Python с модулями для этой функции. Screph сохранит точный путь; установка пакетов не выполняется.")
        )
        self.cv_note_label.setText(
            self.tr("OpenCV внутри интерфейса Screph поставляется с приложением и этим выбором не заменяется.")
        )
        self.candidates_table.setHorizontalHeaderLabels(
            [self.tr("Путь к Python"), self.tr("Версия"), self.tr("Пригодность"), self.tr("Причина")]
        )
        self.path_edit.setPlaceholderText(self.tr("Путь к существующему Python"))
        self.path_edit.setAccessibleName(self.tr("Путь к Python"))
        self.browse_button.setText(self.tr("Обзор…"))
        self.check_path_button.setText(self.tr("Проверить путь"))
        self.refresh_button.setText(self.tr("Обновить список"))
        self.select_button.setText(self.tr("Использовать Python"))
        self.cancel_button.setText(self.tr("Отмена"))
        self._populate_candidates()
        self._update_message()
