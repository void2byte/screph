"""
Progress dialog for LLM requests.

Shows:
- A waiting timer
- A cancel button
- Intermediate results (if streaming is supported)
"""

import time
import inspect
import logging
from typing import Optional, Callable, Any

from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QInputDialog,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QProgressBar,
    QFrame,
)
from PySide6.QtCore import QCoreApplication, Qt, QTimer, Signal, QThread, QObject, QEventLoop
from PySide6.QtGui import QFont

from utils.qt_threading import require_qt_gui_thread
from ui_common.application_shutdown import application_shutdown_barrier
from ui_common.palette import make_secondary
from ui_common.shutdown_thread import ShutdownThread
from shiboken6 import isValid

logger = logging.getLogger(__name__)

_DETACHED_LLM_TASKS: list[tuple[QThread, Any, Callable[[], None]]] = []


class LLMWorker(QObject):
    """Worker that executes an LLM request in the background."""

    finished = Signal(object)  # Result, or None on error
    error = Signal(str)  # Error message
    cancelled = Signal(str)  # The task finished after cancellation was requested
    progress = Signal(str)  # Intermediate text (for streaming)

    def __init__(self, task_func: Callable[..., Any], parent: Optional[QObject] = None):
        super().__init__(parent)
        self.task_func = task_func
        self._cancelled = False

    def cancel(self):
        """Cancel execution."""
        self._cancelled = True
        self.progress.emit(QCoreApplication.translate(
            "CVMessages",
            "Отмена запрошена, останавливаем VLM-задачу.",
        ))

    def _emit_progress(self, text: str) -> None:
        """Pass an intermediate status to the UI thread."""
        if self._cancelled:
            return
        message = str(text or "").strip()
        if message:
            self.progress.emit(message)

    def _cancel_requested(self) -> bool:
        return self._cancelled

    def _run_task_func(self) -> Any:
        try:
            signature = inspect.signature(self.task_func)
        except (TypeError, ValueError):
            return self.task_func()

        parameters = list(signature.parameters.values())
        has_var_kwargs = any(
            item.kind == inspect.Parameter.VAR_KEYWORD for item in parameters
        )
        parameter_names = {item.name for item in parameters}
        kwargs: dict[str, Any] = {}
        if has_var_kwargs or "progress" in parameter_names:
            kwargs["progress"] = self._emit_progress
        elif "progress_callback" in parameter_names:
            kwargs["progress_callback"] = self._emit_progress
        if has_var_kwargs or "cancel_requested" in parameter_names:
            kwargs["cancel_requested"] = self._cancel_requested
        if kwargs:
            return self.task_func(**kwargs)
        return self.task_func()

    def run(self):
        """Run the task."""
        if self._cancelled:
            self.cancelled.emit("Отменено пользователем")
            return

        try:
            self._emit_progress(QCoreApplication.translate("CVMessages", "Фоновый поток запущен."))
            result = self._run_task_func()
            if self._cancelled:
                self.cancelled.emit("Отменено пользователем")
            else:
                self.finished.emit(result)
        except Exception as e:
            if self._cancelled:
                self.cancelled.emit("Отменено пользователем")
            else:
                self.error.emit(str(e))


