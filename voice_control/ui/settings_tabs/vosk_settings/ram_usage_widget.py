"""
Виджет для отображения использования RAM моделями.
"""

import logging
import os
from PySide6.QtWidgets import QLabel
from PySide6.QtCore import QTimer

from .constants import RAM_COLORS, RAM_THRESHOLDS, STYLES

logger = logging.getLogger(__name__)


class RamUsageWidget(QLabel):
    """Виджет для отображения использования RAM загруженными моделями."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setText("🧠 RAM: вычисление...")
        self.setStyleSheet(STYLES["ram_label"])
        self.setToolTip(
            "Память, занимаемая загруженными моделями (обновляется каждые 2 сек)"
        )

        # Таймер автообновления
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update_ram_usage)

    def start_monitoring(self, interval_ms: int = 2000):
        """Запускает мониторинг RAM."""
        self._timer.start(interval_ms)
        self.update_ram_usage()

    def stop_monitoring(self):
        """Останавливает мониторинг RAM."""
        self._timer.stop()

    def update_ram_usage(self):
        """Обновляет отображение использования RAM моделями."""
        try:
            import psutil

            # Получаем использование памяти текущим процессом
            process = psutil.Process()
            memory_info = process.memory_info()

            # RSS (Resident Set Size) - фактически используемая память
            rss_mb = memory_info.rss / (1024 * 1024)

            # Определяем статус загруженных моделей
            models_status = []

            # Проверяем Vosk модель
            try:
                from voice_control.utils.vosk_model_loader import VoskModelLoader

                if (
                    hasattr(VoskModelLoader, "_current_model")
                    and VoskModelLoader._current_model is not None
                ):
                    vosk_path = getattr(VoskModelLoader, "_current_model_path", None)
                    model_name = os.path.basename(vosk_path) if vosk_path else "Vosk"
                    models_status.append(f"🎤 {model_name}")
            except (ImportError, AttributeError):
                pass

            # Проверяем модель пунктуации
            try:
                from voice_control.utils.punctuation_restorer import PunctuationRestorer

                if PunctuationRestorer._model_loaded:
                    punc_path = PunctuationRestorer._loaded_model_path or "punctuation"
                    punc_name = (
                        os.path.basename(punc_path)
                        if punc_path and os.path.exists(punc_path)
                        else "Punctuation"
                    )
                    models_status.append(f"🔤 {punc_name}")
            except (ImportError, AttributeError):
                pass

            # Формируем текст
            if models_status:
                models_text = ", ".join(models_status)
                text = f"🧠 {rss_mb:.0f} MB ({models_text})"
                color = self._get_ram_color(rss_mb)
            else:
                text = f"🧠 {rss_mb:.0f} MB (модели не загружены)"
                color = RAM_COLORS["none"]

            self.setText(text)
            self.setStyleSheet(f"color: {color}; font-size: 11px;")

        except ImportError:
            self.setText("🧠 RAM: psutil не установлен")
            self.setStyleSheet("color: #999; font-size: 11px;")
        except Exception as e:
            logger.debug(f"Ошибка обновления RAM: {e}")
            self.setText("🧠 RAM: ошибка")

    def _get_ram_color(self, rss_mb: float) -> str:
        """Возвращает цвет в зависимости от использования RAM."""
        if rss_mb < RAM_THRESHOLDS["medium"]:
            return RAM_COLORS["low"]
        elif rss_mb < RAM_THRESHOLDS["high"]:
            return RAM_COLORS["medium"]
        else:
            return RAM_COLORS["high"]
