"""
Streaming speech recognizer based on Vosk.

Local streaming implementation that sends LPCM chunks and handles partial/final results.

Key differences from Yandex:
- Yandex: partial/final events arrive asynchronously from the server over gRPC
- Vosk: results are obtained synchronously via AcceptWaveform/Result/PartialResult

Finalization mechanism:
- AcceptWaveform(chunk) returns True when a pause (EOU) is detected
- On True → call Result() to get the final result of the segment
- On False → call PartialResult() for a partial result
- FinalResult() — forced completion of the whole stream (when the session stops)
"""

import logging
import json
import os
import queue
import threading
from typing import Dict, Any, List, Union, Optional

from .base_streaming_recognizer import BaseStreamingRecognizer
from voice_control.utils.vosk_model_loader import VoskModelManager
from voice_control.utils.vosk_paths import resolve_vosk_model_path
from screph_process.messages import translate

# Attempt to import PunctuationRestorer
try:
    from voice_control.utils.punctuation_restorer import PunctuationRestorer

    PUNCTUATION_AVAILABLE = True
except ImportError:
    PUNCTUATION_AVAILABLE = False
    PunctuationRestorer = None

try:
    from vosk import Model, KaldiRecognizer, SetLogLevel

    VOSK_AVAILABLE = True
except ImportError:
    VOSK_AVAILABLE = False
    Model = None
    KaldiRecognizer = None

logger = logging.getLogger(__name__)