class LLMProgressDialog(QDialog):
    """Progress dialog for LLM requests with a timer and cancellation."""

    task_completed = Signal(bool, object)

    def __init__(
        self,
        parent=None,
        title: str = "Waiting for the LLM response",
        message: str = "The model is processing the request...",
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(False)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setMinimumSize(500, 450)

        self._result = None
        self._error = None
        self._cancelled = False
        self._start_time = None
        self._worker = None
        self._thread = None
        self._raw_response = None  # Raw response from the model
        self._completion_emitted = False
        self._close_on_completion = True
        self._delete_on_finish = False
        self._thread_cleanup_wait_ms = 0
        self._timeout_seconds: Optional[float] = None
        self._last_progress_text = ""
        self._next_attention_prompt_at: Optional[float] = None
        self._attention_prompt_active = False

        self._setup_ui(message)
        self._setup_timer()
        self._configure_non_activating_window()

    def set_timeout_seconds(self, timeout_seconds: Optional[float]) -> None:
        """Set the checkpoint waiting time for a user dialog."""
        try:
            value = float(timeout_seconds) if timeout_seconds is not None else 0.0
        except Exception:
            value = 0.0
        self._timeout_seconds = value if value > 0.0 else None
        self._next_attention_prompt_at = self._timeout_seconds

    def _configure_non_activating_window(self) -> None:
        """Show the window without taking focus away from other working windows."""
        try:
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        except Exception:
            pass

    def _show_without_activation(self) -> None:
        """Show the dialog without making it the active window."""
        try:
            if self.windowState() & Qt.WindowState.WindowMinimized:
                self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        except Exception:
            pass
        self.show()

    def _setup_ui(self, message: str):
        """Create the UI."""
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(12, 12, 12, 12)

        # Title
        self.title_label = QLabel(message)
        self.title_label.setFont(QFont("Segoe UI", 10))
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title_label)

        # Progress bar with a timer on the left
        progress_frame = QFrame()
        progress_layout = QHBoxLayout(progress_frame)
        progress_layout.setContentsMargins(0, 4, 0, 4)
        progress_layout.setSpacing(8)

        # Timer (compact)
        self.timer_label = QLabel("00:00")
        self.timer_label.setFont(QFont("Consolas", 10))
        self.timer_label.setStyleSheet("color: #2196F3;")
        self.timer_label.setFixedWidth(70)
        progress_layout.addWidget(self.timer_label)

        # Progress indicator (indeterminate)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # Indeterminate progress
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(16)
        progress_layout.addWidget(self.progress_bar, 1)

        layout.addWidget(progress_frame)

        # Area for status and results (large text field)
        self.thinking_label = QLabel(self.tr("Ход выполнения:"))
        self.thinking_label.setFont(QFont("Segoe UI", 9))
        layout.addWidget(self.thinking_label)

        self.thinking_text = QTextEdit()
        self.thinking_text.setReadOnly(True)
        self.thinking_text.setPlaceholderText(
            self.tr("Здесь будут отображаться этапы VLM-запроса...")
        )
        self.thinking_text.setMinimumHeight(200)

        self.thinking_text.setFont(QFont("Consolas", 9))
        self.thinking_text.setStyleSheet("""
            QTextEdit {
                background-color: palette(base);
                color: palette(text);
                border: 1px solid palette(mid);
                border-radius: 4px;
                padding: 4px;
            }
        """)
        layout.addWidget(self.thinking_text, 1)  # Stretches

        # Status
        self.status_label = QLabel("")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setFont(QFont("Segoe UI", 9))
        make_secondary(self.status_label)
        layout.addWidget(self.status_label)

        # Buttons
        button_layout = QHBoxLayout()
        button_layout.setSpacing(8)

        self.cancel_btn = QPushButton(self.tr("Отменить"))
        self.cancel_btn.setMinimumWidth(100)
        self.cancel_btn.clicked.connect(self._on_cancel)
        self.cancel_btn.setStyleSheet("""
            QPushButton {
                background-color: #dc3545;
                color: white;
                border: none;
                padding: 6px 12px;
                border-radius: 4px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #c82333;
            }
            QPushButton:pressed {
                background-color: #bd2130;
            }
        """)
        button_layout.addWidget(self.cancel_btn)

        button_layout.addStretch()

        # "Close" button (initially hidden)
        self.close_btn = QPushButton(self.tr("Закрыть"))
        self.close_btn.setMinimumWidth(100)
        self.close_btn.clicked.connect(self.accept)
        self.close_btn.setStyleSheet("""
            QPushButton {
                background-color: #28a745;
                color: white;
                border: none;
                padding: 6px 12px;
                border-radius: 4px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #218838;
            }
        """)
        self.close_btn.setVisible(False)
        button_layout.addWidget(self.close_btn)

        layout.addLayout(button_layout)

    def _setup_timer(self):
        """Set up the update timer."""
        self._update_timer = QTimer(self)
        self._update_timer.timeout.connect(self._update_elapsed_time)

    def _cleanup_thread(self, *, detach_if_running: bool = False) -> bool:
        """Carefully clear the references to the worker/thread."""
        thread = self._thread
        if thread is None:
            self._worker = None
            return True
        if thread is not None and thread.isRunning():
            thread.quit()
            wait_ms = max(0, int(getattr(self, "_thread_cleanup_wait_ms", 1000)))
            if not thread.wait(wait_ms):
                if detach_if_running:
                    self._detach_running_thread(
                        "LLM worker is still running after dialog completion"
                    )
                else:
                    logger.warning(
                        "LLM worker thread is still running; keeping references alive"
                    )
                return False
        self._thread = None
        self._worker = None
        return True

    def _cleanup_finished_thread(self, thread: QThread) -> None:
        if isValid(self) and self._thread is thread:
            self._cleanup_thread()

    def _detach_running_thread(self, reason: str) -> None:
        thread = self._thread
        worker = self._worker
        if thread is None or worker is None:
            self._thread = None
            self._worker = None
            return
        if not thread.isRunning():
            self._thread = None
            self._worker = None
            return

        logger.warning("%s; detaching QThread until the provider call returns", reason)

        holder: list[tuple[QThread, Any, Callable[[], None]] | None] = [None]

        def _release_detached_task() -> None:
            task = holder[0]
            if task is None:
                return
            try:
                _DETACHED_LLM_TASKS.remove(task)
            except ValueError:
                pass
            logger.debug("Detached LLM worker thread finished")

        task = (thread, worker, _release_detached_task)
        holder[0] = task
        _DETACHED_LLM_TASKS.append(task)
        thread.finished.connect(_release_detached_task)
        self._thread = None
        self._worker = None

    def _start_task(self, task_func: Callable[..., Any]) -> None:
        """Start the worker without blocking the main UI thread."""
        self._result = None
        self._error = None
        self._cancelled = False
        self._completion_emitted = False
        self._start_time = time.time()
        self._last_progress_text = ""
        self._attention_prompt_active = False
        self._next_attention_prompt_at = self._timeout_seconds
        self.thinking_label.setText(self.tr("Ход выполнения:"))
        self.thinking_text.clear()
        self._append_progress(self.tr("Запрос поставлен в очередь фонового выполнения."))
        if self._timeout_seconds is not None:
            self._append_progress(
                self.tr("Контроль ожидания: {} мин.").format(
                    max(1, int(round(self._timeout_seconds / 60.0)))
                )
            )
        self.status_label.setText(self._format_running_status(0.0))
        self.status_label.setStyleSheet("color: #888;")
        self._update_timer.start(100)

        self._thread = QThread()
        self._worker = LLMWorker(task_func)
        self._worker.moveToThread(self._thread)

        self._thread.started.connect(self._worker.run)
        self._worker.finished.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.cancelled.connect(self._on_worker_cancelled)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._thread.quit)
        self._worker.error.connect(self._thread.quit)
        self._worker.cancelled.connect(self._thread.quit)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker.error.connect(self._worker.deleteLater)
        self._worker.cancelled.connect(self._worker.deleteLater)
        thread, worker = self._thread, self._worker
        barrier = application_shutdown_barrier()

        def request_stop():
            if isValid(worker):
                worker.cancel()
        retained = ShutdownThread(thread, worker, request_stop=request_stop, owner=self)
        self._shutdown_thread = retained
        retained.finished.connect(lambda: self._cleanup_finished_thread(thread))
        parent = self.parentWidget()
        window = parent.window() if parent is not None else self
        dialog = self

        def describe_active():
            if not (isValid(thread) and thread.isRunning()):
                return []
            if isValid(dialog) and dialog._thread is thread and dialog._completion_emitted:
                # The provider has answered: only the thread's own wind-down is
                # left, and closing (this dialog closes itself) interrupts nothing.
                return []
            return [QCoreApplication.translate(
                "LLMProgressDialog", "Подбор CV с помощью модели будет отменён; приложение дождётся завершения запроса провайдера.")]

        barrier.watch_tasks(thread, describe_active, window=window)

        self._thread.start()

    def _emit_completion_once(self, ok: bool, payload: Any) -> None:
        if self._completion_emitted:
            return
        self._completion_emitted = True
        self.task_completed.emit(ok, payload)

    def _update_elapsed_time(self):
        """Update the elapsed time display."""
        if self._start_time is None:
            return

        elapsed = time.time() - self._start_time
        minutes = int(elapsed // 60)
        seconds = int(elapsed % 60)
        self.timer_label.setText(f"{minutes:02d}:{seconds:02d}")

        # Change the color depending on the time
        if elapsed > 120:  # > 2 minutes - red
            self.timer_label.setStyleSheet("color: #f44336;")
        elif elapsed > 60:  # > 1 minute - orange
            self.timer_label.setStyleSheet("color: #ff9800;")
        else:
            self.timer_label.setStyleSheet("color: #2196F3;")

        if not self._completion_emitted and not self._cancelled and not self._error:
            self.status_label.setText(self._format_running_status(elapsed))
            self._maybe_prompt_for_long_wait(elapsed)

    def _format_running_status(self, elapsed: float) -> str:
        elapsed_text = self._format_duration(elapsed)
        if self._timeout_seconds is None:
            timer_text = self.tr("Ожидание VLM: {}").format(elapsed_text)
        else:
            next_prompt_at = (
                self._next_attention_prompt_at
                if self._next_attention_prompt_at is not None
                else elapsed + self._timeout_seconds
            )
            remaining = max(0.0, next_prompt_at - elapsed)
            timer_text = self.tr(
                "Ожидание VLM: {}, до вопроса пользователю ~{} (контроль {})"
            ).format(
                elapsed_text,
                self._format_duration(remaining),
                self._format_duration(self._timeout_seconds),
            )
        if self._last_progress_text:
            return f"{self._last_progress_text} · {timer_text}"
        return timer_text

    @staticmethod
    def _format_duration(seconds_value: float) -> str:
        seconds_value = max(0, int(seconds_value))
        hours = seconds_value // 3600
        minutes = (seconds_value % 3600) // 60
        seconds = seconds_value % 60
        if hours:
            return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        return f"{minutes:02d}:{seconds:02d}"

    def _append_progress(self, text: str) -> None:
        message = str(text or "").strip()
        if not message:
            return
        prefix = self.timer_label.text() if hasattr(self, "timer_label") else "00:00"
        self.thinking_text.append(f"[{prefix}] {message}")
        scrollbar = self.thinking_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        self._last_progress_text = message

    def _maybe_prompt_for_long_wait(self, elapsed: float) -> None:
        if self._timeout_seconds is None or self._next_attention_prompt_at is None:
            return
        if self._attention_prompt_active or elapsed < self._next_attention_prompt_at:
            return
        self._attention_prompt_active = True
        try:
            self._show_long_wait_prompt(elapsed)
        except Exception:
            self._attention_prompt_active = False
            raise

    def _show_long_wait_prompt(self, elapsed: float) -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(self.tr("VLM всё ещё работает"))
        box.setText(
            self.tr("VLM-запрос выполняется уже {}.").format(
                self._format_duration(elapsed)
            )
        )
        box.setInformativeText(
            self.tr(
                "Данные отправлены, ответа ещё нет. Можно продолжить ждать, остановить запрос или изменить контроль ожидания для этого запуска."
            )
        )
        continue_btn = box.addButton(
            self.tr("Продолжить ждать"),
            QMessageBox.ButtonRole.AcceptRole,
        )
        change_btn = box.addButton(
            self.tr("Изменить контроль"),
            QMessageBox.ButtonRole.ActionRole,
        )
        stop_btn = box.addButton(
            self.tr("Остановить"),
            QMessageBox.ButtonRole.DestructiveRole,
        )
        box.setDefaultButton(continue_btn)
        box.setEscapeButton(continue_btn)
        from ui_common.non_blocking_dialogs import show_non_blocking_dialog

        started_at = self._start_time

        def finished(_result):
            if started_at != self._start_time:
                return
            self._attention_prompt_active = False
            if self._completion_emitted or self._cancelled:
                return
            clicked = box.clickedButton()
            if clicked is stop_btn:
                self._append_progress(
                    self.tr("Пользователь остановил долгий VLM-запрос.")
                )
                self._on_cancel()
                return
            if clicked is change_btn:
                self._change_attention_timeout(elapsed)
                return
            self._schedule_next_attention_prompt(elapsed)

        show_non_blocking_dialog(box, on_finished=finished)
        self.task_completed.connect(box.reject)

    def _change_attention_timeout(self, elapsed: float) -> None:
        current_minutes = max(
            1,
            min(120, int(round((self._timeout_seconds or 60.0) / 60.0))),
        )
        from ui_common.non_blocking_dialogs import show_non_blocking_dialog

        dialog = QInputDialog(self)
        dialog.setWindowTitle(self.tr("Контроль ожидания VLM"))
        dialog.setLabelText(self.tr("Новый контроль ожидания, минут:"))
        dialog.setInputMode(QInputDialog.InputMode.IntInput)
        dialog.setIntRange(1, 120)
        dialog.setIntValue(current_minutes)
        self._attention_prompt_active = True
        started_at = self._start_time

        def finished(result):
            if started_at != self._start_time:
                return
            self._attention_prompt_active = False
            if self._completion_emitted or self._cancelled:
                return
            if result == QDialog.DialogCode.Accepted:
                minutes = dialog.intValue()
                self._timeout_seconds = float(minutes) * 60.0
                self._append_progress(
                    self.tr("Контроль ожидания изменён на {} мин.").format(minutes)
                )
            self._schedule_next_attention_prompt(elapsed)

        show_non_blocking_dialog(dialog, on_finished=finished)
        self.task_completed.connect(dialog.reject)

    def _schedule_next_attention_prompt(self, elapsed: float) -> None:
        if self._timeout_seconds is None:
            self._next_attention_prompt_at = None
            return
        if self._start_time is not None:
            elapsed = max(elapsed, time.time() - self._start_time)
        self._next_attention_prompt_at = elapsed + self._timeout_seconds

    def _on_cancel(self):
        """Handle a press of the cancel button."""
        self._cancelled = True
        if self._worker:
            self._worker.cancel()

        self._update_timer.stop()

        # Stop the animation
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)

        self.title_label.setText(self.tr("Запрос отменён"))
        self.title_label.setStyleSheet("color: #ff9800;")

        self.status_label.setText(self.tr("Запрос был отменён пользователем"))
        self.status_label.setStyleSheet("color: #ff9800;")

        self.thinking_text.setPlainText(
            self.tr(
                "Запрос отменён пользователем. Если провайдер уже обрабатывал VLM-запрос, его поздний ответ будет проигнорирован."
            )
        )

        # Show the close button
        self.cancel_btn.setVisible(False)
        self.close_btn.setVisible(False)
        self._emit_completion_once(False, "Отменено пользователем")
        self.reject()

    def _on_worker_cancelled(self, message: str):
        """The background task actually finished after the user cancelled it."""
        self._cancelled = True
        self._update_timer.stop()
        self._emit_completion_once(False, message or "Отменено пользователем")

    def _on_finished(self, result):
        """Handle successful completion — show the result, the dialog stays open."""
        self._result = result
        self._update_timer.stop()

        # Stop the animation and show success
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.progress_bar.setStyleSheet("""
            QProgressBar::chunk {
                background-color: #28a745;
            }
        """)

        self.title_label.setText(self.tr("Ответ получен"))
        self.title_label.setStyleSheet("color: #28a745; font-weight: bold;")

        # Show the result in the text field
        self.thinking_label.setText(self.tr("Результат:"))
        self.thinking_text.clear()

        # Format the result
        if hasattr(result, "algorithm"):
            # AlgorithmSuggestion
            result_text = (
                QCoreApplication.translate(
                    "CVMessages",
                    "Алгоритм: {algorithm}\n"
                    "Уверенность: {confidence:.0%}\n"
                    "Обоснование: {reasoning}\n",
                ).format(
                    algorithm=result.algorithm,
                    confidence=result.confidence,
                    reasoning=result.reasoning,
                )
            )
            if hasattr(result, "alternatives") and result.alternatives:
                result_text += QCoreApplication.translate("CVMessages", "\nАльтернативы:\n")
                for alt in result.alternatives:
                    result_text += f"  • {alt.get('algorithm', '?')} ({alt.get('confidence', 0):.0%})\n"
        elif hasattr(result, "params"):
            # HeuristicResult
            result_text = (
                QCoreApplication.translate(
                    "CVMessages",
                    "Параметры: {params}\n"
                    "Уверенность: {confidence:.0%}\n"
                    "Объяснение: {explanation}\n",
                ).format(
                    params=result.params,
                    confidence=result.confidence,
                    explanation=result.explanation,
                )
            )
        else:
            # Just a string or a dict
            result_text = str(result)

        self.thinking_text.setPlainText(result_text)

        self.status_label.setText(
            self.tr("Нажмите 'Закрыть' для применения результата")
        )
        self.status_label.setStyleSheet("color: #28a745;")

        # Show the close button or finish immediately, depending on the mode.
        self.cancel_btn.setVisible(False)
        self.close_btn.setVisible(not self._close_on_completion)
        self._emit_completion_once(True, result)
        if self._close_on_completion:
            self.accept()

    def _on_error(self, error_msg: str):
        """Handle an error — show the message, the dialog stays open."""
        self._error = error_msg
        self._update_timer.stop()

        # Stop the progress animation
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setStyleSheet("""
            QProgressBar::chunk {
                background-color: #f44336;
            }
        """)

        # Update the title
        self.title_label.setText(self.tr("Ошибка"))
        self.title_label.setStyleSheet("color: #f44336; font-weight: bold;")

        # Show the error details in the text field
        self.thinking_label.setText(self.tr("Подробности ошибки:"))
        self.thinking_text.clear()
        self.thinking_text.setPlainText(
            self.tr('Ошибка: {0}\n\nВозможные причины:\n• Невалидный JSON в ответе модели\n• Модель не поддерживает vision\n• Сервер LLM недоступен\n• Проблема с сетью\n\nРекомендации:\n• Попробуйте ещё раз\n• Используйте другую модель\n• Проверьте работу Ollama').format(error_msg)
        )

        # Update the status
        self.status_label.setText(self.tr("Нажмите 'Закрыть' для продолжения"))
        self.status_label.setStyleSheet("color: #ff9800;")

        # Show the close button
        self.cancel_btn.setVisible(False)
        self.close_btn.setStyleSheet("""
            QPushButton {
                background-color: #607D8B;
                color: white;
                border: none;
                padding: 6px 12px;
                border-radius: 4px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #546E7A;
            }
        """)
        self.close_btn.setText(self.tr("Закрыть"))
        self.close_btn.setVisible(not self._close_on_completion)
        self._emit_completion_once(False, error_msg)
        if self._close_on_completion:
            self.reject()

    def _on_progress(self, text: str):
        """Handle intermediate text."""
        self._append_progress(text)
        if text:
            self.status_label.setText(str(text))
            self.status_label.setStyleSheet("color: #888;")

    def run_task(self, task_func: Callable[[], Any]) -> tuple[bool, Any]:
        """
        Start the task and show the dialog.

        Args:
            task_func: Function to execute (must return a result)

        Returns:
            Tuple (success, result or error)
        """
        if not require_qt_gui_thread("run LLM progress dialog", logger):
            raise RuntimeError("LLMProgressDialog.run_task must run on the Qt GUI thread")

        self._close_on_completion = True
        self._delete_on_finish = False
        self._start_task(task_func)

        # Show the dialog (blocking call)
        loop = QEventLoop(self)
        self.finished.connect(loop.quit)
        self._show_without_activation()
        loop.exec()

        # Cleanup
        self._cleanup_thread(detach_if_running=True)

        if self._result is not None:
            return True, self._result
        elif self._cancelled:
            return False, "Отменено пользователем"
        elif self._error:
            return False, self._error
        else:
            return False, QCoreApplication.translate("CVMessages", "Неизвестная ошибка")

    def run_task_async(
        self,
        task_func: Callable[[], Any],
        on_complete: Optional[Callable[[bool, Any], None]] = None,
        show_dialog: bool = True,
    ) -> None:
        """Start the task without blocking and return control to the UI immediately."""
        if not require_qt_gui_thread("run async LLM progress dialog", logger):
            raise RuntimeError(
                "LLMProgressDialog.run_task_async must run on the Qt GUI thread"
            )

        def _completion_callback(ok: bool, result: Any) -> None:
            try:
                if on_complete is not None:
                    on_complete(ok, result)
            finally:
                try:
                    self.task_completed.disconnect(_completion_callback)
                except Exception:
                    pass
                self._cleanup_thread(detach_if_running=True)
                if self._delete_on_finish:
                    self.deleteLater()

        self.task_completed.connect(_completion_callback)
        self._close_on_completion = not show_dialog
        self._delete_on_finish = not show_dialog
        if show_dialog:
            self.finished.connect(self.deleteLater)
        self._start_task(task_func)
        if show_dialog:
            self._show_without_activation()

    @property
    def was_cancelled(self) -> bool:
        """Whether the request was cancelled."""
        return self._cancelled

    @property
    def result(self):
        """Execution result."""
        return self._result

    @property
    def error(self) -> Optional[str]:
        """Error message."""
        return self._error


