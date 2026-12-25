from typing import Dict, Any, List, Union, Iterable
from .base_google_recognizer import BaseGoogleRecognizer
from .base_streaming_recognizer import BaseStreamingRecognizer
from voice_control.settings_access import get_voice_setting

try:
    from google.cloud import speech
except Exception:
    speech = None


class GoogleStreamingRecognizer(BaseGoogleRecognizer, BaseStreamingRecognizer):
    def __init__(self, config: Dict[str, Any]):
        # Initialize both parents.
        # BaseGoogleRecognizer initializes self.client
        BaseGoogleRecognizer.__init__(self, config)
        BaseStreamingRecognizer.__init__(self, config)

        import queue

        self._chunk_queue: "queue.Queue[bytes]" = queue.Queue(maxsize=100)
        self._stream_stop = False
        self._stream_thread = None

    @property
    def supports_streaming(self) -> bool:
        return True

    def _build_streaming_config(self) -> speech.StreamingRecognitionConfig:
        cfg_kwargs = {}
        if self.model and self.model != "default":
            cfg_kwargs["model"] = self.model
            if self.model in ("video", "phone_call"):
                cfg_kwargs["use_enhanced"] = True
        rc = speech.RecognitionConfig(
            encoding=speech.RecognitionConfig.AudioEncoding.LINEAR16,
            sample_rate_hertz=self.sample_rate,
            language_code=self.language,
            enable_word_time_offsets=True,
            **cfg_kwargs
        )
        single_utt = False
        try:
            single_utt = bool(
                get_voice_setting(
                    "voice_recognition.streaming.single_utterance",
                    False,
                    expected_type=bool,
                )
            )
        except Exception:
            pass
        interim = True
        try:
            interim = bool(
                get_voice_setting(
                    "voice_recognition.streaming.interim_results",
                    True,
                    expected_type=bool,
                )
            )
        except Exception:
            pass
        return speech.StreamingRecognitionConfig(
            config=rc,
            interim_results=interim,
            single_utterance=single_utt,
        )

    def _get_target_chunk_ms(self) -> int:
        try:
            return int(
                get_voice_setting(
                    "voice_recognition.streaming.target_chunk_ms",
                    self.TARGET_CHUNK_MS,
                    expected_type=int,
                )
            )
        except Exception:
            pass
        return self.TARGET_CHUNK_MS

    def _gen_requests(
        self, audio_bytes: bytes
    ) -> Iterable[speech.StreamingRecognizeRequest]:
        yield speech.StreamingRecognizeRequest(
            streaming_config=self._build_streaming_config()
        )

        # Use the generator from the base class, but wrap it in Google requests
        for chunk in self._chunk_audio_generator(audio_bytes):
            yield speech.StreamingRecognizeRequest(audio_content=chunk)

    def _gen_requests_live(self) -> Iterable[speech.StreamingRecognizeRequest]:
        yield speech.StreamingRecognizeRequest(
            streaming_config=self._build_streaming_config()
        )
        while not self._stream_stop:
            try:
                chunk = self._chunk_queue.get(timeout=0.5)
                if chunk:
                    yield speech.StreamingRecognizeRequest(audio_content=chunk)
            except Exception:
                pass

    # The _emit_partial and _emit_error methods are now inherited

    def _call_streaming(
        self, audio_bytes: bytes
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        results: List[
            Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]
        ] = []
        try:
            for response in self.client.streaming_recognize(
                requests=self._gen_requests(audio_bytes)
            ):
                for result in response.results:
                    texts = [alt.transcript for alt in result.alternatives]
                    if getattr(result, "is_final", False):
                        for t in texts:
                            results.append({"text": t, "confidence": 0.0, "words": []})
                        self._emit_final(texts)
                    else:
                        self._emit_partial(texts)
            return results
        except Exception as e:
            self._emit_error(str(e))
            return results

    def submit_chunk(self, chunk: bytes) -> None:
        try:
            self._chunk_queue.put_nowait(chunk)
        except Exception:
            try:
                _ = self._chunk_queue.get_nowait()
                self._chunk_queue.put_nowait(chunk)
            except Exception:
                pass

    def start_streaming_session(self) -> None:
        if self._stream_thread and self._stream_thread.is_alive():
            return
        self._stream_stop = False

        def _run():
            try:
                for response in self.client.streaming_recognize(
                    requests=self._gen_requests_live()
                ):
                    for result in response.results:
                        texts = [alt.transcript for alt in result.alternatives]
                        if getattr(result, "is_final", False):
                            self._emit_final(texts)
                        else:
                            self._emit_partial(texts)
            except Exception as e:
                self._emit_error(str(e))

        import threading

        self._stream_thread = threading.Thread(target=_run, daemon=True)
        self._stream_thread.start()

    def stop_streaming_session(self) -> None:
        self._stream_stop = True
        try:
            self._chunk_queue.put_nowait(b"")
        except Exception:
            pass
        try:
            if self._stream_thread:
                self._stream_thread.join(timeout=1.0)
        except Exception:
            pass