class VoskStreamingRecognizer(BaseStreamingRecognizer):
    """
    Vosk streaming recognizer for real-time recognition.

    Implements the BaseStreamingRecognizer interface for compatibility
    with VoiceStreamingController and other system components.

    Features:
    - Local recognition (no network)
    - Automatic end-of-utterance (EOU) detection through pause analysis
    - Support for word information with timestamps
    """

    TARGET_CHUNK_MS = 400  # Target chunk duration for real-time

    def __init__(self, config: Dict[str, Any]):
        """
        Initializes VoskStreamingRecognizer.

        Args:
            config: Configuration dictionary
                - model_path (str): Path to the Vosk model directory (required)
                - sample_rate (int): Sample rate, 16000 by default
                - language (str): Language code, for information

        Raises:
            RuntimeError: If the Vosk library is not installed
            ValueError: If model_path is not specified
            FileNotFoundError: If the model directory does not exist
        """
        if not VOSK_AVAILABLE:
            raise RuntimeError(
                translate(
                    "VoiceMessages",
                    "Библиотека Vosk недоступна. Установите или почините voice.local через "
                    "раздел «Зависимости».",
                )
            )

        # Important: save config BEFORE calling super().__init__(),
        # since BaseStreamingRecognizer uses self.config in its __init__
        self.config = config
        super().__init__(config)

        language_code = str(config.get("language", "ru") or "ru").split("-")[0].lower()
        raw_model_path = config.get("model_path")
        if raw_model_path:
            self.model_path = resolve_vosk_model_path(raw_model_path)
        else:
            raise ValueError(
                translate(
                    "VoiceMessages",
                    "model_path обязателен для VoskStreamingRecognizer. Укажите "
                    "voice_recognition.vosk.model_path или установите модель через раздел "
                    "«Зависимости».",
                )
            )

        if not os.path.exists(self.model_path):
            raise FileNotFoundError(
                translate(
                    "VoiceMessages",
                    "Директория с моделью Vosk не найдена: {model_path}",
                ).format(model_path=self.model_path)
            )

        self.sample_rate = int(config.get("sample_rate", 16000))
        self.language = language_code
        self.channels = 1  # Vosk requires mono

        # Punctuation parameters
        self.punctuation_enabled = config.get("punctuation_enabled", False)
        raw_punctuation_path = config.get("punctuation_model_path", "")
        if raw_punctuation_path:
            self.punctuation_model_path = resolve_vosk_model_path(raw_punctuation_path)
        else:
            self.punctuation_model_path = ""
        self._punctuation_restorer: Optional["PunctuationRestorer"] = None

        SetLogLevel(-1)

        manager = VoskModelManager()
        if not manager.load_model(
            self.model_path, parent_widget=None, show_dialog=True
        ):
            raise RuntimeError(translate(
                "VoiceMessages",
                "Не удалось загрузить модель Vosk: {model_path}",
            ).format(model_path=self.model_path))
        self._model: Optional[Model] = manager.current_model

        # The recognizer is created when the session starts
        self._recognizer: Optional[KaldiRecognizer] = None

        # Chunk queue for the live session
        self._chunk_queue: queue.Queue[bytes] = queue.Queue(maxsize=100)
        self._stream_stop = False
        self._stream_thread: Optional[threading.Thread] = None

        # Final text accumulated during the session
        self._accumulated_text: List[str] = []

        # Lock for thread-safe access to recognizer
        self._recognizer_lock = threading.Lock()

        # Initialize PunctuationRestorer
        self._init_punctuation_restorer()

    def _init_punctuation_restorer(self) -> None:
        """Initializes PunctuationRestorer if punctuation is enabled."""
        logger.info(
            f"[Punctuation/Streaming] Check: enabled={self.punctuation_enabled}, model_path='{self.punctuation_model_path}'"
        )

        if not self.punctuation_enabled:
            logger.info("[Punctuation/Streaming] Disabled in the settings")
            return

        if not PUNCTUATION_AVAILABLE:
            logger.error("[Punctuation/Streaming] The PunctuationRestorer module is unavailable")
            return

        try:
            if self.punctuation_model_path and os.path.exists(
                self.punctuation_model_path
            ):
                logger.info(
                    f"[Punctuation/Streaming] Creating with a local model: {self.punctuation_model_path}"
                )
                self._punctuation_restorer = PunctuationRestorer(
                    model_path=self.punctuation_model_path
                )
            else:
                logger.info(
                    f"[Punctuation/Streaming] Creating with a HuggingFace model for language: {self.language}"
                )
                self._punctuation_restorer = PunctuationRestorer(language=self.language)
            logger.info("[Punctuation/Streaming] PunctuationRestorer created successfully")
        except Exception as e:
            logger.error(
                f"[Punctuation/Streaming] Initialization error: {e}", exc_info=True
            )

    def _apply_punctuation(self, text: str) -> str:
        """Applies punctuation restoration to the text."""
        if not self._punctuation_restorer:
            return text
        try:
            result = self._punctuation_restorer.restore(text)
            if result != text:
                logger.debug(
                    "[Punctuation/Streaming] Text changed: "
                    "input_chars=%d, output_chars=%d",
                    len(text),
                    len(result),
                )
            return result
        except Exception as e:
            logger.error(f"[Punctuation/Streaming] Error: {e}")
            return text

    @property
    def supports_streaming(self) -> bool:
        """Vosk supports streaming recognition."""
        return True

    def start_streaming_session(self) -> None:
        """
        Start of a live streaming session.

        Creates a new KaldiRecognizer and starts a background thread
        to process audio chunks from the queue.
        """
        if self._stream_thread and self._stream_thread.is_alive():
            logger.warning("A streaming session is already active")
            return

        # Create a new recognizer for the session
        # (important: do not reuse the old one, since it accumulates state)
        with self._recognizer_lock:
            self._recognizer = KaldiRecognizer(self._model, self.sample_rate)
            self._recognizer.SetWords(True)  # Enable word timestamps

        self._stream_stop = False
        self._accumulated_text = []

        # Clear old chunks from the queue
        while not self._chunk_queue.empty():
            try:
                self._chunk_queue.get_nowait()
            except queue.Empty:
                break

        # Start the background processing thread
        self._stream_thread = threading.Thread(
            target=self._process_stream_loop, daemon=True, name="VoskStreamingThread"
        )
        self._stream_thread.start()
        logger.info("Vosk streaming session started")

    def stop_streaming_session(self) -> None:
        """
        Stops the live streaming session.

        Signals the thread to stop, gets the final result
        and cleans up resources.
        """
        self._stream_stop = True

        # Nudge the thread out of waiting on the queue
        try:
            self._chunk_queue.put_nowait(b"")
        except queue.Full:
            pass

        # Wait for the thread to finish
        if self._stream_thread:
            self._stream_thread.join(timeout=2.0)
            if self._stream_thread.is_alive():
                logger.warning("The Vosk thread did not finish within the timeout")

        # Get the final result (forced finalization)
        with self._recognizer_lock:
            if self._recognizer:
                try:
                    final_json = self._recognizer.FinalResult()
                    final = json.loads(final_json)
                    text = final.get("text", "").strip()
                    if text:
                        self._accumulated_text.append(text)
                        self._emit_final([text])
                        logger.debug(
                            "Final result on stop: chars=%d", len(text)
                        )
                except Exception as e:
                    logger.error(f"Error getting the final result: {e}")

        logger.info("Vosk streaming session stopped")

    def submit_chunk(self, chunk: bytes) -> None:
        """
        Sends an audio chunk to the processing queue.

        If the queue overflows, removes the oldest chunk.

        Args:
            chunk: Audio bytes (LPCM 16-bit mono)
        """
        if not chunk:
            return

        try:
            self._chunk_queue.put_nowait(chunk)
        except queue.Full:
            # If the queue is full, remove the old one and add the new one
            try:
                self._chunk_queue.get_nowait()
                self._chunk_queue.put_nowait(chunk)
            except queue.Empty:
                pass

    def _process_stream_loop(self) -> None:
        """
        Main loop of audio stream processing.

        Reads chunks from the queue and processes them through Vosk.
        Emits partial/final events through callbacks.
        """
        logger.debug("Vosk stream processing loop started")

        try:
            while not self._stream_stop:
                try:
                    # Wait for a chunk with a timeout
                    chunk = self._chunk_queue.get(timeout=0.5)

                    if not chunk:
                        # Empty chunk - stop signal
                        continue

                    with self._recognizer_lock:
                        if not self._recognizer:
                            continue

                        # Process the chunk
                        # AcceptWaveform returns True when a pause (EOU) is detected
                        is_final = self._recognizer.AcceptWaveform(chunk)

                        if is_final:
                            # Pause detected → final result of the segment
                            result_json = self._recognizer.Result()
                            result = json.loads(result_json)
                            text = result.get("text", "").strip()

                            if text:
                                # Apply punctuation to the final text
                                punctuated_text = self._apply_punctuation(text)
                                self._accumulated_text.append(punctuated_text)
                                self._emit_final([punctuated_text])
                                logger.debug(
                                    "Final (EOU): chars=%d", len(punctuated_text)
                                )
                        else:
                            # Partial result
                            partial_json = self._recognizer.PartialResult()
                            partial = json.loads(partial_json)
                            partial_text = partial.get("partial", "").strip()

                            if partial_text:
                                self._emit_partial([partial_text])
                                # Do not log every partial - too much output

                except queue.Empty:
                    # Timeout - keep waiting
                    continue
                except json.JSONDecodeError as e:
                    logger.error(f"Error parsing JSON from Vosk: {e}")
                except Exception as e:
                    logger.error(f"Error while processing a Vosk chunk: {e}")
                    self._emit_error(str(e))

        except Exception as e:
            logger.error(f"Critical error in the Vosk thread: {e}", exc_info=True)
            self._emit_error(translate("VoiceMessages", "Критическая ошибка: {e}").format(e=e))

        logger.debug("Vosk stream processing loop finished")

    def _call_streaming(
        self, audio_bytes: bytes
    ) -> List[Dict[str, Union[str, float, List]]]:
        """
        Processing of complete audio through the streaming API (for batch mode).

        Splits the audio into chunks and processes them sequentially.

        Args:
            audio_bytes: Complete audio data

        Returns:
            List of recognition results
        """
        # Create a separate recognizer for batch processing
        recognizer = KaldiRecognizer(self._model, self.sample_rate)
        recognizer.SetWords(True)

        results: List[Dict[str, Union[str, float, List]]] = []

        for chunk in self._chunk_audio_generator(audio_bytes):
            if recognizer.AcceptWaveform(chunk):
                result = json.loads(recognizer.Result())
                text = result.get("text", "").strip()
                if text:
                    words_info = self._extract_words(result)
                    results.append(
                        {"text": text, "confidence": 1.0, "words": words_info}
                    )
                    self._emit_final([text])
            else:
                partial = json.loads(recognizer.PartialResult())
                if partial.get("partial"):
                    self._emit_partial([partial["partial"]])

        # Final result
        final = json.loads(recognizer.FinalResult())
        text = final.get("text", "").strip()
        if text:
            words_info = self._extract_words(final)
            results.append({"text": text, "confidence": 1.0, "words": words_info})
            self._emit_final([text])

        return results

    @staticmethod
    def _extract_words(result: dict) -> List[Dict[str, Any]]:
        """
        Extracts word information from a Vosk result.

        Args:
            result: JSON result from Vosk

        Returns:
            List of dictionaries with word information
        """
        words = []
        if "result" in result and isinstance(result["result"], list):
            for word_data in result["result"]:
                words.append(
                    {
                        "word": word_data.get("word", ""),
                        "start_time": word_data.get("start", 0.0),
                        "end_time": word_data.get("end", 0.0),
                        "confidence": word_data.get("conf", 1.0),
                    }
                )
        return words

    def get_accumulated_text(self) -> str:
        """
        Returns all the final text accumulated during the session.

        Returns:
            Joined text of all final results
        """
        return " ".join(self._accumulated_text)

    # --- Static methods for metadata ---

    @staticmethod
    def get_supported_languages() -> List[Dict[str, str]]:
        """Returns the list of supported languages."""
        # Languages depend on the downloaded models
        return [
            {"code": "ru", "name": translate("VoiceMessages", "Русский")},
            {"code": "en-us", "name": "English (US)"},
            {"code": "de", "name": "Deutsch"},
            {"code": "fr", "name": "Français"},
            {"code": "es", "name": "Español"},
            {"code": "pt", "name": "Português"},
            {"code": "zh", "name": "中文"},
            {"code": "ja", "name": "日本語"},
            {"code": "ko", "name": "한국어"},
            {"code": "it", "name": "Italiano"},
            {"code": "nl", "name": "Nederlands"},
            {"code": "pl", "name": "Polski"},
            {"code": "uk", "name": "Українська"},
        ]

    @staticmethod
    def get_available_models(language_code: str = None) -> List[Dict[str, str]]:
        """Returns the list of available models."""
        return [{"id": "local", "name": translate("VoiceMessages", "Локальная модель Vosk")}]

    @staticmethod
    def get_config_schema() -> Dict[str, Any]:
        """Returns the JSON schema of the configuration."""
        return {
            "type": "object",
            "properties": {
                "model_path": {
                    "type": "string",
                    "description": translate("VoiceMessages", "Путь к директории с моделью Vosk"),
                },
                "sample_rate": {
                    "type": "integer",
                    "default": 16000,
                    "description": translate("VoiceMessages", "Частота дискретизации аудио (Гц)"),
                },
                "language": {
                    "type": "string",
                    "default": "ru",
                    "description": translate("VoiceMessages", "Код языка"),
                },
            },
            "required": ["model_path"],
        }

    @staticmethod
    def get_audio_format_requirements() -> Dict[str, Any]:
        """Returns the audio format requirements."""
        return {
            "description": translate("VoiceMessages", "Для streaming требуется LPCM mono 16-bit"),
            "formats": [
                {
                    "container": "raw",
                    "encoding": "pcm_s16le",
                    "sample_rate_hz": [8000, 16000, 48000],
                    "channels": 1,
                }
            ],
        }

    def cleanup(self) -> None:
        """Releases the recognizer's resources."""
        self.stop_streaming_session()

        with self._recognizer_lock:
            self._recognizer = None

        self._model = None
        logger.info("VoskStreamingRecognizer resources released")