def _detached_llm_task_count_for_tests() -> int:
    return len(_DETACHED_LLM_TASKS)


def show_llm_error_dialog(parent, error_msg: str, title: str = "Ошибка VLM"):
    """Show the dialog with an LLM error."""
    from PySide6.QtWidgets import QMessageBox
    from ui_common.non_blocking_dialogs import show_non_blocking_dialog

    if not require_qt_gui_thread("show LLM error dialog", logger):
        return

    msg_box = QMessageBox(parent)
    msg_box.setIcon(QMessageBox.Icon.Warning)
    msg_box.setWindowTitle(title)
    msg_box.setText(
        QCoreApplication.translate(
            "AutoTuneLLMDialog",
            "Не удалось получить ответ от модели",
        )
    )
    msg_box.setInformativeText(error_msg)
    msg_box.setDetailedText(
        QCoreApplication.translate(
            "AutoTuneLLMDialog",
            "Возможные причины:\n"
            "• Модель слишком медленная для обработки изображений\n"
            "• Недостаточно памяти GPU/RAM\n"
            "• Сервер LLM недоступен\n"
            "• Истёк таймаут ожидания\n\n"
            "Рекомендации:\n"
            "• Используйте более лёгкую модель\n"
            "• Увеличьте таймаут в настройках\n"
            "• Проверьте работу Ollama/LM Studio\n"
            "• Выберите CV-модель с поддержкой image input",
        )
    )
    msg_box.setStandardButtons(QMessageBox.StandardButton.Ok)
    show_non_blocking_dialog(msg_box, owner=parent)


