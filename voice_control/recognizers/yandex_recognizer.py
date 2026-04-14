"""
Модуль для распознавания речи с использованием Яндекс SpeechKit.
"""

import os
import sys
import logging
import tempfile
import subprocess
import wave
from typing import Dict, Any, List, Optional, Tuple, Union

# Импортируем библиотеку Яндекс SpeechKit
from speechkit import model_repository, configure_credentials, creds
from speechkit.stt import AudioProcessingType

from .base_yandex_recognizer import BaseYandexRecognizer

# Настройка логирования
logger = logging.getLogger(__name__)


class YandexSpeechRecognizer(BaseYandexRecognizer):
    def __init__(self, config: Dict[str, Any]):
        """
        Инициализация распознавателя речи Yandex.

        Args:
            config: Словарь с конфигурацией.
                    Обязательные ключи: 'api_key' или 'iam_token'.
                    Опциональные ключи: 'language_code' (default 'ru-RU'),
                                       'model' (default 'general'),
                                       'audio_format_hint' (default 'lpcm'),
                                       'sample_rate_hertz' (default 16000).
        """
        super().__init__(config)

        # Специфичные для SDK параметры
        self.audio_format_hint = self.config.get("audio_format_hint", "lpcm")

        # Настройка credentials для SDK speechkit
        try:
            if self.api_key:
                configure_credentials(
                    yandex_credentials=creds.YandexCredentials(api_key=self.api_key)
                )
            elif self.iam_token:
                configure_credentials(
                    yandex_credentials=creds.YandexCredentials(iam_token=self.iam_token)
                )
            # Валидация уже выполнена в базовом классе, но для SDK нужна явная настройка
        except Exception as e:
            self.logger.error(f"Ошибка конфигурации учетных данных Yandex: {e}")
            raise ConnectionError(f"Ошибка конфигурации учетных данных Yandex: {e}")

        self.recognizer_model = self._create_model()

    def _create_model(self):
        """Создание модели распознавания."""
        try:
            model_instance = model_repository.recognition_model()

            model_instance.model = self.model
            # Сопоставление языков с корректными кодами SDK
            if self.language_code in ("ru-RU", "ru"):
                model_instance.language = "ru-RU"
            elif self.language_code in ("en-US", "en"):
                model_instance.language = "en-US"
            elif self.language_code in ("tr-TR", "tr"):
                model_instance.language = "tr-TR"
            elif self.language_code in ("kk-KZ", "kk"):
                model_instance.language = "kk-KZ"
            else:
                self.logger.warning(
                    f"Неизвестный код языка '{self.language_code}', используется как есть."
                )
                model_instance.language = self.language_code

            # Явно задаём способ обработки аудио для синхронного распознавания
            try:
                model_instance.audio_processing_type = AudioProcessingType.Full
            except Exception:
                # Некоторые версии SDK могут не поддерживать явную установку
                pass
            return model_instance
        except Exception as e:
            self.logger.error(f"Ошибка при создании модели Yandex: {e}")
            raise RuntimeError(f"Ошибка при создании модели Yandex: {e}")

    def _convert_audio_if_needed(
        self, file_path: str, target_sample_rate: Optional[int] = None
    ) -> str:
        """
        Конвертирует аудиофайл в нужный формат, если необходимо.

        Args:
            file_path: Путь к аудиофайлу
            target_sample_rate: Целевая частота дискретизации. Если None, используется self.sample_rate.

        Returns:
            str: Путь к конвертированному файлу
        """
        current_target_sample_rate = (
            target_sample_rate if target_sample_rate is not None else self.sample_rate
        )
        # Проверяем, совпадает ли формат файла с требуемым
        need_conversion = True

        # Проверяем, является ли файл WAV-файлом с нужными параметрами
        if file_path.lower().endswith(".wav") and self.audio_format_hint == "lpcm":
            try:
                with wave.open(file_path, "rb") as wf:
                    channels = wf.getnchannels()
                    samplewidth = wf.getsampwidth()
                    samplerate = wf.getframerate()

                    # Проверяем, совпадают ли параметры с требуемыми
                    if (
                        channels == 1
                        and samplewidth == 2
                        and abs(samplerate - current_target_sample_rate) <= 100
                    ):
                        self.logger.info(
                            f"Файл {file_path} уже имеет подходящий формат: {samplerate} Hz, {channels} канал, {samplewidth*8} бит для целевой частоты {current_target_sample_rate} Hz"
                        )
                        # Файл уже в нужном формате, конвертация не требуется
                        need_conversion = False
                        return file_path
                    else:
                        self.logger.info(
                            f"Файл {file_path} требует конвертации: {samplerate} Hz vs {current_target_sample_rate} Hz, "
                            f"{channels} vs 1 канал, {samplewidth*8} vs 16 бит"
                        )
            except Exception as e:
                self.logger.warning(f"Ошибка при проверке WAV-файла: {e}")

        # Если конвертация всё же нужна
        if need_conversion:
            # Создаем временный файл для конвертированного аудио
            output_ext = ".wav" if self.audio_format_hint == "lpcm" else ".ogg"
            fd, output_file = tempfile.mkstemp(suffix=output_ext)
            os.close(fd)

            # Конвертируем аудио с помощью ffmpeg
            if self.audio_format_hint == "lpcm":
                # Конвертируем в WAV PCM 16-bit
                cmd = [
                    "ffmpeg",
                    "-y",
                    "-i",
                    file_path,
                    "-acodec",
                    "pcm_s16le",
                    "-ar",
                    str(current_target_sample_rate),
                    "-ac",
                    "1",
                    output_file,
                ]
            else:
                # Конвертируем в OGG Opus
                cmd = [
                    "ffmpeg",
                    "-y",
                    "-i",
                    file_path,
                    "-c:a",
                    "libopus",
                    "-ar",
                    str(current_target_sample_rate),
                    "-ac",
                    "1",
                    output_file,
                ]

            try:
                self.logger.info(
                    f"Запуск конвертации файла {file_path} в {output_file}"
                )
                subprocess.run(
                    cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
                )
                self.logger.info(
                    f"Успешная конвертация в {output_file}, размер: {os.path.getsize(output_file)} байт"
                )
                return output_file
            except subprocess.CalledProcessError as e:
                self.logger.error(
                    f"Ошибка при конвертации аудио: {e.stderr.decode('utf-8') if e.stderr else str(e)}"
                )
                return file_path

        return file_path

    def recognize_audio_data(
        self,
        audio_data: bytes,
        sample_rate: int = None,
        channels: int = 1,
        sample_width: int = 2,
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        """
        Распознавание речи напрямую из аудиоданных.
        Предполагается, что audio_data - это сырые PCM данные.

        Args:
            audio_data: Байты аудиоданных (raw PCM).
            sample_rate: Частота дискретизации.
            channels: Количество каналов.
            sample_width: Ширина сэмпла в байтах.

        Returns:
            Список словарей с результатами распознавания.
        """
        self.logger.debug(
            f"YandexSpeechRecognizer.recognize_audio_data: Получены данные типа {type(audio_data)}"
        )
        self.logger.info("Распознавание аудиоданных из памяти")

        if not audio_data:
            self.logger.error(
                "YandexSpeechRecognizer.recognize_audio_data: Пустые аудиоданные для распознавания."
            )
            raise ValueError("Пустые аудиоданные для распознавания.")

        if hasattr(audio_data, "__len__"):
            data_size = len(audio_data)
            self.logger.info(f"Размер аудиоданных: {data_size} байт")
            if data_size == 0:
                self.logger.error(
                    "YandexSpeechRecognizer.recognize_audio_data: Размер аудиоданных равен 0"
                )
                raise ValueError("Входные аудиоданные имеют нулевой размер")
        else:
            self.logger.warning(
                f"YandexSpeechRecognizer.recognize_audio_data: Неожиданный тип данных без __len__: {type(audio_data)}"
            )

        sr_effective = sample_rate if sample_rate is not None else self.sample_rate
        self.logger.info(
            f"Получены данные: {len(audio_data)} байт. Используются параметры: {sr_effective} Гц, {channels} канал(ов), {sample_width} байт/сэмпл"
        )

        temp_wav_file = None
        converted_file = None
        try:
            fd, temp_wav_file = tempfile.mkstemp(suffix=".wav")
            os.close(fd)

            with wave.open(temp_wav_file, "wb") as wav_file:
                wav_file.setnchannels(channels)
                wav_file.setsampwidth(sample_width)
                wav_file.setframerate(sr_effective)
                wav_file.writeframes(audio_data)

            self.logger.info(
                f"Создан временный WAV файл: {temp_wav_file}, размер: {os.path.getsize(temp_wav_file)} байт"
            )

            converted_file = self._convert_audio_if_needed(
                temp_wav_file, target_sample_rate=self.sample_rate
            )
            if converted_file != temp_wav_file:
                self.logger.info(
                    f"Аудио было конвертировано в: {converted_file}, размер: {os.path.getsize(converted_file)} байт"
                )
            else:
                self.logger.info(
                    f"Аудио не требовало конвертации, используется: {converted_file}"
                )

            if (
                not os.path.exists(converted_file)
                or os.path.getsize(converted_file) == 0
            ):
                self.logger.error(
                    f"Конвертированный файл не существует или пуст: {converted_file}"
                )
                raise IOError(
                    f"Конвертированный файл не существует или пуст: {converted_file}"
                )

            self.logger.info(
                f"Запуск распознавания файла: {converted_file} с моделью {self.model}, язык {self.language_code}"
            )

            raw_transcriptions: List[Any] = self.recognizer_model.transcribe_file(
                audio_path=converted_file,
            )

            self.logger.info(
                f"Распознавание успешно, получено {len(raw_transcriptions) if raw_transcriptions else 0} объектов транскрипции."
            )
            processed_results = self._process_transcriptions_base(raw_transcriptions)
            # Возвращаем список альтернатив согласно контракту BaseRecognizer
            return processed_results

        except subprocess.CalledProcessError as e:
            error_msg = f"Ошибка ffmpeg при обработке аудиоданных: {e.stderr.decode('utf-8') if e.stderr else str(e)}"
            self.logger.error(error_msg)
            # В случае ошибки возвращаем пустой список
            return []
        except Exception as e:
            error_msg = f"Ошибка при распознавании аудиоданных: {e}"
            self.logger.error(error_msg)
            # Проверяем, является ли ошибка связанной с API SpeechKit
            if "SpeechKit" in str(type(e)) or "speechkit" in str(e).lower():
                error_msg = f"Ошибка API Yandex SpeechKit: {e}"
            # В случае ошибки возвращаем пустой список
            return []
        finally:
            for f_path in [temp_wav_file, converted_file]:
                if (
                    f_path
                    and os.path.exists(f_path)
                    and (f_path == temp_wav_file or f_path != temp_wav_file)
                ):  # ensure converted_file is deleted if different
                    try:
                        os.unlink(f_path)
                    except Exception as e_del:
                        self.logger.warning(
                            f"Ошибка при удалении временного файла {f_path}: {e_del}"
                        )

    def recognize_file(
        self, file_path: str
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        """
        Распознавание речи из аудиофайла.

        Args:
            file_path: Путь к аудиофайлу

        Returns:
            Список словарей с результатами распознавания.
        """
        self.logger.info(f"Распознавание аудиофайла: {file_path}")

        if not os.path.exists(file_path):
            self.logger.error(f"Файл не найден: {file_path}")
            raise FileNotFoundError(f"Файл не найден: {file_path}")

        converted_file = None
        try:
            converted_file = self._convert_audio_if_needed(
                file_path, target_sample_rate=self.sample_rate
            )
            if converted_file != file_path:
                self.logger.info(
                    f"Аудио было конвертировано в: {converted_file}, размер: {os.path.getsize(converted_file)} байт"
                )
            else:
                self.logger.info(
                    f"Аудио не требовало конвертации, используется: {file_path}"
                )

            if (
                not os.path.exists(converted_file)
                or os.path.getsize(converted_file) == 0
            ):
                self.logger.error(
                    f"Конвертированный файл не существует или пуст: {converted_file}"
                )
                raise IOError(
                    f"Конвертированный файл не существует или пуст: {converted_file}"
                )

            self.logger.info(
                f"Запуск распознавания файла: {converted_file} с моделью {self.model}, язык {self.language_code}"
            )

            raw_transcriptions: List[Any] = self.recognizer_model.transcribe_file(
                audio_path=converted_file,
            )

            self.logger.info(
                f"Распознавание успешно, получено {len(raw_transcriptions) if raw_transcriptions else 0} объектов транскрипции."
            )
            return self._process_transcriptions_base(raw_transcriptions)

        except subprocess.CalledProcessError as e:
            self.logger.error(
                f"Ошибка ffmpeg при конвертации файла {file_path}: {e.stderr.decode('utf-8') if e.stderr else str(e)}"
            )
            raise IOError(
                f"Ошибка ffmpeg: {e.stderr.decode('utf-8') if e.stderr else str(e)}"
            )
        except Exception as e:
            self.logger.error(f"Ошибка при распознавании файла {file_path}: {e}")
            # Проверяем, является ли ошибка связанной с API SpeechKit
            if "SpeechKit" in str(type(e)) or "speechkit" in str(e).lower():
                raise ConnectionError(f"Ошибка API Yandex SpeechKit: {e}")
            raise RuntimeError(f"Общая ошибка распознавания файла {file_path}: {e}")
        finally:
            if (
                converted_file
                and converted_file != file_path
                and os.path.exists(converted_file)
            ):
                try:
                    os.unlink(converted_file)
                except Exception as e_del:
                    self.logger.warning(
                        f"Ошибка при удалении временного файла {converted_file}: {e_del}"
                    )

    def _process_transcriptions_base(
        self, raw_transcriptions: Optional[List[Any]]
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        """
        Обработка результатов распознавания от Yandex SDK v3 в формат BaseRecognizer.

        Args:
            raw_transcriptions: Результаты распознавания от API (список объектов транскрипции).

        Returns:
            Список словарей, где каждый словарь представляет один вариант распознавания.
        """
        self.logger.info(
            f"Начало обработки {len(raw_transcriptions) if raw_transcriptions else 0} транскрипций от Yandex."
        )

        if not raw_transcriptions:
            self.logger.warning("Ответ от Yandex не содержит транскрипций.")
            return []

        processed_results = []

        for response_item in raw_transcriptions:
            try:
                # Извлекаем текст с проверкой атрибутов
                raw_text = getattr(
                    response_item,
                    "text",
                    getattr(response_item, "raw_text", str(response_item)),
                )

                # Обрабатываем слова, если они есть
                words_list = []
                if hasattr(response_item, "words") and response_item.words:
                    for word_obj in response_item.words:
                        try:
                            word_text = getattr(word_obj, "text", str(word_obj))
                            start_time = getattr(word_obj, "start_time_ms", 0)
                            end_time = getattr(word_obj, "end_time_ms", 0)
                            confidence = getattr(word_obj, "confidence", 0.0)

                            words_list.append(
                                {
                                    "text": word_text,
                                    "start_time_ms": start_time,
                                    "end_time_ms": end_time,
                                    "confidence": (
                                        round(confidence, 4)
                                        if confidence is not None
                                        else 0.0
                                    ),
                                }
                            )
                        except Exception as word_error:
                            self.logger.warning(f"Ошибка обработки слова: {word_error}")
                            continue

                # Получаем уверенность
                confidence = getattr(response_item, "confidence", 0.0)

                processed_results.append(
                    {
                        "text": raw_text or "",
                        "confidence": (
                            round(confidence, 4) if confidence is not None else 0.0
                        ),
                        "words": words_list,
                    }
                )
                self.logger.debug(
                    f"Добавлена транскрипция: '{raw_text[:50] if raw_text else ''}...' с уверенностью {confidence}"
                )

            except Exception as item_error:
                self.logger.warning(
                    f"Ошибка обработки объекта транскрипции: {item_error}"
                )
                continue

        if not processed_results:
            self.logger.info(
                "После обработки не найдено валидных результатов транскрипции."
            )

        self.logger.info(
            f"Обработка транскрипций завершена, получено {len(processed_results)} результатов."
        )
        return processed_results

    @staticmethod
    def get_supported_languages() -> List[Dict[str, str]]:
        """Возвращает список поддерживаемых языков."""
        return [
            {"code": "ru-RU", "name": "Русский"},
            {"code": "en-US", "name": "Английский (США)"},
            {"code": "tr-TR", "name": "Турецкий"},
            {"code": "kk-KZ", "name": "Казахский"},
        ]

    @staticmethod
    def get_available_models(
        language_code: Optional[str] = None,
    ) -> List[Dict[str, str]]:  # language_code is optional now
        """Возвращает список доступных моделей."""
        # Yandex models are generally language-agnostic in terms of listing
        models = [
            {"id": "general", "name": "Основная модель (general)"},
            {
                "id": "deferred-general",
                "name": "Отложенная основная модель (deferred-general)",
            },
            {"id": "telephony", "name": "Модель для телефонии (telephony)"},
            {"id": "telephony-hd", "name": "Модель для телефонии HD (telephony-hd)"},
        ]
        return models

    @staticmethod
    def get_config_schema() -> Dict[str, Any]:
        """Возвращает JSON-схему для конфигурационных параметров этого распознавателя."""
        return {
            "type": "object",
            "properties": {
                "api_key": {
                    "type": "string",
                    "description": "API-ключ Яндекс SpeechKit.",
                },
                "iam_token": {
                    "type": "string",
                    "description": "IAM‑токен сервисного аккаунта.",
                },
                "folder_id": {
                    "type": "string",
                    "description": "ID каталога (для IAM токена).",
                },
                "language_code": {
                    "type": "string",
                    "description": "Код языка (например, 'ru-RU', 'en-US').",
                    "default": "ru-RU",
                    "enum": [
                        lang["code"]
                        for lang in YandexSpeechRecognizer.get_supported_languages()
                    ],
                },
                "model": {
                    "type": "string",
                    "description": "Идентификатор модели распознавания.",
                    "default": "general",
                    "enum": [
                        model["id"]
                        for model in YandexSpeechRecognizer.get_available_models()
                    ],
                },
                "sample_rate_hertz": {
                    "type": "integer",
                    "description": "Предпочтительная частота дискретизации для аудио (Гц).",
                    "default": 16000,
                    "enum": [8000, 16000, 48000],
                },
                "audio_format_hint": {
                    "type": "string",
                    "description": "Подсказка о формате аудио для конвертера (lpcm, oggopus).",
                    "default": "lpcm",
                    "enum": ["lpcm", "oggopus"],
                },
                "channels": {
                    "type": "integer",
                    "description": "Количество каналов в сырых аудиоданных (для recognize_audio_data).",
                    "default": 1,
                    "enum": [1, 2],
                },
                "sample_width_bytes": {
                    "type": "integer",
                    "description": "Ширина сэмпла в байтах в сырых аудиоданных (для recognize_audio_data).",
                    "default": 2,
                    "enum": [1, 2, 3, 4],
                },
            },
            # Требуется либо api_key, либо iam_token
            "oneOf": [{"required": ["api_key"]}, {"required": ["iam_token"]}],
        }

    @staticmethod
    def get_audio_format_requirements() -> Dict[str, Any]:
        """
        Возвращает предпочтительные требования к формату аудио для Yandex SpeechKit.
        """
        return {
            "description": "Yandex SpeechKit prefers LPCM (WAV) or OggOpus. For LPCM, common parameters are 16kHz, mono, 16-bit signed-integer little-endian.",
            "formats": [
                {
                    "container": "wav",
                    "encoding": "pcm_s16le",
                    "sample_rate_hz": [
                        8000,
                        16000,
                        48000,
                    ],  # Yandex supports multiple rates
                    "channels": 1,
                },
                {
                    "container": "ogg",
                    "encoding": "opus",
                    "sample_rate_hz": [8000, 16000, 48000],
                    "channels": 1,
                },
            ],
            "preferred_sample_rates_hz": [16000, 48000, 8000],
            "preferred_channels": [1],
        }


# Алиас для обратной совместимости
SpeechRecognizer = YandexSpeechRecognizer

# Конец файла
