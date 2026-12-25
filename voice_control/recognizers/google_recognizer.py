from voice_control.recognizers.base_recognizer import BaseRecognizer
from typing import List, Dict, Union
import os
import tempfile
import subprocess
import wave

from utils.ffmpeg_runtime import resolve_ffmpeg_executable

try:
    from google.cloud import speech
except Exception:
    speech = None


class GoogleSpeechRecognizer(BaseRecognizer):
    """Google Cloud Speech-to-Text Recognizer."""

    def __init__(self, config: dict):
        super().__init__(config)
        self.client = None
        self.language = self.config.get("language", "ru-RU")
        self.model = self.config.get("model", "default")
        self.sample_rate = int(self.config.get("sample_rate", 16000))
        credentials_path = self.config.get("google_credentials_path")
        if speech is None:
            raise RuntimeError("Google Cloud Speech library not installed")
        if credentials_path:
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = credentials_path
            self.client = speech.SpeechClient()
        else:
            raise RuntimeError("Google credentials path not provided")

    def recognize_audio_data(
        self,
        audio_data: bytes,
        sample_rate: int,
        channels: int,
        sample_width: int,
        language: str = None,
        **kwargs
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        if not self.client or speech is None:
            return []
        lang = language or self.language
        temp_wav_file = None
        converted_file = None
        try:
            fd, temp_wav_file = tempfile.mkstemp(suffix=".wav")
            os.close(fd)
            with wave.open(temp_wav_file, "wb") as wf:
                wf.setnchannels(channels)
                wf.setsampwidth(sample_width)
                wf.setframerate(sample_rate)
                wf.writeframes(audio_data)
            converted_file = self._convert_audio_if_needed(
                temp_wav_file, self.sample_rate
            )
            with open(converted_file, "rb") as f:
                content = f.read()
            config_kwargs = {}
            if self.model and self.model != "default":
                config_kwargs["model"] = self.model
                if self.model in ("video", "phone_call"):
                    config_kwargs["use_enhanced"] = True
            recognition_config = speech.RecognitionConfig(
                encoding=speech.RecognitionConfig.AudioEncoding.LINEAR16,
                sample_rate_hertz=self.sample_rate,
                language_code=lang,
                enable_word_time_offsets=True,
                **config_kwargs
            )
            audio = speech.RecognitionAudio(content=content)
            response = self.client.recognize(config=recognition_config, audio=audio)
            if response.results:
                res = response.results[0]
                alt = res.alternatives[0]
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
                return [
                    {
                        "text": alt.transcript.strip(),
                        "confidence": getattr(alt, "confidence", 1.0),
                        "words": words,
                    }
                ]
            return []
        except Exception:
            return []
        finally:
            for p in [temp_wav_file, converted_file]:
                try:
                    if p and os.path.exists(p):
                        os.unlink(p)
                except Exception:
                    pass

    def recognize_file(
        self, file_path: str, language: str = None, **kwargs
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        if not self.client or speech is None:
            return []
        lang = language or self.language
        try:
            converted_file = self._convert_audio_if_needed(file_path, self.sample_rate)
            with open(converted_file, "rb") as f:
                content = f.read()
            config_kwargs = {}
            if self.model and self.model != "default":
                config_kwargs["model"] = self.model
                if self.model in ("video", "phone_call"):
                    config_kwargs["use_enhanced"] = True
            recognition_config = speech.RecognitionConfig(
                encoding=speech.RecognitionConfig.AudioEncoding.LINEAR16,
                sample_rate_hertz=self.sample_rate,
                language_code=lang,
                enable_word_time_offsets=True,
                **config_kwargs
            )
            audio = speech.RecognitionAudio(content=content)
            response = self.client.recognize(config=recognition_config, audio=audio)
            if response.results:
                res = response.results[0]
                alt = res.alternatives[0]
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
                return [
                    {
                        "text": alt.transcript.strip(),
                        "confidence": getattr(alt, "confidence", 1.0),
                        "words": words,
                    }
                ]
            return []
        except Exception:
            return []

    @staticmethod
    def get_supported_languages() -> List[Dict[str, str]]:
        """Returns a list of supported language codes."""
        # This list can be extensive. Refer to Google Cloud documentation for a full list.
        # https://cloud.google.com/speech-to-text/docs/languages
        return [
            {"code": "en-US", "name": "English (US)"},
            {"code": "en-GB", "name": "English (UK)"},
            {"code": "es-ES", "name": "Spanish (Spain)"},
            {"code": "fr-FR", "name": "French (France)"},
            {"code": "de-DE", "name": "German (Germany)"},
            {"code": "it-IT", "name": "Italian (Italy)"},
            {"code": "ja-JP", "name": "Japanese (Japan)"},
            {"code": "ko-KR", "name": "Korean (Korea)"},
            {"code": "pt-BR", "name": "Portuguese (Brazil)"},
            {"code": "ru-RU", "name": "Russian (Russia)"},
            {"code": "zh-CN", "name": "Chinese (Simplified)"},
            {"code": "zh-TW", "name": "Chinese (Traditional)"},
        ]

    @staticmethod
    def get_available_models(language: str = None) -> list:
        """Returns a list of available models, optionally filtered by language."""
        # https://cloud.google.com/speech-to-text/docs/speech-to-text-requests
        return [
            "default",
            "command_and_search",
            "phone_call",
            "video",
            "latest_short",
            "latest_long",
        ]

    @staticmethod
    def get_config_schema() -> dict:
        """Returns the JSON schema for the recognizer's configuration."""
        return {
            "type": "object",
            "properties": {
                "google_credentials_path": {
                    "type": "string",
                    "description": "Path to the Google Cloud JSON credentials file.",
                },
                "language": {
                    "type": "string",
                    "description": "Default language code (e.g., en-US).",
                    "default": "en-US",
                    "enum": GoogleSpeechRecognizer.get_supported_languages(),
                },
                "model": {
                    "type": "string",
                    "description": "Recognition model to use.",
                    "default": "default",
                    "enum": GoogleSpeechRecognizer.get_available_models(),
                },
                # Add other Google-specific config options here if needed
            },
            "required": ["google_credentials_path"],
        }

    @staticmethod
    def get_audio_requirements() -> dict:
        """Returns the audio format requirements for this recognizer."""
        return {
            "format": [
                "LINEAR16",
                "FLAC",
                "MULAW",
                "AMR",
                "AMR_WB",
                "OGG_OPUS",
                "SPEEX_WITH_HEADER_BYTE",
                "WEBM_OPUS",
            ],
            "channels": "Mono (Stereo may be downmixed or only first channel processed depending on config)",
            "sample_rate": "8000-48000 Hz (16000 Hz recommended for best results)",
            # Refer to https://cloud.google.com/speech-to-text/docs/basics#audio-encodings
        }

    def is_available(self) -> bool:
        """Checks if the recognizer is available (e.g., credentials are set and valid)."""
        return self.client is not None

    def _convert_audio_if_needed(self, file_path: str, target_sample_rate: int) -> str:
        try:
            with wave.open(file_path, "rb") as wf:
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                sr = wf.getframerate()
                if ch == 1 and sw == 2 and abs(sr - target_sample_rate) <= 100:
                    return file_path
        except Exception:
            pass
        fd, output_file = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            cmd = [
                resolve_ffmpeg_executable(),
                "-y",
                "-i",
                file_path,
                "-acodec",
                "pcm_s16le",
                "-ar",
                str(target_sample_rate),
                "-ac",
                "1",
                output_file,
            ]
            subprocess.run(
                cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )
            return output_file
        except Exception:
            try:
                os.remove(output_file)
            except OSError:
                pass
            return file_path
