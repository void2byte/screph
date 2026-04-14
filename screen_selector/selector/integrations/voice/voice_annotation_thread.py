"""
Модуль для работы с голосовыми аннотациями в отдельном потоке.
"""

import logging
from PySide6.QtCore import QThread, Signal, QPoint, QObject

# Настройка логгера
logger = logging.getLogger(__name__)


class VoiceAnnotationWorker(QObject):
    """Рабочий класс для выполнения операций с голосовой аннотацией в отдельном потоке"""

    # Сигналы для коммуникации с основным потоком
    finished = Signal()  # Сигнал о завершении работы
    position_widget = Signal(QPoint)  # Сигнал для позиционирования виджета
    show_widget = Signal()  # Сигнал для показа виджета
    start_recording = Signal()  # Сигнал для начала записи
    error_occurred = Signal(str, str)  # code, detail

    def __init__(self, parent=None):
        super().__init__(parent)

    def process(self):
        """Основной метод обработки голосовой аннотации"""
        logger.debug("[ГОЛОСОВАЯ АННОТАЦИЯ ПОТОК] Начало работы потока")
        try:
            # Если передана позиция, эмитим сигнал для позиционирования виджета
            if hasattr(self, "pos") and self.pos:
                logger.debug(
                    f"[ГОЛОСОВАЯ АННОТАЦИЯ ПОТОК] Устанавливаем позицию виджета: {self.pos.x()}, {self.pos.y()}"
                )
                self.position_widget.emit(self.pos)

            # Эмитим сигнал для показа виджета
            logger.debug("[ГОЛОСОВАЯ АННОТАЦИЯ ПОТОК] Показываем виджет")
            self.show_widget.emit()

            # Эмитим сигнал для начала записи
            logger.debug("[ГОЛОСОВАЯ АННОТАЦИЯ ПОТОК] Запускаем запись")
            self.start_recording.emit()
        except Exception as e:
            logger.exception(
                "VA-TH-010: Ошибка в процессе работы потока голосовой аннотации",
                exc_info=True,
            )
            try:
                self.error_occurred.emit("VA-TH-010", str(e))
            except Exception:
                pass
        finally:
            # Эмитим сигнал о завершении работы
            logger.debug("[ГОЛОСОВАЯ АННОТАЦИЯ ПОТОК] Работа потока завершена")
            self.finished.emit()


class VoiceAnnotationThread(QThread):
    """Класс потока для работы с голосовой аннотацией"""

    error_occurred = Signal(str, str)  # code, detail

    def __init__(self, parent=None):
        super().__init__(parent)

        # Создаем рабочий объект
        self.worker = VoiceAnnotationWorker()
        self.worker.moveToThread(self)

        # Подключаем сигналы
        self.started.connect(self.worker.process)
        self.worker.finished.connect(self.quit)
        self.finished.connect(self._on_thread_finished)
        # Пробрасываем ошибки наверх
        self.worker.error_occurred.connect(self.error_occurred)

        # Флаг для отслеживания состояния потока
        self.is_running = False

    def _on_thread_finished(self):
        self.is_running = False

    def run_with_position(self, pos=None):
        """
        Запуск потока с передачей позиции

        Args:
            pos: Позиция для отображения виджета (QPoint)
        """
        if self.isRunning():
            logger.debug("[ГОЛОСОВАЯ АННОТАЦИЯ ПОТОК] Поток уже запущен")
            return

        # Сохраняем позицию для передачи в рабочий объект
        self.worker.pos = pos

        # Запускаем поток
        logger.debug("[ГОЛОСОВАЯ АННОТАЦИЯ ПОТОК] Запуск потока")
        self.is_running = True
        self.start()

    def connect_signals(self, voice_annotation_widget):
        """
        Подключение сигналов к виджету голосовой аннотации

        Args:
            voice_annotation_widget: Виджет голосовой аннотации
        """
        if not voice_annotation_widget:
            logger.warning("[ГОЛОСОВАЯ АННОТАЦИЯ ПОТОК] Виджет не передан")
            return

        # Подключаем сигналы рабочего объекта к методам виджета
        try:
            self.worker.position_widget.connect(
                lambda pos: voice_annotation_widget.move(pos)
            )
            self.worker.show_widget.connect(voice_annotation_widget.show)
            self.worker.start_recording.connect(voice_annotation_widget.start_recording)
            logger.debug("[ГОЛОСОВАЯ АННОТАЦИЯ ПОТОК] Сигналы подключены")
        except Exception as e:
            logger.exception(
                "VA-TH-020: Ошибка подключения сигналов потока к виджету", exc_info=True
            )
            try:
                self.error_occurred.emit("VA-TH-020", str(e))
            except Exception:
                pass
