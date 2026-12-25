from typing import List, Dict, Union, Iterable, Optional, Any
import math
from .base_recognizer import BaseRecognizer
from screph_process.messages import translate


class BaseStreamingRecognizer(BaseRecognizer):
    """
    Base class for streaming recognizers.
    Implements the common logic of splitting audio into chunks and working with files.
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
        """Calculates the chunk size in bytes from the duration in ms."""
        if target_ms is None:
            target_ms = self.TARGET_CHUNK_MS

        # 16-bit audio = 2 bytes per sample
        bytes_per_sample = 2
        bytes_per_second = max(1, self.sample_rate * self.channels * bytes_per_sample)
        return int(bytes_per_second * (target_ms / 1000.0))

    def _chunk_audio_generator(self, audio_bytes: bytes) -> Iterable[bytes]:
        """Generator that splits audio bytes into chunks."""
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
        """Common implementation of reading a file and sending it to the stream."""
        try:
            with open(file_path, "rb") as f:
                data = f.read()
            return self._call_streaming(data)
        except FileNotFoundError:
            self._emit_error(translate(
                "VoiceMessages",
                "Файл не найден: {file_path}",
            ).format(file_path=file_path))
            return []
        except Exception as e:
            self._emit_error(translate(
                "VoiceMessages",
                "Ошибка чтения файла {file_path}: {e}",
            ).format(file_path=file_path, e=e))
            return []

    def recognize_audio_data(
        self,
        audio_data: bytes,
        sample_rate: int = None,
        channels: int = 1,
        sample_width: int = 2,
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        """Common implementation of preparing data for the stream."""
        if sample_rate:
            self.sample_rate = sample_rate
        self.channels = channels or 1

        if not audio_data:
            return []

        return self._call_streaming(audio_data)

    def _call_streaming(self, audio_bytes: bytes) -> List[Dict[str, Any]]:
        """Must be implemented in subclasses."""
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
