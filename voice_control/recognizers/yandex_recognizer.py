"""
Module for speech recognition using Yandex SpeechKit.
"""

import os
import sys
import logging
import tempfile
import subprocess
import wave
from typing import Dict, Any, List, Optional, Tuple, Union

from voice_control.utils.ffmpeg import get_ffmpeg_executable

# Import the Yandex SpeechKit library
from speechkit import model_repository, configure_credentials, creds
from speechkit.stt import AudioProcessingType

from .base_yandex_recognizer import BaseYandexRecognizer
from screph_process.messages import translate

# Logging setup
logger = logging.getLogger(__name__)


class YandexSpeechRecognizer(BaseYandexRecognizer):
    def __init__(self, config: Dict[str, Any]):
        """
        Initialization of the Yandex speech recognizer.

        Args:
            config: Configuration dictionary.
                    Required keys: 'api_key' or 'iam_token'.
                    Optional keys: 'language_code' (default 'ru-RU'),
                                       'model' (default 'general'),
                                       'audio_format_hint' (default 'lpcm'),
                                       'sample_rate_hertz' (default 16000).
        """
        super().__init__(config)

        # SDK-specific parameters
        self.audio_format_hint = self.config.get("audio_format_hint", "lpcm")

        # Credentials setup for the speechkit SDK
        try:
            if self.api_key:
                configure_credentials(
                    yandex_credentials=creds.YandexCredentials(api_key=self.api_key)
                )
            elif self.iam_token:
                configure_credentials(
                    yandex_credentials=creds.YandexCredentials(iam_token=self.iam_token)
                )
            # Validation is already done in the base class, but the SDK needs explicit setup
        except Exception as e:
            self.logger.error(f"Yandex credentials configuration error: {e}")
            raise ConnectionError(translate(
                "VoiceMessages",
                "Ошибка конфигурации учетных данных Yandex: {e}",
            ).format(e=e))

        self.recognizer_model = self._create_model()

    def _create_model(self):
        """Creation of the recognition model."""
        try:
            model_instance = model_repository.recognition_model()

            model_instance.model = self.model
            # Mapping of languages to the correct SDK codes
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
                    f"Unknown language code '{self.language_code}', used as is."
                )
                model_instance.language = self.language_code

            # Explicitly set the audio processing type for synchronous recognition
            try:
                model_instance.audio_processing_type = AudioProcessingType.Full
            except Exception:
                # Some SDK versions may not support explicit setting
                pass
            return model_instance
        except Exception as e:
            self.logger.error(f"Error while creating the Yandex model: {e}")
            raise RuntimeError(translate(
                "VoiceMessages",
                "Ошибка при создании модели Yandex: {e}",
            ).format(e=e))

    def _convert_audio_if_needed(
        self, file_path: str, target_sample_rate: Optional[int] = None
    ) -> str:
        """
        Converts an audio file to the required format if necessary.

        Args:
            file_path: Path to the audio file
            target_sample_rate: Target sample rate. If None, self.sample_rate is used.

        Returns:
            str: Path to the converted file
        """
        current_target_sample_rate = (
            target_sample_rate if target_sample_rate is not None else self.sample_rate
        )
        # Check whether the file format matches the required one
        need_conversion = True

        # Check whether the file is a WAV file with the required parameters
        if file_path.lower().endswith(".wav") and self.audio_format_hint == "lpcm":
            try:
                with wave.open(file_path, "rb") as wf:
                    channels = wf.getnchannels()
                    samplewidth = wf.getsampwidth()
                    samplerate = wf.getframerate()

                    # Check whether the parameters match the required ones
                    if (
                        channels == 1
                        and samplewidth == 2
                        and abs(samplerate - current_target_sample_rate) <= 100
                    ):
                        self.logger.info(
                            f"File {file_path} already has a suitable format: {samplerate} Hz, {channels} channel, {samplewidth*8} bit for the target rate {current_target_sample_rate} Hz"
                        )
                        # The file is already in the required format, no conversion needed
                        need_conversion = False
                        return file_path
                    else:
                        self.logger.info(
                            f"File {file_path} requires conversion: {samplerate} Hz vs {current_target_sample_rate} Hz, "
                            f"{channels} vs 1 channel, {samplewidth*8} vs 16 bit"
                        )
            except Exception as e:
                self.logger.warning(f"Error while checking the WAV file: {e}")

        # If conversion is still needed
        if need_conversion:
            # Create a temporary file for the converted audio
            output_ext = ".wav" if self.audio_format_hint == "lpcm" else ".ogg"
            fd, output_file = tempfile.mkstemp(suffix=output_ext)
            os.close(fd)

            # Convert the audio with ffmpeg
            if self.audio_format_hint == "lpcm":
                # Convert to WAV PCM 16-bit
                cmd = [
                    get_ffmpeg_executable(),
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
                # Convert to OGG Opus
                cmd = [
                    get_ffmpeg_executable(),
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
                    f"Starting conversion of file {file_path} to {output_file}"
                )
                subprocess.run(
                    cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
                )
                self.logger.info(f"Successfully converted to {output_file}")
                return output_file
            except subprocess.CalledProcessError as e:
                self.logger.error(
                    f"Error while converting audio: {e.stderr.decode('utf-8') if e.stderr else str(e)}"
                )
                raise RuntimeError(
                    translate(
                        "VoiceMessages",
                        "Ошибка ffmpeg при конвертации аудио: {value}",
                    ).format(value=e.stderr.decode('utf-8') if e.stderr else str(e))
                ) from e

        return file_path

    def recognize_audio_data(
        self,
        audio_data: bytes,
        sample_rate: int = None,
        channels: int = 1,
        sample_width: int = 2,
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        """
        Speech recognition directly from audio data.
        audio_data is assumed to be raw PCM data.

        Args:
            audio_data: Audio data bytes (raw PCM).
            sample_rate: Sample rate.
            channels: Number of channels.
            sample_width: Sample width in bytes.

        Returns:
            List of dictionaries with recognition results.
        """
        self.logger.debug(
            f"YandexSpeechRecognizer.recognize_audio_data: Received data of type {type(audio_data)}"
        )
        self.logger.info("Recognizing audio data from memory")

        if not audio_data:
            self.logger.error(
                "YandexSpeechRecognizer.recognize_audio_data: Empty audio data for recognition."
            )
            raise ValueError(translate("VoiceMessages", "Пустые аудиоданные для распознавания."))

        if hasattr(audio_data, "__len__"):
            data_size = len(audio_data)
            if data_size == 0:
                self.logger.error(
                    "YandexSpeechRecognizer.recognize_audio_data: Audio data size is 0"
                )
                raise ValueError(translate(
                    "VoiceMessages",
                    "Входные аудиоданные имеют нулевой размер",
                ))
        else:
            self.logger.warning(
                f"YandexSpeechRecognizer.recognize_audio_data: Unexpected data type without __len__: {type(audio_data)}"
            )

        sr_effective = sample_rate if sample_rate is not None else self.sample_rate
        self.logger.info(
            f"Audio data received. Parameters used: {sr_effective} Hz, {channels} channel(s)"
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

            self.logger.info(f"Temporary WAV file created: {temp_wav_file}")

            converted_file = self._convert_audio_if_needed(
                temp_wav_file, target_sample_rate=self.sample_rate
            )
            if converted_file != temp_wav_file:
                self.logger.info(f"Audio was converted to: {converted_file}")
            else:
                self.logger.info(
                    f"Audio did not require conversion, using: {converted_file}"
                )

            if (
                not os.path.exists(converted_file)
                or os.path.getsize(converted_file) == 0
            ):
                self.logger.error(
                    f"The converted file does not exist or is empty: {converted_file}"
                )
                raise IOError(
                    translate(
                        "VoiceMessages",
                        "Конвертированный файл не существует или пуст: {converted_file}",
                    ).format(converted_file=converted_file)
                )

            self.logger.info(
                f"Starting recognition of file: {converted_file} with model {self.model}, language {self.language_code}"
            )

            raw_transcriptions: List[Any] = self.recognizer_model.transcribe_file(
                audio_path=converted_file,
            )

            self.logger.info(
                f"Recognition succeeded, {len(raw_transcriptions) if raw_transcriptions else 0} transcription objects received."
            )
            processed_results = self._process_transcriptions_base(raw_transcriptions)
            # Return the list of alternatives according to the BaseRecognizer contract
            return processed_results

        except subprocess.CalledProcessError as e:
            details = e.stderr.decode("utf-8") if e.stderr else str(e)
            self.logger.error("ffmpeg failed to process audio: %s", details)
            error_msg = translate(
                "VoiceMessages",
                "Ошибка ffmpeg при обработке аудиоданных: {value}",
            ).format(value=details)
            raise RuntimeError(error_msg) from e
        except Exception as e:
            error_msg = translate(
                "VoiceMessages",
                "Ошибка при распознавании аудиоданных: {e}",
            ).format(e=e)
            self.logger.error("Audio recognition failed: %s", e)
            # Check whether the error is related to the SpeechKit API
            if "SpeechKit" in str(type(e)) or "speechkit" in str(e).lower():
                error_msg = translate(
                    "VoiceMessages",
                    "Ошибка API Yandex SpeechKit: {e}",
                ).format(e=e)
            raise RuntimeError(error_msg) from e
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
                            f"Error while deleting temporary file {f_path}: {e_del}"
                        )

    def recognize_file(
        self, file_path: str
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        """
        Speech recognition from an audio file.

        Args:
            file_path: Path to the audio file

        Returns:
            List of dictionaries with recognition results.
        """
        self.logger.info(f"Recognizing audio file: {file_path}")

        if not os.path.exists(file_path):
            self.logger.error(f"File not found: {file_path}")
            raise FileNotFoundError(translate(
                "VoiceMessages",
                "Файл не найден: {file_path}",
            ).format(file_path=file_path))

        converted_file = None
        try:
            converted_file = self._convert_audio_if_needed(
                file_path, target_sample_rate=self.sample_rate
            )
            if converted_file != file_path:
                self.logger.info(f"Audio was converted to: {converted_file}")
            else:
                self.logger.info(
                    f"Audio did not require conversion, using: {file_path}"
                )

            if (
                not os.path.exists(converted_file)
                or os.path.getsize(converted_file) == 0
            ):
                self.logger.error(
                    f"The converted file does not exist or is empty: {converted_file}"
                )
                raise IOError(
                    translate(
                        "VoiceMessages",
                        "Конвертированный файл не существует или пуст: {converted_file}",
                    ).format(converted_file=converted_file)
                )

            self.logger.info(
                f"Starting recognition of file: {converted_file} with model {self.model}, language {self.language_code}"
            )

            raw_transcriptions: List[Any] = self.recognizer_model.transcribe_file(
                audio_path=converted_file,
            )

            self.logger.info(
                f"Recognition succeeded, {len(raw_transcriptions) if raw_transcriptions else 0} transcription objects received."
            )
            return self._process_transcriptions_base(raw_transcriptions)

        except subprocess.CalledProcessError as e:
            self.logger.error(
                f"ffmpeg error while converting file {file_path}: {e.stderr.decode('utf-8') if e.stderr else str(e)}"
            )
            raise IOError(
                translate(
                    "VoiceMessages",
                    "Ошибка ffmpeg: {value}",
                ).format(value=e.stderr.decode('utf-8') if e.stderr else str(e))
            )
        except Exception as e:
            self.logger.error(f"Error while recognizing file {file_path}: {e}")
            # Check whether the error is related to the SpeechKit API
            if "SpeechKit" in str(type(e)) or "speechkit" in str(e).lower():
                raise ConnectionError(translate(
                    "VoiceMessages",
                    "Ошибка API Yandex SpeechKit: {e}",
                ).format(e=e))
            raise RuntimeError(translate(
                "VoiceMessages",
                "Общая ошибка распознавания файла {file_path}: {e}",
            ).format(file_path=file_path, e=e))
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
                        f"Error while deleting temporary file {converted_file}: {e_del}"
                    )

    def _process_transcriptions_base(
        self, raw_transcriptions: Optional[List[Any]]
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        """
        Processing of recognition results from the Yandex SDK v3 into the BaseRecognizer format.

        Args:
            raw_transcriptions: Recognition results from the API (list of transcription objects).

        Returns:
            List of dictionaries, each representing one recognition variant.
        """
        self.logger.info(
            f"Starting to process {len(raw_transcriptions) if raw_transcriptions else 0} transcriptions from Yandex."
        )

        if not raw_transcriptions:
            self.logger.warning("The Yandex response contains no transcriptions.")
            return []

        processed_results = []

        for response_item in raw_transcriptions:
            try:
                # Extract the text, checking the attributes
                raw_text = getattr(
                    response_item,
                    "text",
                    getattr(response_item, "raw_text", str(response_item)),
                )

                # Process the words if there are any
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
                            self.logger.warning(f"Error processing a word: {word_error}")
                            continue

                # Get the confidence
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
                    "Transcription added: chars=%d, confidence=%s",
                    len(raw_text or ""),
                    confidence,
                )

            except Exception as item_error:
                self.logger.warning(
                    f"Error processing a transcription object: {item_error}"
                )
                continue

        if not processed_results:
            self.logger.info(
                "No valid transcription results found after processing."
            )

        self.logger.info(
            f"Transcription processing finished, {len(processed_results)} results received."
        )
        return processed_results

    @staticmethod
    def get_supported_languages() -> List[Dict[str, str]]:
        """Returns the list of supported languages."""
        return [
            {"code": "ru-RU", "name": translate("VoiceMessages", "Русский")},
            {"code": "en-US", "name": translate("VoiceMessages", "Английский (США)")},
            {"code": "tr-TR", "name": translate("VoiceMessages", "Турецкий")},
            {"code": "kk-KZ", "name": translate("VoiceMessages", "Казахский")},
        ]

    @staticmethod
    def get_available_models(
        language_code: Optional[str] = None,
    ) -> List[Dict[str, str]]:  # language_code is optional now
        """Returns the list of available models."""
        # Yandex models are generally language-agnostic in terms of listing
        models = [
            {"id": "general", "name": translate("VoiceMessages", "Основная модель (general)")},
            {
                "id": "deferred-general",
                "name": translate("VoiceMessages", "Отложенная основная модель (deferred-general)"),
            },
            {"id": "telephony", "name": translate(
                "VoiceMessages",
                "Модель для телефонии (telephony)",
            )},
            {"id": "telephony-hd", "name": translate(
                "VoiceMessages",
                "Модель для телефонии HD (telephony-hd)",
            )},
        ]
        return models

    @staticmethod
    def get_config_schema() -> Dict[str, Any]:
        """Returns the JSON schema for the configuration parameters of this recognizer."""
        return {
            "type": "object",
            "properties": {
                "api_key": {
                    "type": "string",
                    "description": translate("VoiceMessages", "API-ключ Яндекс SpeechKit."),
                },
                "iam_token": {
                    "type": "string",
                    "description": translate("VoiceMessages", "IAM‑токен сервисного аккаунта."),
                },
                "folder_id": {
                    "type": "string",
                    "description": translate("VoiceMessages", "ID каталога (для IAM токена)."),
                },
                "language_code": {
                    "type": "string",
                    "description": translate(
                        "VoiceMessages",
                        "Код языка (например, 'ru-RU', 'en-US').",
                    ),
                    "default": "ru-RU",
                    "enum": [
                        lang["code"]
                        for lang in YandexSpeechRecognizer.get_supported_languages()
                    ],
                },
                "model": {
                    "type": "string",
                    "description": translate("VoiceMessages", "Идентификатор модели распознавания."),
                    "default": "general",
                    "enum": [
                        model["id"]
                        for model in YandexSpeechRecognizer.get_available_models()
                    ],
                },
                "sample_rate_hertz": {
                    "type": "integer",
                    "description": translate(
                        "VoiceMessages",
                        "Предпочтительная частота дискретизации для аудио (Гц).",
                    ),
                    "default": 16000,
                    "enum": [8000, 16000, 48000],
                },
                "audio_format_hint": {
                    "type": "string",
                    "description": translate(
                        "VoiceMessages",
                        "Подсказка о формате аудио для конвертера (lpcm, oggopus).",
                    ),
                    "default": "lpcm",
                    "enum": ["lpcm", "oggopus"],
                },
                "channels": {
                    "type": "integer",
                    "description": translate(
                        "VoiceMessages",
                        "Количество каналов в сырых аудиоданных (для recognize_audio_data).",
                    ),
                    "default": 1,
                    "enum": [1, 2],
                },
                "sample_width_bytes": {
                    "type": "integer",
                    "description": translate(
                        "VoiceMessages",
                        "Ширина сэмпла в байтах в сырых аудиоданных (для "
                        "recognize_audio_data).",
                    ),
                    "default": 2,
                    "enum": [1, 2, 3, 4],
                },
            },
            # Either api_key or iam_token is required
            "oneOf": [{"required": ["api_key"]}, {"required": ["iam_token"]}],
        }

    @staticmethod
    def get_audio_format_requirements() -> Dict[str, Any]:
        """
        Returns the preferred audio format requirements for Yandex SpeechKit.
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


# Alias for backward compatibility
SpeechRecognizer = YandexSpeechRecognizer

# End of file
