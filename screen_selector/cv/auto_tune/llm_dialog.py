"""
Диалог прогресса для LLM запросов.

Показывает:
- Таймер ожидания
- Кнопку отмены
- Промежуточные результаты (если поддерживается streaming)
"""

import time
import logging
from typing import Optional, Callable, Any

from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QProgressBar,
    QFrame,
)
from PySide6.QtCore import Qt, QTimer, Signal, QThread, QObject, QEventLoop
from PySide6.QtGui import QFont

logger = logging.getLogger(__name__)


class LLMWorker(QObject):
    """Воркер для выполнения LLM запроса в фоне."""

    finished = Signal(object)  # Результат или None при ошибке
    error = Signal(str)  # Сообщение об ошибке
    progress = Signal(str)  # Промежуточный текст (для стриминга)

    def __init__(self, task_func: Callable[[], Any], parent: Optional[QObject] = None):
        super().__init__(parent)
        self.task_func = task_func
        self._cancelled = False

    def cancel(self):
        """Отменить выполнение."""
        self._cancelled = True

    def run(self):
        """Выполнить задачу."""
        if self._cancelled:
            self.error.emit("Отменено пользователем")
            return

        try:
            result = self.task_func()
            if not self._cancelled:
                self.finished.emit(result)
        except Exception as e:
            if not self._cancelled:
                self.error.emit(str(e))


