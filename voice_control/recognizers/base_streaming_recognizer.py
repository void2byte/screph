from typing import List, Dict, Union, Iterable, Optional, Any
import math
from .base_recognizer import BaseRecognizer


class BaseStreamingRecognizer(BaseRecognizer):
    """
    Базовый класс для потоковых распознавателей.
    Реализует общую логику разбиения аудио на чанки и работу с файлами.
    """

    TARGET_CHUNK_MS = 400

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.channels = int(self.config.get("channels", 1) or 1)
        self.sample_rate = int(self.config.get("sample_rate_hertz", 16000) or 16000)

        # Callbacks
        self._error_callbacks = []
        self._final_callbacks = []
        self._partial_callbacks = []

    @property
    def supports_streaming(self) -> bool:
        return True

    def _get_target_chunk_bytes(self, target_ms: int = None) -> int:
        """Вычисляет размер чанка в байтах на основе длительности в мс."""
        if target_ms is None:
            target_ms = self.TARGET_CHUNK_MS

        # 16-bit audio = 2 bytes per sample
        bytes_per_sample = 2
        bytes_per_second = max(1, self.sample_rate * self.channels * bytes_per_sample)
        return int(bytes_per_second * (target_ms / 1000.0))

    def _chunk_audio_generator(self, audio_bytes: bytes) -> Iterable[bytes]:
        """Генератор, разбивающий байты аудио на чанки."""
        target_bytes = self._get_target_chunk_bytes()
        pos = 0
        total = len(audio_bytes)
        while pos < total:
            chunk = audio_bytes[pos : pos + target_bytes]
            pos += target_bytes
            yield chunk

    def recognize_file(
        self, file_path: str
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        """Общая реализация чтения файла и отправки в стрим."""
        try:
            with open(file_path, "rb") as f:
                data = f.read()
            return self._call_streaming(data)
        except FileNotFoundError:
            self._emit_error(f"Файл не найден: {file_path}")
            return []
        except Exception as e:
            self._emit_error(f"Ошибка чтения файла {file_path}: {e}")
            return []

    def recognize_audio_data(
        self,
        audio_data: bytes,
        sample_rate: int = None,
        channels: int = 1,
        sample_width: int = 2,
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        """Общая реализация подготовки данных для стрима."""
        if sample_rate:
            self.sample_rate = sample_rate
        self.channels = channels or 1

        if not audio_data:
            return []

        return self._call_streaming(audio_data)

    def _call_streaming(self, audio_bytes: bytes) -> List[Dict[str, Any]]:
        """Должен быть реализован в наследниках."""
        raise NotImplementedError

    # --- Callback management ---

    def add_partial_callback(self, callback) -> None:
        self._partial_callbacks.append(callback)

    def add_final_callback(self, callback) -> None:
        self._final_callbacks.append(callback)

    def add_error_callback(self, callback) -> None:
        self._error_callbacks.append(callback)

    def _emit_partial(self, texts: List[str]) -> None:
        for cb in self._partial_callbacks:
            try:
                cb(texts)
            except Exception:
                pass

    def _emit_final(self, texts: List[str]) -> None:
        for cb in self._final_callbacks:
            try:
                cb(texts)
            except Exception:
                pass

    def _emit_error(self, message: str) -> None:
        for cb in self._error_callbacks:
            try:
                cb(message)
            except Exception:
                pass
