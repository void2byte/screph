"""
Streaming speech recognizer based on Yandex SpeechKit (API v3, gRPC).

RecognizeStreaming implementation that sends LPCM chunks and handles partial/final results.
"""

from __future__ import annotations

import logging
import grpc
from typing import Dict, Any, List, Union, Iterable
from .base_yandex_recognizer import BaseYandexRecognizer
from .base_streaming_recognizer import BaseStreamingRecognizer
from screph_process.messages import translate

# Imports of the generated protobuf clients
try:
    from yandex.cloud.ai.stt.v3 import (
        stt_pb2 as stt_pb2,
        stt_service_pb2_grpc as stt_service_pb2_grpc,
    )
except ImportError:
    stt_pb2 = None
    stt_service_pb2_grpc = None

logger = logging.getLogger(__name__)


class YandexStreamingRecognizer(BaseYandexRecognizer, BaseStreamingRecognizer):
    TARGET_CHUNK_MS = 400  # target chunk duration for real time

    def __init__(self, config: Dict[str, Any]):
        BaseYandexRecognizer.__init__(self, config)
        BaseStreamingRecognizer.__init__(self, config)

        self.channels = 1

        if stt_pb2 is None or stt_service_pb2_grpc is None:
            raise ImportError("Yandex STT v3 modules are unavailable")
        cred = grpc.ssl_channel_credentials()
        self.channel = grpc.secure_channel("stt.api.cloud.yandex.net:443", cred)
        try:
            self.stub = stt_service_pb2_grpc.RecognizerStub(self.channel)
        except Exception:
            self.channel.close()
            raise

        # Chunk queue for the live session
        import queue

        self._chunk_queue: queue.Queue[bytes] = queue.Queue(maxsize=100)
        self._stream_stop = False
        self._stream_thread = None

    @property
    def supports_streaming(self) -> bool:
        return True

    def _build_streaming_options(self) -> stt_pb2.StreamingOptions:
        return stt_pb2.StreamingOptions(
            recognition_model=stt_pb2.RecognitionModelOptions(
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
                audio_processing_type=stt_pb2.RecognitionModelOptions.REAL_TIME,
                model=self.model,
            )
        )

    def _gen_requests(self, audio_bytes: bytes) -> Iterable[stt_pb2.StreamingRequest]:
        # The first message is the session options
        yield stt_pb2.StreamingRequest(session_options=self._build_streaming_options())

        # Use the generator from the base class
        for chunk in self._chunk_audio_generator(audio_bytes):
            yield stt_pb2.StreamingRequest(chunk=stt_pb2.AudioChunk(data=chunk))

    def _gen_requests_live(self) -> Iterable[stt_pb2.StreamingRequest]:
        # The first message is the session options
        yield stt_pb2.StreamingRequest(session_options=self._build_streaming_options())
        # Then the chunks from the queue
        while not self._stream_stop:
            try:
                chunk = self._chunk_queue.get(timeout=0.5)
                if chunk:
                    yield stt_pb2.StreamingRequest(chunk=stt_pb2.AudioChunk(data=chunk))
            except Exception:
                # timeout — keep waiting
                pass

    def _call_streaming(
        self, audio_bytes: bytes
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        # Authentication metadata: Api-Key or Bearer IAM
        headers = []
        if self.iam_token:
            headers.append(("authorization", f"Bearer {self.iam_token}"))
        elif self.api_key:
            headers.append(("authorization", f"Api-Key {self.api_key}"))
        if self.folder_id:
            headers.append(("x-folder-id", self.folder_id))
        metadata = tuple(headers) if headers else None

        if not self.stub:
            self._emit_error("Yandex Stub not initialized")
            return []

        it = self.stub.RecognizeStreaming(
            self._gen_requests(audio_bytes), metadata=metadata
        )

        results: List[
            Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]
        ] = []
        try:
            for r in it:
                event_type = r.WhichOneof("Event")
                texts: List[str] = []
                if event_type == "partial" and len(r.partial.alternatives) > 0:
                    texts = [a.text for a in r.partial.alternatives]
                    # External on_partial callbacks can be called here
                    self._emit_partial(texts)
                elif event_type == "final" and len(r.final.alternatives) > 0:
                    texts = [a.text for a in r.final.alternatives]
                    # Convert the final alternatives to the common format
                    for t in texts:
                        results.append({"text": t, "confidence": 0.0, "words": []})
                    # Call the final callbacks
                    self._emit_final(texts)
                # Ignore other event types (final_refinement etc.) for simplicity
        except grpc.RpcError as e:
            self.logger.error(
                f"Streaming error (gRPC): {e.code().name} {getattr(e, 'details', lambda: '')() if hasattr(e, 'details') else ''}"
            )
            self._emit_error(f"gRPC error: {e.code().name}")
        except Exception as e:
            self.logger.error(f"Streaming error: {e}")
            self._emit_error(str(e))
        return results

    def submit_chunk(self, chunk: bytes) -> None:
        try:
            self._chunk_queue.put_nowait(chunk)
        except Exception:
            # If the queue is full, remove the oldest one and add the new one
            try:
                _ = self._chunk_queue.get_nowait()
                self._chunk_queue.put_nowait(chunk)
            except Exception:
                pass

    def start_streaming_session(self) -> None:
        """Start of a live streaming session (uses a chunk queue)."""
        if self._stream_thread and self._stream_thread.is_alive():
            return
        self._stream_stop = False

        def _run():
            try:
                # Metadata as in _call_streaming
                headers = []
                if self.iam_token:
                    headers.append(("authorization", f"Bearer {self.iam_token}"))
                elif self.api_key:
                    headers.append(("authorization", f"Api-Key {self.api_key}"))
                if self.folder_id:
                    headers.append(("x-folder-id", self.folder_id))
                metadata = tuple(headers) if headers else None
                it = self.stub.RecognizeStreaming(
                    self._gen_requests_live(), metadata=metadata
                )
                for r in it:
                    event_type = r.WhichOneof("Event")
                    if event_type == "partial" and len(r.partial.alternatives) > 0:
                        texts = [a.text for a in r.partial.alternatives]
                        self._emit_partial(texts)
                    elif event_type == "final" and len(r.final.alternatives) > 0:
                        texts = [a.text for a in r.final.alternatives]
                        self._emit_final(texts)
            except grpc.RpcError as e:
                self.logger.error(
                    f"Streaming session error (gRPC): {e.code().name} {getattr(e, 'details', lambda: '')() if hasattr(e, 'details') else ''}"
                )
                self._emit_error(f"gRPC error: {e.code().name}")
            except Exception as e:
                self.logger.error(f"Streaming session error: {e}")
                self._emit_error(str(e))

        import threading

        self._stream_thread = threading.Thread(target=_run, daemon=True)
        self._stream_thread.start()

    def stop_streaming_session(self) -> None:
        """Stops the live streaming session and ends the stream properly."""
        self._stream_stop = True
        # Nudge the generator out of waiting
        try:
            self._chunk_queue.put_nowait(b"")
        except Exception:
            pass
        try:
            if self._stream_thread:
                self._stream_thread.join(timeout=1.0)
        except Exception:
            pass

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
            {"id": "general", "name": translate("VoiceMessages", "Основная модель (general)")},
            {"id": "general:rc", "name": translate("VoiceMessages", "Кандидат релиза (general:rc)")},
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
                "model": {"type": "string", "default": "general"},
                "sample_rate_hertz": {"type": "integer", "default": 16000},
            },
            "oneOf": [{"required": ["api_key"]}, {"required": ["iam_token"]}],
        }

    @staticmethod
    def get_audio_format_requirements() -> Dict[str, Any]:
        return {
            "description": translate(
                "VoiceMessages",
                "Для streaming требуется LPCM mono 16-bit, фиксированный sample_rate",
            ),
            "formats": [
                {
                    "container": "raw",
                    "encoding": "pcm_s16le",
                    "sample_rate_hz": [8000, 16000, 48000],
                    "channels": 1,
                }
            ],
        }
