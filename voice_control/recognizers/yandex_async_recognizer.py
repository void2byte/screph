"""
Asynchronous recognizer of long files based on Yandex SpeechKit (AsyncRecognizer, API v3).

RecognizeFile -> Operation, then GetRecognition -> StreamingResponse(final/partial).
"""

import logging
import grpc
import os
import time
from typing import Dict, Any, List, Union

from .base_recognizer import BaseRecognizer
from voice_control.utils.auth import build_auth_headers
from screph_process.messages import translate

logger = logging.getLogger(__name__)

from yandex.cloud.ai.stt.v3 import (
    stt_pb2 as stt_pb2,
    stt_service_pb2_grpc as stt_service_pb2_grpc,
)
from yandex.cloud.ai.stt.v3 import stt_service_pb2 as stt_service_pb2


class YandexAsyncRecognizer(BaseRecognizer):
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.config = config
        self.logger = logger
        self.api_key = self.config.get("api_key")
        self.iam_token = self.config.get("iam_token")
        self.language_code = self.config.get("language_code", "ru-RU")
        self.model = self.config.get("model", "deferred-general")
        self.sample_rate = int(self.config.get("sample_rate_hertz", 16000) or 16000)
        self.channels = 1

        cred = grpc.ssl_channel_credentials()
        self.channel = grpc.secure_channel("stt.api.cloud.yandex.net:443", cred)
        self.async_stub = stt_service_pb2_grpc.AsyncRecognizerStub(self.channel)

    def _auth_metadata(self):
        headers = build_auth_headers(
            iam_token=self.iam_token,
            api_key=self.api_key,
            folder_id=self.config.get("folder_id"),
        )
        return headers or None

    def _build_model_options(self) -> stt_pb2.RecognitionModelOptions:
        return stt_pb2.RecognitionModelOptions(
            audio_format=stt_pb2.AudioFormatOptions(
                raw_audio=stt_pb2.RawAudio(
                    audio_encoding=stt_pb2.RawAudio.LINEAR16_PCM,
                    sample_rate_hertz=self.sample_rate,
                    audio_channel_count=self.channels,
                )
            ),
            text_normalization=stt_pb2.TextNormalizationOptions(
                text_normalization=stt_pb2.TextNormalizationOptions.TEXT_NORMALIZATION_ENABLED,
                profanity_filter=True,
                literature_text=False,
            ),
            language_restriction=stt_pb2.LanguageRestrictionOptions(
                restriction_type=stt_pb2.LanguageRestrictionOptions.WHITELIST,
                language_code=[self.language_code],
            ),
            audio_processing_type=stt_pb2.RecognitionModelOptions.FULL_DATA,
            model=self.model,
        )

    def _collect_results(
        self, operation_id: str
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        """Gets asynchronous recognition results with gentle retries on NOT_FOUND."""
        results: List[
            Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]
        ] = []
        max_attempts = int(self.config.get("async_max_retries", 5))
        delay_sec = float(self.config.get("async_retry_delay_sec", 0.6))

        for attempt in range(1, max_attempts + 1):
            try:
                req = stt_service_pb2.GetRecognitionRequest(operation_id=operation_id)
                for r in self.async_stub.GetRecognition(
                    req, metadata=self._auth_metadata()
                ):
                    event = r.WhichOneof("Event")
                    if event == "final" and len(r.final.alternatives) > 0:
                        for a in r.final.alternatives:
                            results.append(
                                {
                                    "text": a.text,
                                    "confidence": getattr(a, "confidence", 0.0),
                                    "words": [],
                                }
                            )
                # The request finished without an exception: return the collected results (may be an empty list)
                return results
            except grpc.RpcError as e:
                if e.code() == grpc.StatusCode.NOT_FOUND:
                    self.logger.debug(
                        f"AsyncRecognizer: operation is not ready yet (attempt {attempt}/{max_attempts}). Retrying in {delay_sec:.1f}s"
                    )
                    time.sleep(delay_sec)
                    continue
                else:
                    self.logger.error(f"Error getting async results: {e}")
                    break
            except Exception as e:
                self.logger.error(f"Error getting async results: {e}")
                break

        return results

    def _recognize_content(
        self, content: bytes
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        try:
            req = stt_pb2.RecognizeFileRequest(
                content=content,
                recognition_model=self._build_model_options(),
            )
            op = self.async_stub.RecognizeFile(req, metadata=self._auth_metadata())
            op_id = getattr(op, "id", "")
            if not op_id:
                self.logger.error("No operation identifier received")
                return []
            return self._collect_results(op_id)
        except Exception as e:
            self.logger.error(f"Error starting async recognition: {e}")
            return []

    def recognize_file(
        self, file_path: str
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        try:
            # If the path is remote (URI), use the uri field
            if not os.path.isfile(file_path) and (
                file_path.startswith("http://")
                or file_path.startswith("https://")
                or file_path.startswith("s3://")
                or file_path.startswith("yc://")
                or file_path.startswith("gs://")
            ):
                req = stt_pb2.RecognizeFileRequest(
                    uri=file_path,
                    recognition_model=self._build_model_options(),
                )
                op = self.async_stub.RecognizeFile(req, metadata=self._auth_metadata())
                op_id = getattr(op, "id", "")
                if not op_id:
                    self.logger.error("No operation identifier received (uri)")
                    return []
                return self._collect_results(op_id)
            # Otherwise read the local file as content
            with open(file_path, "rb") as f:
                data = f.read()
            return self._recognize_content(data)
        except FileNotFoundError:
            self.logger.error(f"File not found: {file_path}")
            return []
        except Exception as e:
            self.logger.error(f"Error reading file {file_path}: {e}")
            return []

    def recognize_audio_data(
        self, audio_data: bytes, sample_rate: int, channels: int, sample_width: int
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        if sample_rate:
            self.sample_rate = sample_rate
        self.channels = channels or 1
        if not audio_data:
            self.logger.warning("Empty audio data for async")
            return []
        return self._recognize_content(audio_data)

    @staticmethod
    def get_supported_languages() -> List[Dict[str, str]]:
        return [
            {"code": "ru-RU", "name": translate("VoiceMessages", "Русский")},
            {"code": "en-US", "name": translate("VoiceMessages", "Английский (США)")},
            {"code": "tr-TR", "name": translate("VoiceMessages", "Турецкий")},
            {"code": "kk-KZ", "name": translate("VoiceMessages", "Казахский")},
        ]

    @staticmethod
    def get_available_models(language_code: str) -> List[Dict[str, str]]:
        return [
            {"id": "deferred-general", "name": translate(
                "VoiceMessages",
                "Отложенная основная (deferred-general)",
            )}
        ]

    @staticmethod
    def get_config_schema() -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "api_key": {"type": "string"},
                "iam_token": {"type": "string"},
                "folder_id": {"type": "string"},
                "language_code": {"type": "string", "default": "ru-RU"},
                "model": {"type": "string", "default": "deferred-general"},
                "sample_rate_hertz": {"type": "integer", "default": 16000},
                "async_max_retries": {"type": "integer", "default": 5},
                "async_retry_delay_sec": {"type": "number", "default": 0.6},
            },
            "required": [],
        }

    @staticmethod
    def get_audio_format_requirements() -> Dict[str, Any]:
        return {
            "description": translate(
                "VoiceMessages",
                "Для async режима рекомендуется OggOpus или WAV с размером/длиной в рамках "
                "ограничений",
            ),
            "formats": [
                {
                    "container": "wav",
                    "encoding": "pcm_s16le",
                    "sample_rate_hz": [8000, 16000, 48000],
                    "channels": 1,
                },
                {
                    "container": "ogg",
                    "encoding": "opus",
                    "sample_rate_hz": [8000, 16000, 48000],
                    "channels": 1,
                },
            ],
        }