class LLMProgressDialog(QDialog):
    """Диалог прогресса для LLM запросов с таймером и отменой."""

    task_completed = Signal(bool, object)

    def __init__(
        self,
        parent=None,
        title: str = "Ожидание ответа от LLM",
        message: str = "Модель обрабатывает запрос...",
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
        self._raw_response = None  # Сырой ответ от модели
        self._completion_emitted = False

        self._setup_ui(message)
        self._setup_timer()
        self._configure_non_activating_window()

    def _configure_non_activating_window(self) -> None:
        """Показывать окно без перехвата фокуса у других рабочих окон."""
        try:
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        except Exception:
            pass

    def _show_without_activation(self) -> None:
        """Показать диалог, не делая его активным окном."""
        try:
            if self.windowState() & Qt.WindowState.WindowMinimized:
                self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        except Exception:
            pass
        self.show()

    def _setup_ui(self, message: str):
        """Создание UI."""
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(12, 12, 12, 12)

        # Заголовок
        self.title_label = QLabel(message)
        self.title_label.setFont(QFont("Segoe UI", 10))
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title_label)

        # Прогресс-бар с таймером слева
        progress_frame = QFrame()
        progress_layout = QHBoxLayout(progress_frame)
        progress_layout.setContentsMargins(0, 4, 0, 4)
        progress_layout.setSpacing(8)

        # Таймер (компактный)
        self.timer_label = QLabel("⏱ 00:00")
        self.timer_label.setFont(QFont("Consolas", 10))
        self.timer_label.setStyleSheet("color: #2196F3;")
        self.timer_label.setFixedWidth(70)
        progress_layout.addWidget(self.timer_label)

        # Индикатор прогресса (бесконечный)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # Бесконечный прогресс
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(16)
        progress_layout.addWidget(self.progress_bar, 1)

        layout.addWidget(progress_frame)

        # Область для результатов (большое текстовое поле)
        self.thinking_label = QLabel(self.tr("📝 Ответ модели:"))
        self.thinking_label.setFont(QFont("Segoe UI", 9))
        layout.addWidget(self.thinking_label)

        self.thinking_text = QTextEdit()
        self.thinking_text.setReadOnly(True)
        self.thinking_text.setPlaceholderText(
            self.tr("Здесь будет отображаться ответ модели...")
        )
        self.thinking_text.setMinimumHeight(200)

        self.thinking_text.setFont(QFont("Consolas", 9))
        self.thinking_text.setStyleSheet("""
            QTextEdit {
                background-color: #1e1e1e;
                color: #d4d4d4;
                border: 1px solid #3c3c3c;
                border-radius: 4px;
                padding: 4px;
            }
        """)
        layout.addWidget(self.thinking_text, 1)  # Растягивается

        # Статус
        self.status_label = QLabel("")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setFont(QFont("Segoe UI", 9))
        self.status_label.setStyleSheet("color: #888;")
        layout.addWidget(self.status_label)

        # Кнопки
        button_layout = QHBoxLayout()
        button_layout.setSpacing(8)

        self.cancel_btn = QPushButton(self.tr("❌ Отменить"))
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

        # Кнопка "Закрыть" (изначально скрыта)
        self.close_btn = QPushButton(self.tr("✅ Закрыть"))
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
        """Настройка таймера обновления."""
        self._update_timer = QTimer(self)
        self._update_timer.timeout.connect(self._update_elapsed_time)

    def _cleanup_thread(self):
        """Аккуратно очистить ссылки на worker/thread."""
        thread = self._thread
        if thread is not None and thread.isRunning():
            thread.quit()
            thread.wait(1000)
        self._thread = None
        self._worker = None

    def _start_task(self, task_func: Callable[[], Any]) -> None:
        """Запустить worker без блокировки главного UI-потока."""
        self._result = None
        self._error = None
        self._cancelled = False
        self._completion_emitted = False
        self._start_time = time.time()
        self._update_timer.start(100)

        self._thread = QThread()
        self._worker = LLMWorker(task_func)
        self._worker.moveToThread(self._thread)

        self._thread.started.connect(self._worker.run)
        self._worker.finished.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._thread.quit)
        self._worker.error.connect(self._thread.quit)
        self._thread.finished.connect(self._cleanup_thread)

        self._thread.start()

    def _emit_completion_once(self, ok: bool, payload: Any) -> None:
        if self._completion_emitted:
            return
        self._completion_emitted = True
        self.task_completed.emit(ok, payload)

    def _update_elapsed_time(self):
        """Обновление отображения прошедшего времени."""
        if self._start_time is None:
            return

        elapsed = time.time() - self._start_time
        minutes = int(elapsed // 60)
        seconds = int(elapsed % 60)
        self.timer_label.setText(f"⏱ {minutes:02d}:{seconds:02d}")

        # Меняем цвет в зависимости от времени
        if elapsed > 120:  # > 2 минут - красный
            self.timer_label.setStyleSheet("color: #f44336;")
        elif elapsed > 60:  # > 1 минуты - оранжевый
            self.timer_label.setStyleSheet("color: #ff9800;")
        else:
            self.timer_label.setStyleSheet("color: #2196F3;")

    def _on_cancel(self):
        """Обработка нажатия кнопки отмены."""
        self._cancelled = True
        if self._worker:
            self._worker.cancel()

        self._update_timer.stop()

        # Останавливаем анимацию
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)

        self.title_label.setText(self.tr("⚠️ Запрос отменён"))
        self.title_label.setStyleSheet("color: #ff9800;")

        self.status_label.setText(self.tr("Запрос был отменён пользователем"))
        self.status_label.setStyleSheet("color: #ff9800;")

        self.thinking_text.setPlainText(self.tr("Запрос отменён пользователем."))

        # Показываем кнопку закрыть
        self.cancel_btn.setVisible(False)
        self.close_btn.setVisible(False)
        self._emit_completion_once(False, "Отменено пользователем")
        self.reject()

    def _on_finished(self, result):
        """Обработка успешного завершения — показываем результат, диалог остаётся открытым."""
        self._result = result
        self._update_timer.stop()

        # Останавливаем анимацию и показываем успех
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.progress_bar.setStyleSheet("""
            QProgressBar::chunk {
                background-color: #28a745;
            }
        """)

        self.title_label.setText(self.tr("✅ Ответ получен"))
        self.title_label.setStyleSheet("color: #28a745; font-weight: bold;")

        # Показываем результат в текстовом поле
        self.thinking_label.setText(self.tr("📋 Результат:"))
        self.thinking_text.clear()

        # Форматируем результат
        if hasattr(result, "algorithm"):
            # AlgorithmSuggestion
            result_text = (
                f"Алгоритм: {result.algorithm}\n"
                f"Уверенность: {result.confidence:.0%}\n"
                f"Обоснование: {result.reasoning}\n"
            )
            if hasattr(result, "alternatives") and result.alternatives:
                result_text += "\nАльтернативы:\n"
                for alt in result.alternatives:
                    result_text += f"  • {alt.get('algorithm', '?')} ({alt.get('confidence', 0):.0%})\n"
        elif hasattr(result, "params"):
            # HeuristicResult
            result_text = (
                f"Параметры: {result.params}\n"
                f"Уверенность: {result.confidence:.0%}\n"
                f"Объяснение: {result.explanation}\n"
            )
        else:
            # Просто строка или dict
            result_text = str(result)

        self.thinking_text.setPlainText(result_text)

        self.status_label.setText(
            self.tr("Нажмите 'Закрыть' для применения результата")
        )
        self.status_label.setStyleSheet("color: #28a745;")

        # Показываем кнопку закрыть
        self.cancel_btn.setVisible(False)
        self.close_btn.setVisible(False)
        self._emit_completion_once(True, result)
        self.accept()

    def _on_error(self, error_msg: str):
        """Обработка ошибки — показываем сообщение, диалог остаётся открытым."""
        self._error = error_msg
        self._update_timer.stop()

        # Останавливаем анимацию прогресса
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setStyleSheet("""
            QProgressBar::chunk {
                background-color: #f44336;
            }
        """)

        # Обновляем заголовок
        self.title_label.setText(self.tr("❌ Ошибка"))
        self.title_label.setStyleSheet("color: #f44336; font-weight: bold;")

        # Показываем подробности ошибки в текстовом поле
        self.thinking_label.setText(self.tr("📋 Подробности ошибки:"))
        self.thinking_text.clear()
        self.thinking_text.setPlainText(
            f"Ошибка: {error_msg}\n\n"
            "Возможные причины:\n"
            "• Невалидный JSON в ответе модели\n"
            "• Модель не поддерживает vision\n"
            "• Сервер LLM недоступен\n"
            "• Проблема с сетью\n\n"
            "Рекомендации:\n"
            "• Попробуйте ещё раз\n"
            "• Используйте другую модель\n"
            "• Проверьте работу Ollama"
        )

        # Обновляем статус
        self.status_label.setText(self.tr("Нажмите 'Закрыть' для продолжения"))
        self.status_label.setStyleSheet("color: #ff9800;")

        # Показываем кнопку закрыть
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
        self.close_btn.setText(self.tr("🔙 Закрыть"))
        self.close_btn.setVisible(False)
        self._emit_completion_once(False, error_msg)
        self.reject()

    def _on_progress(self, text: str):
        """Обработка промежуточного текста."""
        self.thinking_text.append(text)
        # Прокручиваем вниз
        scrollbar = self.thinking_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def run_task(self, task_func: Callable[[], Any]) -> tuple[bool, Any]:
        """
        Запустить задачу и показать диалог.

        Args:
            task_func: Функция для выполнения (должна возвращать результат)

        Returns:
            Tuple (успех, результат или ошибка)
        """
        self._start_task(task_func)

        # Показываем диалог (блокирующий вызов)
        loop = QEventLoop(self)
        self.finished.connect(loop.quit)
        self._show_without_activation()
        loop.exec()

        # Очистка
        self._cleanup_thread()

        if self._result is not None:
            return True, self._result
        elif self._cancelled:
            return False, "Отменено пользователем"
        elif self._error:
            return False, self._error
        else:
            return False, "Неизвестная ошибка"

    def run_task_async(
        self,
        task_func: Callable[[], Any],
        on_complete: Optional[Callable[[bool, Any], None]] = None,
        show_dialog: bool = True,
    ) -> None:
        """Запустить задачу неблокирующе и вернуть управление UI сразу."""

        def _completion_callback(ok: bool, result: Any) -> None:
            try:
                if on_complete is not None:
                    on_complete(ok, result)
            finally:
                try:
                    self.task_completed.disconnect(_completion_callback)
                except Exception:
                    pass
                self._cleanup_thread()
                self.deleteLater()

        self.task_completed.connect(_completion_callback)
        self._start_task(task_func)
        if show_dialog:
            self._show_without_activation()

    @property
    def was_cancelled(self) -> bool:
        """Был ли запрос отменён."""
        return self._cancelled

    @property
    def result(self):
        """Результат выполнения."""
        return self._result

    @property
    def error(self) -> Optional[str]:
        """Сообщение об ошибке."""
        return self._error