def show_llm_warning_dialog(parent, warning_msg: str, title: str = "Предупреждение VLM"):
    """Show the user an explicit warning from the LLM/runtime."""
    from PySide6.QtWidgets import QMessageBox
    from ui_common.non_blocking_dialogs import show_non_blocking_dialog

    if not require_qt_gui_thread("show LLM warning dialog", logger):
        return

    msg_box = QMessageBox(parent)
    msg_box.setIcon(QMessageBox.Icon.Warning)
    msg_box.setWindowTitle(title)
    msg_box.setText(
        QCoreApplication.translate(
            "AutoTuneLLMDialog",
            "Модель продолжила работу с ограничениями",
        )
    )
    msg_box.setInformativeText(warning_msg)
    msg_box.setDetailedText(
        QCoreApplication.translate(
            "AutoTuneLLMDialog",
            "Что это значит:\n"
            "• модель не получила изображение и работала только по текстовому описанию\n"
            "• качество выбора алгоритма и параметров может быть ниже обычного\n\n"
            "Что лучше сделать:\n"
            "• выбрать CV-модель с поддержкой vision\n"
            "• для codegen и CV использовать разные модели при необходимости\n"
            "• если результат слабый, выбрать другую multimodal-модель",
        )
    )
    msg_box.setStandardButtons(QMessageBox.StandardButton.Ok)
    show_non_blocking_dialog(msg_box, owner=parent)
