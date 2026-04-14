"""
Потоковый распознаватель речи на базе Vosk.

Реализация локального стриминга с отправкой LPCM чанков и обработкой partial/final.

Ключевые отличия от Yandex:
- Yandex: события partial/final приходят асинхронно от сервера через gRPC
- Vosk: результаты получаем синхронно через AcceptWaveform/Result/PartialResult

Механизм финализации:
- AcceptWaveform(chunk) возвращает True при обнаружении паузы (EOU)
- При True → вызываем Result() для получения финального результата сегмента
- При False → вызываем PartialResult() для промежуточного результата
- FinalResult() — принудительное завершение всего потока (при остановке сессии)
"""

import logging
import json
import os
import queue
import threading
from typing import Dict, Any, List, Union, Optional

from .base_streaming_recognizer import BaseStreamingRecognizer
from voice_control.utils.vosk_model_loader import VoskModelManager
from voice_control.utils.vosk_paths import get_vosk_models_dir, resolve_vosk_model_path

# Попытка импортировать PunctuationRestorer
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
    Потоковый распознаватель Vosk для real-time распознавания.

    Реализует интерфейс BaseStreamingRecognizer для совместимости
    с VoiceStreamingController и другими компонентами системы.

    Особенности:
    - Локальное распознавание (без сети)
    - Автоматическое определение конца фразы (EOU) через анализ пауз
    - Поддержка информации о словах с временными метками
    """

    TARGET_CHUNK_MS = 400  # Целевая длительность чанка для real-time

    def __init__(self, config: Dict[str, Any]):
        """
        Инициализирует VoskStreamingRecognizer.

        Args:
            config: Словарь конфигурации
                - model_path (str): Путь к директории с моделью Vosk (обязательно)
                - sample_rate (int): Частота дискретизации, по умолчанию 16000
                - language (str): Код языка для информации

        Raises:
            RuntimeError: Если библиотека Vosk не установлена
            ValueError: Если model_path не указан
            FileNotFoundError: Если директория модели не существует
        """
        if not VOSK_AVAILABLE:
            raise RuntimeError(
                "Библиотека Vosk не установлена. "
                "Установите её командой: pip install vosk"
            )

        # Важно: сохраняем config ДО вызова super().__init__(),
        # т.к. BaseStreamingRecognizer использует self.config в своём __init__
        self.config = config
        super().__init__(config)

        language_code = str(config.get("language", "ru") or "ru").split("-")[0].lower()
        raw_model_path = config.get("model_path")
        if raw_model_path:
            self.model_path = resolve_vosk_model_path(raw_model_path)
        else:
            self.model_path = os.fspath(
                get_vosk_models_dir() / f"vosk-model-small-{language_code}"
            )
        if not self.model_path:
            raise ValueError(
                "model_path обязателен для VoskStreamingRecognizer. "
                "Укажите путь к директории с моделью Vosk."
            )

        import os

        if not os.path.exists(self.model_path):
            raise FileNotFoundError(
                f"Директория с моделью Vosk не найдена: {self.model_path}"
            )

        self.sample_rate = int(config.get("sample_rate", 16000))
        self.language = language_code
        self.channels = 1  # Vosk требует mono

        # Параметры пунктуации
        self.punctuation_enabled = config.get("punctuation_enabled", False)
        raw_punctuation_path = config.get("punctuation_model_path", "")
        if raw_punctuation_path:
            self.punctuation_model_path = resolve_vosk_model_path(raw_punctuation_path)
        else:
            self.punctuation_model_path = os.fspath(
                get_vosk_models_dir() / f"vosk-recasepunc-{self.language}-0.22"
            )
        self._punctuation_restorer: Optional["PunctuationRestorer"] = None

        SetLogLevel(-1)

        manager = VoskModelManager()
        if not manager.load_model(
            self.model_path, parent_widget=None, show_dialog=True
        ):
            raise RuntimeError(f"Не удалось загрузить модель Vosk: {self.model_path}")
        self._model: Optional[Model] = manager.current_model

        # Recognizer создаётся при старте сессии
        self._recognizer: Optional[KaldiRecognizer] = None

        # Очередь чанков для живой сессии
        self._chunk_queue: queue.Queue[bytes] = queue.Queue(maxsize=100)
        self._stream_stop = False
        self._stream_thread: Optional[threading.Thread] = None

        # Накопленный финальный текст за сессию
        self._accumulated_text: List[str] = []

        # Лок для thread-safe доступа к recognizer
        self._recognizer_lock = threading.Lock()

        # Инициализируем PunctuationRestorer
        self._init_punctuation_restorer()

    def _init_punctuation_restorer(self) -> None:
        """Инициализирует PunctuationRestorer, если включена пунктуация."""
        logger.info(
            f"[Пунктуация/Streaming] Проверка: enabled={self.punctuation_enabled}, model_path='{self.punctuation_model_path}'"
        )

        if not self.punctuation_enabled:
            logger.info("[Пунктуация/Streaming] Отключена в настройках")
            return

        if not PUNCTUATION_AVAILABLE:
            logger.error("[Пунктуация/Streaming] Модуль PunctuationRestorer недоступен")
            return

        try:
            if self.punctuation_model_path and os.path.exists(
                self.punctuation_model_path
            ):
                logger.info(
                    f"[Пунктуация/Streaming] Создание с локальной моделью: {self.punctuation_model_path}"
                )
                self._punctuation_restorer = PunctuationRestorer(
                    model_path=self.punctuation_model_path
                )
            else:
                logger.info(
                    f"[Пунктуация/Streaming] Создание с HuggingFace моделью для языка: {self.language}"
                )
                self._punctuation_restorer = PunctuationRestorer(language=self.language)
            logger.info("[Пунктуация/Streaming] PunctuationRestorer создан успешно")
        except Exception as e:
            logger.error(
                f"[Пунктуация/Streaming] Ошибка инициализации: {e}", exc_info=True
            )

    def _apply_punctuation(self, text: str) -> str:
        """Применяет восстановление пунктуации к тексту."""
        if not self._punctuation_restorer:
            return text
        try:
            result = self._punctuation_restorer.restore(text)
            if result != text:
                logger.debug(
                    f"[Пунктуация/Streaming] '{text[:30]}...' -> '{result[:30]}...'"
                )
            return result
        except Exception as e:
            logger.error(f"[Пунктуация/Streaming] Ошибка: {e}")
            return text

    @property
    def supports_streaming(self) -> bool:
        """Vosk поддерживает потоковое распознавание."""
        return True

    def start_streaming_session(self) -> None:
        """
        Запуск живой стриминговой сессии.

        Создаёт новый KaldiRecognizer и запускает фоновый поток
        для обработки аудио-чанков из очереди.
        """
        if self._stream_thread and self._stream_thread.is_alive():
            logger.warning("Стриминговая сессия уже активна")
            return

        # Создаём новый recognizer для сессии
        # (важно: не переиспользуем старый, т.к. он накапливает состояние)
        with self._recognizer_lock:
            self._recognizer = KaldiRecognizer(self._model, self.sample_rate)
            self._recognizer.SetWords(True)  # Включаем временные метки слов

        self._stream_stop = False
        self._accumulated_text = []

        # Очищаем очередь от старых чанков
        while not self._chunk_queue.empty():
            try:
                self._chunk_queue.get_nowait()
            except queue.Empty:
                break

        # Запускаем фоновый поток обработки
        self._stream_thread = threading.Thread(
            target=self._process_stream_loop, daemon=True, name="VoskStreamingThread"
        )
        self._stream_thread.start()
        logger.info("Vosk стриминговая сессия запущена")

    def stop_streaming_session(self) -> None:
        """
        Останавливает живую стриминговую сессию.

        Сигнализирует потоку остановиться, получает финальный результат
        и очищает ресурсы.
        """
        self._stream_stop = True

        # Подталкиваем поток выйти из ожидания очереди
        try:
            self._chunk_queue.put_nowait(b"")
        except queue.Full:
            pass

        # Ждём завершения потока
        if self._stream_thread:
            self._stream_thread.join(timeout=2.0)
            if self._stream_thread.is_alive():
                logger.warning("Поток Vosk не завершился в течение таймаута")

        # Получаем финальный результат (принудительная финализация)
        with self._recognizer_lock:
            if self._recognizer:
                try:
                    final_json = self._recognizer.FinalResult()
                    final = json.loads(final_json)
                    text = final.get("text", "").strip()
                    if text:
                        self._accumulated_text.append(text)
                        self._emit_final([text])
                        logger.debug(f"Финальный результат при остановке: {text}")
                except Exception as e:
                    logger.error(f"Ошибка получения финального результата: {e}")

        logger.info("Vosk стриминговая сессия остановлена")

    def submit_chunk(self, chunk: bytes) -> None:
        """
        Отправляет чанк аудио в очередь обработки.

        При переполнении очереди удаляет самый старый чанк.

        Args:
            chunk: Байты аудио (LPCM 16-bit mono)
        """
        if not chunk:
            return

        try:
            self._chunk_queue.put_nowait(chunk)
        except queue.Full:
            # Если очередь полна, удаляем старый и добавляем новый
            try:
                self._chunk_queue.get_nowait()
                self._chunk_queue.put_nowait(chunk)
            except queue.Empty:
                pass

    def _process_stream_loop(self) -> None:
        """
        Основной цикл обработки потока аудио.

        Читает чанки из очереди и обрабатывает их через Vosk.
        Эмитит partial/final события через колбеки.
        """
        logger.debug("Запущен цикл обработки Vosk стрима")

        try:
            while not self._stream_stop:
                try:
                    # Ждём чанк с таймаутом
                    chunk = self._chunk_queue.get(timeout=0.5)

                    if not chunk:
                        # Пустой чанк - сигнал остановки
                        continue

                    with self._recognizer_lock:
                        if not self._recognizer:
                            continue

                        # Обрабатываем чанк
                        # AcceptWaveform возвращает True при обнаружении паузы (EOU)
                        is_final = self._recognizer.AcceptWaveform(chunk)

                        if is_final:
                            # Обнаружена пауза → финальный результат сегмента
                            result_json = self._recognizer.Result()
                            result = json.loads(result_json)
                            text = result.get("text", "").strip()

                            if text:
                                # Применяем пунктуацию к финальному тексту
                                punctuated_text = self._apply_punctuation(text)
                                self._accumulated_text.append(punctuated_text)
                                self._emit_final([punctuated_text])
                                logger.debug(f"Final (EOU): {punctuated_text}")
                        else:
                            # Промежуточный результат
                            partial_json = self._recognizer.PartialResult()
                            partial = json.loads(partial_json)
                            partial_text = partial.get("partial", "").strip()

                            if partial_text:
                                self._emit_partial([partial_text])
                                # Не логируем каждый partial - слишком много вывода

                except queue.Empty:
                    # Таймаут - продолжаем ожидание
                    continue
                except json.JSONDecodeError as e:
                    logger.error(f"Ошибка парсинга JSON от Vosk: {e}")
                except Exception as e:
                    logger.error(f"Ошибка обработки чанка Vosk: {e}")
                    self._emit_error(str(e))

        except Exception as e:
            logger.error(f"Критическая ошибка в потоке Vosk: {e}", exc_info=True)
            self._emit_error(f"Критическая ошибка: {e}")

        logger.debug("Цикл обработки Vosk стрима завершён")

    def _call_streaming(
        self, audio_bytes: bytes
    ) -> List[Dict[str, Union[str, float, List]]]:
        """
        Обработка полного аудио через streaming API (для batch-режима).

        Разбивает аудио на чанки и обрабатывает их последовательно.

        Args:
            audio_bytes: Полные аудиоданные

        Returns:
            Список результатов распознавания
        """
        # Создаём отдельный recognizer для batch-обработки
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

        # Финальный результат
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
        Извлекает информацию о словах из результата Vosk.

        Args:
            result: JSON-результат от Vosk

        Returns:
            Список словарей с информацией о словах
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
        Возвращает весь накопленный финальный текст за сессию.

        Returns:
            Объединённый текст всех финальных результатов
        """
        return " ".join(self._accumulated_text)

    # --- Статические методы для метаданных ---

    @staticmethod
    def get_supported_languages() -> List[Dict[str, str]]:
        """Возвращает список поддерживаемых языков."""
        # Языки зависят от скачанных моделей
        return [
            {"code": "ru", "name": "Русский"},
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
        """Возвращает список доступных моделей."""
        return [{"id": "local", "name": "Локальная модель Vosk"}]

    @staticmethod
    def get_config_schema() -> Dict[str, Any]:
        """Возвращает JSON-схему конфигурации."""
        return {
            "type": "object",
            "properties": {
                "model_path": {
                    "type": "string",
                    "description": "Путь к директории с моделью Vosk",
                },
                "sample_rate": {
                    "type": "integer",
                    "default": 16000,
                    "description": "Частота дискретизации аудио (Гц)",
                },
                "language": {
                    "type": "string",
                    "default": "ru",
                    "description": "Код языка",
                },
            },
            "required": ["model_path"],
        }

    @staticmethod
    def get_audio_format_requirements() -> Dict[str, Any]:
        """Возвращает требования к формату аудио."""
        return {
            "description": "Для streaming требуется LPCM mono 16-bit",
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
        """Освобождает ресурсы распознавателя."""
        self.stop_streaming_session()

        with self._recognizer_lock:
            self._recognizer = None

        self._model = None
        logger.info("Ресурсы VoskStreamingRecognizer освобождены")
