import requests
from typing import Dict, Any, List, Union
import wave
import io
import uuid
from voice_control.recognizers.base_recognizer import BaseRecognizer
from voice_control.settings_access import get_voice_setting

# Import of the secrets system
try:
    from utils.secrets_config import secrets

    _SECRETS_AVAILABLE = True
except ImportError:
    _SECRETS_AVAILABLE = False


class GoogleBackendRecognizer(BaseRecognizer):
    def __init__(self):
        raise RuntimeError(
            "Google backend recognition is unavailable: the Screph backend "
            "currently exposes only the Yandex recognition contract"
        )

    def recognize_file(
        self, file_path: str
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        with open(file_path, "rb") as f:
            audio_data = f.read()
        return self.recognize_audio_data(audio_data)

    def recognize_audio_data(
        self,
        audio_data: bytes,
        sample_rate: int = 16000,
        channels: int = 1,
        sample_width: int = 2,
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        try:
            # Get the token ONLY from the encrypted storage
            if _SECRETS_AVAILABLE:
                user_token = secrets.get("SCREPH_USER_TOKEN", "")
            else:
                from utils.secret_types import SecretBackendError

                raise SecretBackendError(
                    "SCREPH_USER_TOKEN",
                    "secrets_config is unavailable",
                )

            if not user_token:
                raise RuntimeError("Screph backend user token is not configured")
            cfg = {
                "language": get_voice_setting(
                    "voice_recognition.google.language", "ru-RU"
                ),
                "model": get_voice_setting("voice_recognition.google.model", "default"),
                "audio_format": "lpcm",
                "sample_rate": sample_rate,
            }
            headers = {
                "Authorization": f"Token {user_token}",
                "Idempotency-Key": str(uuid.uuid4()),
                "X-Recognition-Language": cfg["language"],
                "X-Recognition-Model": cfg["model"],
                "X-Recognition-Format": cfg["audio_format"],
                "X-Recognition-Sample-Rate": str(cfg["sample_rate"]),
            }
            wav_buffer = io.BytesIO()
            with wave.open(wav_buffer, "wb") as wf:
                wf.setnchannels(channels)
                wf.setsampwidth(sample_width)
                wf.setframerate(sample_rate)
                wf.writeframes(audio_data)
            wav_data = wav_buffer.getvalue()
            files = {"audio": ("audio.wav", wav_data, "audio/wav")}
            response = requests.post(
                self.api_url, files=files, headers=headers, timeout=20
            )
            response.raise_for_status()
            data = response.json()
            if data.get("schema_version") != "screph-speech-inference.v1":
                raise RuntimeError("Backend returned an unsupported speech schema")
            if data.get("status") != "succeeded":
                error = data.get("error")
                if isinstance(error, dict):
                    raise RuntimeError(
                        str(error.get("message") or "Backend recognition failed")
                    )
                raise RuntimeError("Backend recognition failed without a typed error")
            result = data.get("result")
            alternatives = (
                result.get("alternatives") if isinstance(result, dict) else None
            )
            if isinstance(alternatives, list):
                return alternatives
            raise RuntimeError(
                "Backend recognition returned no recognized alternatives"
            )
        except requests.exceptions.RequestException as exc:
            raise RuntimeError(f"Backend recognition request failed: {exc}") from exc
