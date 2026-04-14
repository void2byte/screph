from typing import Dict, Any, List, Union
from .base_google_recognizer import BaseGoogleRecognizer

try:
    from google.cloud import speech
except Exception:
    speech = None


class GoogleAsyncRecognizer(BaseGoogleRecognizer):
    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.channels = int(self.config.get("channels", 1) or 1)
        self.model = self.config.get("model", "default")

    def _build_config(self) -> speech.RecognitionConfig:
        cfg_kwargs = {}
        if self.model and self.model != "default":
            cfg_kwargs["model"] = self.model
            if self.model in ("video", "phone_call"):
                cfg_kwargs["use_enhanced"] = True
        return speech.RecognitionConfig(
            encoding=speech.RecognitionConfig.AudioEncoding.LINEAR16,
            sample_rate_hertz=self.sample_rate,
            language_code=self.language,
            enable_word_time_offsets=True,
            **cfg_kwargs
        )

    def _collect_results(
        self, operation
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        results: List[
            Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]
        ] = []
        response = operation.result(timeout=300)
        for result in getattr(response, "results", []):
            if getattr(result, "alternatives", None):
                alt = result.alternatives[0]
                words = []
                if hasattr(alt, "words"):
                    for w in getattr(alt, "words"):
                        words.append(
                            {
                                "word": getattr(w, "word", ""),
                                "start_time": getattr(
                                    getattr(w, "start_time", None), "seconds", 0
                                ),
                                "end_time": getattr(
                                    getattr(w, "end_time", None), "seconds", 0
                                ),
                                "confidence": getattr(w, "confidence", 1.0),
                            }
                        )
                results.append(
                    {
                        "text": alt.transcript.strip(),
                        "confidence": getattr(alt, "confidence", 1.0),
                        "words": words,
                    }
                )
        return results

    def recognize_file(
        self, file_path: str
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        try:
            if file_path.startswith("gs://"):
                audio = speech.RecognitionAudio(uri=file_path)
            else:
                with open(file_path, "rb") as f:
                    content = f.read()
                audio = speech.RecognitionAudio(content=content)
            operation = self.client.long_running_recognize(
                config=self._build_config(), audio=audio
            )
            return self._collect_results(operation)
        except FileNotFoundError:
            return []
        except Exception:
            return []

    def recognize_audio_data(
        self, audio_data: bytes, sample_rate: int, channels: int, sample_width: int
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        if sample_rate:
            self.sample_rate = sample_rate
        self.channels = channels or 1
        if not audio_data:
            return []
        try:
            audio = speech.RecognitionAudio(content=audio_data)
            operation = self.client.long_running_recognize(
                config=self._build_config(), audio=audio
            )
            return self._collect_results(operation)
        except Exception:
            return []