def show_llm_error_dialog(parent, error_msg: str, title: str = "Ошибка LLM"):
    """Показать диалог с ошибкой LLM."""
    from PySide6.QtWidgets import QMessageBox

    msg_box = QMessageBox(parent)
    msg_box.setIcon(QMessageBox.Icon.Warning)
    msg_box.setWindowTitle(title)
    msg_box.setText(
        parent.tr("Не удалось получить ответ от модели")
        if hasattr(parent, "tr")
        else "Не удалось получить ответ от модели"
    )
    msg_box.setInformativeText(error_msg)
    msg_box.setDetailedText(
        "Возможные причины:\n"
        "• Модель слишком медленная для обработки изображений\n"
        "• Недостаточно памяти GPU/RAM\n"
        "• Сервер LLM недоступен\n"
        "• Истёк таймаут ожидания\n\n"
        "Рекомендации:\n"
        "• Используйте более лёгкую модель\n"
        "• Увеличьте таймаут в настройках\n"
        "• Проверьте работу Ollama/LM Studio\n"
        "• Переключитесь на режим эвристик"
    )
    msg_box.setStandardButtons(QMessageBox.StandardButton.Ok)
    msg_box.exec()


def show_llm_warning_dialog(parent, warning_msg: str, title: str = "Предупреждение LLM"):
    """Показать явное предупреждение от LLM/runtime пользователю."""
    from PySide6.QtWidgets import QMessageBox

    msg_box = QMessageBox(parent)
    msg_box.setIcon(QMessageBox.Icon.Warning)
    msg_box.setWindowTitle(title)
    msg_box.setText(
        parent.tr("Модель продолжила работу с ограничениями")
        if hasattr(parent, "tr")
        else "Модель продолжила работу с ограничениями"
    )
    msg_box.setInformativeText(warning_msg)
    msg_box.setDetailedText(
        "Что это значит:\n"
        "• модель не получила изображение и работала только по текстовому описанию\n"
        "• качество выбора алгоритма и параметров может быть ниже обычного\n\n"
        "Что лучше сделать:\n"
        "• выбрать CV-модель с поддержкой vision\n"
        "• для codegen и CV использовать разные модели при необходимости\n"
        "• если результат слабый, переключиться на эвристики или другую multimodal-модель"
    )
    msg_box.setStandardButtons(QMessageBox.StandardButton.Ok)
    msg_box.exec()
