"""
Widget for showing the RAM usage of models.
"""

import logging
import os
from PySide6.QtWidgets import QLabel
from PySide6.QtCore import QCoreApplication, QTimer

from .constants import RAM_COLORS, RAM_THRESHOLDS, STYLES

logger = logging.getLogger(__name__)


class RamUsageWidget(QLabel):
    """Widget for showing the RAM usage of loaded models."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setText(self.tr("RAM: вычисление..."))
        self.setStyleSheet(STYLES["ram_label"])
        self.setToolTip(
            self.tr("Память, занимаемая загруженными моделями (обновляется каждые 2 сек)")
        )

        # Auto-refresh timer
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.update_ram_usage)

    def start_monitoring(self, interval_ms: int = 2000):
        """Starts RAM monitoring."""
        self._timer.start(interval_ms)
        self.update_ram_usage()

    def stop_monitoring(self):
        """Stops RAM monitoring."""
        self._timer.stop()

    def update_ram_usage(self):
        """Updates the display of the models' RAM usage."""
        try:
            import psutil

            # Get the memory usage of the current process
            process = psutil.Process()
            memory_info = process.memory_info()

            # RSS (Resident Set Size) - memory actually in use
            rss_mb = memory_info.rss / (1024 * 1024)

            # Determine the status of the loaded models
            models_status = []

            # Check the Vosk model
            try:
                from voice_control.utils.vosk_model_loader import VoskModelManager

                manager = VoskModelManager.instance()
                model_info = manager.get_model_info()
                if manager.is_model_loaded() and model_info:
                    model_name = model_info.get("name") or "Vosk"
                    models_status.append(f"STT: {model_name}")
            except Exception:
                logger.debug("Failed to get the Vosk model status", exc_info=True)

            # Check the punctuation model
            try:
                from voice_control.utils.punctuation_restorer import PunctuationRestorer

                if PunctuationRestorer._model_loaded:
                    punc_path = PunctuationRestorer._loaded_model_path or "punctuation"
                    punc_name = (
                        os.path.basename(punc_path)
                        if punc_path and os.path.exists(punc_path)
                        else "Punctuation"
                    )
                    models_status.append(QCoreApplication.translate(
                        "VoiceMessages",
                        "Пунктуация: {punc_name}",
                    ).format(punc_name=punc_name))
            except (ImportError, AttributeError):
                pass

            # Build the text
            if models_status:
                models_text = ", ".join(models_status)
                text = f"RAM: {rss_mb:.0f} MB ({models_text})"
                color = self._get_ram_color(rss_mb)
            else:
                text = QCoreApplication.translate(
                    "VoiceMessages",
                    "RAM: {rss_mb:.0f} MB (модели не загружены)",
                ).format(rss_mb=rss_mb)
                color = RAM_COLORS["none"]

            self.setText(text)
            self.setStyleSheet(f"color: {color}; font-size: 11px;")

        except ImportError:
            self.setText(self.tr("RAM: psutil не установлен"))
            self.setStyleSheet("color: #999; font-size: 11px;")
        except Exception as e:
            logger.debug(f"Error updating RAM: {e}")
            self.setText(self.tr("RAM: ошибка"))

    def _get_ram_color(self, rss_mb: float) -> str:
        """Returns a colour depending on RAM usage."""
        if rss_mb < RAM_THRESHOLDS["medium"]:
            return RAM_COLORS["low"]
        elif rss_mb < RAM_THRESHOLDS["high"]:
            return RAM_COLORS["medium"]
        else:
            return RAM_COLORS["high"]
