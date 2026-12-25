"""Read-only inspection of recorded Windows UI targets.

The dialog is deliberately separate from recording and generated-program
execution.  It only re-finds a recorded locator so a person can review the
result before handing the frozen recording context to an agent.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from runtime.qt_jobs import JobResult, JobStatus, QtJobController

from .reporting import StepAssessment, analyze_recording



class RecordingUiInspector(QDialog):
    """Review recorded UI locators and run explicit read-only re-find checks."""

    _ACTIVE_CONTEXT_REVISION = "recording-ui-inspector-active"

    def __init__(
        self,
        context: dict,
        *,
        parent=None,
        current: Callable[[], bool] = lambda: True,
        client=None,
    ) -> None:
        super().__init__(parent)
        if not isinstance(context, dict):
            raise TypeError("Recording context must be a dictionary.")
        if context.get("schema") != "screph.recording-code-context.v1":
            raise ValueError("Unsupported recording context schema.")
        if not isinstance(context.get("steps"), list):
            raise ValueError("Recording context must contain steps.")
        if not callable(current):
            raise TypeError("Current-context guard must be callable.")

        # Keep the same frozen object.  The inspector never enriches or mutates it.
        self._context = context
        self._current = current
        self._client = client
        self._assessments: tuple[StepAssessment, ...] = tuple(analyze_recording(context))
        self._check_generation = 0
        self._active_check_step_id: str | None = None
        self._check_results: dict[str, tuple[str, Any]] = {}
        self._closing = False

        self.steps_table = QTableWidget(self)
        self.steps_table.setObjectName("recordingUiInspectorStepsTable")
        self.steps_table.setColumnCount(3)
        self.steps_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.steps_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.steps_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.steps_table.verticalHeader().setVisible(False)
        self.steps_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.steps_table.itemSelectionChanged.connect(self._update_selection)

        self.details_label = QLabel(self)
        self.details_label.setObjectName("recordingUiInspectorDetails")
        self.details_label.setTextFormat(Qt.TextFormat.PlainText)
        self.details_label.setWordWrap(True)

        self.check_button = QPushButton(self)
        self.check_button.setObjectName("recordingUiInspectorCheckButton")
        self.check_button.clicked.connect(self._check_selected)

        self.button_box = QDialogButtonBox(self)
        self.button_box.setObjectName("recordingUiInspectorButtonBox")
        self.handoff_button = self.button_box.addButton(
            "", QDialogButtonBox.ButtonRole.AcceptRole
        )
        self.handoff_button.setObjectName("recordingUiInspectorHandOffButton")
        self.close_button = self.button_box.addButton(
            "", QDialogButtonBox.ButtonRole.RejectRole
        )
        self.close_button.setObjectName("recordingUiInspectorCloseButton")
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.steps_table)
        layout.addWidget(self.details_label)
        layout.addWidget(self.check_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.button_box)

        self._jobs = QtJobController(
            self, current_context_revision=self._context_revision
        )
        self._jobs.finished.connect(self._handle_find_finished)

        self._guard_timer = QTimer(self)
        self._guard_timer.setInterval(100)
        self._guard_timer.timeout.connect(self._ensure_current)
        self._guard_timer.start()

        self.retranslate_ui()
        self._populate_steps()
        self.resize(720, 440)

    @property
    def context(self) -> dict:
        """The original frozen context, suitable for the caller after acceptance."""
        return self._context

    @property
    def accepted_context(self) -> dict | None:
        """Return the original context only after an explicit handoff acceptance."""
        if self.result() == QDialog.DialogCode.Accepted:
            return self._context
        return None

    def retranslate_ui(self) -> None:
        """Refresh every owned UI string after a runtime language change."""
        self.setWindowTitle(QCoreApplication.translate('RecordingUiInspector', "Проверка элементов записи"))
        self.steps_table.setHorizontalHeaderLabels(
            (
                QCoreApplication.translate('RecordingUiInspector', "Записанный шаг"),
                QCoreApplication.translate('RecordingUiInspector', "Действие"),
                QCoreApplication.translate('RecordingUiInspector', "Готовность"),
            )
        )
        self.check_button.setText(QCoreApplication.translate('RecordingUiInspector', "Проверить элемент"))
        self.handoff_button.setText(QCoreApplication.translate('RecordingUiInspector', "Передать агенту"))
        self.close_button.setText(QCoreApplication.translate('RecordingUiInspector', "Закрыть"))
        self._populate_steps(preserve_selection=True)

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802 - Qt API name
        if event.type() == QEvent.Type.LanguageChange:
            super().changeEvent(event)
            self.retranslate_ui()
            return
        super().changeEvent(event)

    def reject(self) -> None:
        self._stop_check()
        super().reject()

    def accept(self) -> None:
        if not self._is_current() or self._jobs.is_running:
            if not self._is_current():
                self._stop_check()
                super().reject()
            else:
                self._update_selection()
            return
        self._stop_check()
        super().accept()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        self._stop_check()
        super().closeEvent(event)

    @Slot()
    def _ensure_current(self) -> None:
        if not self._is_current():
            self._stop_check()
            super().reject()

    def _is_current(self) -> bool:
        try:
            return bool(self._current()) and not self._closing
        except Exception:
            return False

    def _context_revision(self) -> str:
        return self._ACTIVE_CONTEXT_REVISION if self._is_current() else "inactive"

    def _populate_steps(self, *, preserve_selection: bool = False) -> None:
        selected_step_id = self._selected_step_id() if preserve_selection else None
        self.steps_table.setRowCount(len(self._assessments))
        for row, assessment in enumerate(self._assessments):
            self.steps_table.setItem(row, 0, QTableWidgetItem(str(assessment.step_id)))
            self.steps_table.setItem(row, 1, QTableWidgetItem(str(assessment.action_type)))
            self.steps_table.setItem(
                row, 2, QTableWidgetItem(self._readiness_text(assessment))
            )
        if selected_step_id is not None:
            for row, assessment in enumerate(self._assessments):
                if assessment.step_id == selected_step_id:
                    self.steps_table.selectRow(row)
                    break
        if self.steps_table.currentRow() < 0 and self._assessments:
            self.steps_table.selectRow(0)
        self._update_selection()

    def _selected_step_id(self) -> str | None:
        row = self.steps_table.currentRow()
        if 0 <= row < len(self._assessments):
            return self._assessments[row].step_id
        return None

    def _selected_assessment(self) -> StepAssessment | None:
        row = self.steps_table.currentRow()
        if 0 <= row < len(self._assessments):
            return self._assessments[row]
        return None

    @staticmethod
    def _readiness_text(assessment: StepAssessment) -> str:
        if assessment.can_check:
            return QCoreApplication.translate('RecordingUiInspector', "Готово к проверке")
        labels = {
            "observation_missing": QCoreApplication.translate('RecordingUiInspector', "Наблюдение отсутствует"),
            "observation_unavailable": QCoreApplication.translate('RecordingUiInspector', "Наблюдение недоступно"),
            "observation_pending": QCoreApplication.translate('RecordingUiInspector', "Наблюдение ожидается"),
            "protected_target": QCoreApplication.translate('RecordingUiInspector', "Защищённый элемент"),
            "incomplete_ancestry": QCoreApplication.translate('RecordingUiInspector', "Неполная иерархия"),
            "missing_window": QCoreApplication.translate('RecordingUiInspector', "Окно не найдено"),
            "masked_selector": QCoreApplication.translate('RecordingUiInspector', "Селектор скрыт"),
            "truncated_selector": QCoreApplication.translate('RecordingUiInspector', "Селектор обрезан"),
            "weak_target": QCoreApplication.translate('RecordingUiInspector', "У цели нет AutomationId или имени"),
            "weak_window": QCoreApplication.translate('RecordingUiInspector', "У окна нет имени, AutomationId или класса"),
            "invalid_observation": QCoreApplication.translate('RecordingUiInspector', "Некорректное наблюдение"),
        }
        return ", ".join(labels.get(code, str(code)) for code in assessment.issues)

    @Slot()
    def _update_selection(self) -> None:
        assessment = self._selected_assessment()
        can_check = bool(
            self._is_current()
            and assessment is not None
            and assessment.can_check
            and not self._jobs.is_running
        )
        self.check_button.setEnabled(can_check)
        self.handoff_button.setEnabled(self._is_current() and not self._jobs.is_running)
        if assessment is None:
            self.details_label.setText(QCoreApplication.translate('RecordingUiInspector', "Выберите записанный шаг."))
        elif not assessment.can_check:
            self.details_label.setText(self._readiness_text(assessment))
        elif assessment.step_id in self._check_results:
            outcome, value = self._check_results[assessment.step_id]
            self.details_label.setText(self._outcome_text(assessment, outcome, value))
        elif self._active_check_step_id == assessment.step_id:
            self.details_label.setText(self._target_text(assessment) + "\n" + QCoreApplication.translate('RecordingUiInspector', "Проверка элемента…"))
        else:
            self.details_label.setText(self._target_text(assessment) + "\n" + QCoreApplication.translate('RecordingUiInspector', "Элемент готов к проверке."))

    @Slot()
    def _check_selected(self) -> None:
        assessment = self._selected_assessment()
        if (
            not self._is_current()
            or assessment is None
            or not assessment.can_check
            or assessment.locator is None
            or self._jobs.is_running
        ):
            if not self._is_current():
                self._stop_check()
                super().reject()
                return
            self._update_selection()
            return
        locator = assessment.locator
        client = self._get_client()
        self._check_generation += 1
        generation = self._check_generation
        step_id = assessment.step_id
        self._active_check_step_id = step_id
        self.check_button.setEnabled(False)
        self.details_label.setText(self._target_text(assessment) + "\n" + QCoreApplication.translate('RecordingUiInspector', "Проверка элемента…"))

        def execute(_request, token):
            token.checkpoint()
            result = client.find(
                locator, timeout=3.0, cancel=token.checkpoint
            )
            token.checkpoint()
            return step_id, generation, result

        self._jobs.start(
            "recording_windows_ui_find",
            execute,
            context_revision=self._ACTIVE_CONTEXT_REVISION,
            timeout_seconds=4.0,
        )

    def _get_client(self):
        if self._client is None:
            # Construction is intentionally deferred until an explicit check.
            from .client import WindowsUiClient

            self._client = WindowsUiClient()
        return self._client

    @Slot(object)
    def _handle_find_finished(self, job_result: JobResult) -> None:
        if not self._is_current():
            self._stop_check()
            super().reject()
            return
        checked_step_id = self._active_check_step_id
        self._active_check_step_id = None
        if job_result.status == JobStatus.SUCCEEDED:
            checked_step_id, _generation, result = job_result.value
            self._check_results[checked_step_id] = ("result", result)
        elif job_result.status == JobStatus.CANCELLED:
            if checked_step_id is not None:
                self._check_results[checked_step_id] = ("cancelled", None)
        elif job_result.status == JobStatus.STALE:
            if checked_step_id is not None:
                self._check_results[checked_step_id] = ("stale", None)
        else:
            if checked_step_id is not None:
                self._check_results[checked_step_id] = ("failed", None)
        self._update_selection()

    @staticmethod
    def _target_text(assessment: StepAssessment) -> str:
        locator = assessment.locator
        if locator is None:
            return ""
        target = locator.target
        return QCoreApplication.translate('RecordingUiInspector', "Цель: тип {control_type}; имя {name}; AutomationId {automation_id}.").format(
            control_type=target.control_type,
            name=target.name or QCoreApplication.translate('RecordingUiInspector', "не указано"),
            automation_id=target.automation_id or QCoreApplication.translate('RecordingUiInspector', "не указан"),
        )

    @classmethod
    def _outcome_text(cls, assessment: StepAssessment, outcome: str, value: Any) -> str:
        if outcome == "result":
            return cls._target_text(assessment) + "\n" + cls._result_text(value)
        labels = {
            "cancelled": QCoreApplication.translate('RecordingUiInspector', "Проверка отменена."),
            "stale": QCoreApplication.translate('RecordingUiInspector', "Контекст записи изменился."),
            "failed": QCoreApplication.translate('RecordingUiInspector', "Проверка элемента не выполнена."),
        }
        return cls._target_text(assessment) + "\n" + labels[outcome]

    @staticmethod
    def _result_text(result: Any) -> str:
        status = str(getattr(result, "status", ""))
        candidates = tuple(getattr(result, "candidates", ()) or ())
        reason = str(getattr(result, "reason", "") or "")
        status_text = {
            "matched": QCoreApplication.translate('RecordingUiInspector', "Элемент найден"),
            "not_found": QCoreApplication.translate('RecordingUiInspector', "Элемент не найден"),
            "ambiguous": QCoreApplication.translate('RecordingUiInspector', "Найдено несколько элементов"),
            "unavailable": QCoreApplication.translate('RecordingUiInspector', "Проверка недоступна"),
            "cancelled": QCoreApplication.translate('RecordingUiInspector', "Проверка отменена"),
            "timeout": QCoreApplication.translate('RecordingUiInspector', "Время проверки истекло"),
            "incomplete": QCoreApplication.translate('RecordingUiInspector', "Результат проверки неполный"),
        }.get(status, QCoreApplication.translate('RecordingUiInspector', "Неизвестный результат проверки"))
        details = [f"{status_text}: {len(candidates)}"]
        details.extend(RecordingUiInspector._match_text(candidate) for candidate in candidates)
        if reason:
            details.append(reason)
        return "\n".join(details)

    @staticmethod
    def _bounds_text(bounds: Any) -> str:
        if not isinstance(bounds, tuple) or len(bounds) != 4:
            return ""
        return "(" + ", ".join(str(value) for value in bounds) + ")"

    @classmethod
    def _match_text(cls, candidate: Any) -> str:
        bounds = cls._bounds_text(getattr(candidate, "bounds", None))
        enabled = QCoreApplication.translate('RecordingUiInspector', "да") if getattr(candidate, "is_enabled", False) else QCoreApplication.translate('RecordingUiInspector', "нет")
        offscreen = QCoreApplication.translate('RecordingUiInspector', "да") if getattr(candidate, "is_offscreen", False) else QCoreApplication.translate('RecordingUiInspector', "нет")
        return QCoreApplication.translate('RecordingUiInspector', "Границы: {bounds}; доступен: {enabled}; вне экрана: {offscreen}.").format(
            bounds=bounds or QCoreApplication.translate('RecordingUiInspector', "не указаны"),
            enabled=enabled,
            offscreen=offscreen,
        )

    def _stop_check(self) -> None:
        self._closing = True
        self._guard_timer.stop()
        self._jobs.cancel(QCoreApplication.translate('RecordingUiInspector', "Проверка закрыта."))
