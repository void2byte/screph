from .base_recognizer import BaseRecognizer
import json
import logging
import os
import wave
from typing import List, Dict, Union, Optional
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

logger = logging.getLogger(__name__)

# Attempt to import vosk; if it is not installed, creating an instance will fail
try:
    from vosk import Model, KaldiRecognizer, SetLogLevel

    VOSK_AVAILABLE = True
except ImportError:
    VOSK_AVAILABLE = False


class VoskSpeechRecognizer(BaseRecognizer):
    """
    Speech recognizer implementation using the Vosk API for local recognition.
    """

    def __init__(self, config: dict, parent_widget=None):
        """
        Initializes VoskSpeechRecognizer.

        Args:
            config (dict): Configuration dictionary.
                           Expected keys:
                           - "model_path": Path to the Vosk model directory.
                           - "language": Language code (for example "ru", "en-us").
                                         This parameter is used to select the model if model_path is not given
                                         or for extra information, but the main model is defined by model_path.
                           - "sample_rate" (int, optional): Audio sample rate. 16000 by default.
            parent_widget: Parent widget for showing dialogs (optional)
        """
        if not VOSK_AVAILABLE:
            raise RuntimeError(
                translate(
                    "VoiceMessages",
                    "Библиотека Vosk недоступна. Установите или почините voice.local через "
                    "раздел «Зависимости».",
                )
            )

        self.language = config.get(
            "language", "ru"
        )  # Russian by default if not specified
        self.sample_rate = config.get("sample_rate", 16000)
        self.parent_widget = parent_widget

        raw_model_path = config.get("model_path")
        if raw_model_path:
            self.model_path = resolve_vosk_model_path(raw_model_path)
        else:
            raise ValueError(
                translate(
                    "VoiceMessages",
                    "Путь к модели Vosk ('model_path') должен быть указан в конфигурации. "
                    "Используйте voice_recognition.vosk.model_path или раздел "
                    "«Зависимости».",
                )
            )

        # Punctuation parameters
        self.punctuation_enabled = config.get("punctuation_enabled", False)
        raw_punctuation_path = config.get("punctuation_model_path", "")
        if raw_punctuation_path:
            self.punctuation_model_path = resolve_vosk_model_path(raw_punctuation_path)
        else:
            self.punctuation_model_path = ""
        self._punctuation_restorer: Optional["PunctuationRestorer"] = None

        if not os.path.exists(self.model_path):
            raise FileNotFoundError(
                translate(
                    "VoiceMessages",
                    "Директория с моделью Vosk не найдена: {model_path}",
                ).format(model_path=self.model_path)
            )

        # Disable Vosk logging so as not to clutter the output
        SetLogLevel(-1)

        # Use VoskModelManager to load the model
        self.model_manager = VoskModelManager()

        try:
            # Load the model with the option to show a progress dialog
            success = self.model_manager.load_model(
                self.model_path, self.parent_widget, show_dialog=True
            )

            if not success:
                raise RuntimeError(translate(
                    "VoiceMessages",
                    "Загрузка модели была отменена или произошла ошибка",
                ))

            # Get the loaded objects from the manager
            self.model = self.model_manager.current_model
            self.recognizer = self.model_manager.get_recognizer()

            self.recognizer.SetWords(True)  # Enable returning word-level information
        except Exception as e:
            raise RuntimeError(
                translate(
                    "VoiceMessages",
                    "Ошибка инициализации модели Vosk из {model_path}: {e}",
                ).format(model_path=self.model_path, e=e)
            )

        # Initialize PunctuationRestorer if enabled
        self._init_punctuation_restorer()

    def _init_punctuation_restorer(self) -> None:
        """
        Initializes PunctuationRestorer if punctuation is enabled.
        The model may be loaded from the HuggingFace Hub or locally.
        """
        logger.info(
            f"[Punctuation] Checking settings: enabled={self.punctuation_enabled}, model_path='{self.punctuation_model_path}'"
        )

        if not self.punctuation_enabled:
            logger.info("[Punctuation] Disabled in the settings")
            return

        if not PUNCTUATION_AVAILABLE:
            logger.error(
                "[Punctuation] The PunctuationRestorer module is unavailable. "
                "Check the import of voice_control.utils.punctuation_restorer"
            )
            return

        try:
            # Create the restorer with a path (if given) or by language
            if self.punctuation_model_path and os.path.exists(
                self.punctuation_model_path
            ):
                logger.info(
                    f"[Punctuation] Creating with a local model: {self.punctuation_model_path}"
                )
                self._punctuation_restorer = PunctuationRestorer(
                    model_path=self.punctuation_model_path
                )
            else:
                # Use a HuggingFace model for the language
                logger.info(
                    f"[Punctuation] Creating with a HuggingFace model for language: {self.language}"
                )
                self._punctuation_restorer = PunctuationRestorer(language=self.language)

            logger.info(f"[Punctuation] PunctuationRestorer created successfully")
        except Exception as e:
            logger.error(
                f"[Punctuation] PunctuationRestorer initialization error: {e}",
                exc_info=True,
            )
            self._punctuation_restorer = None

    def _apply_punctuation(self, text: str) -> str:
        """
        Applies punctuation restoration to the text.

        Args:
            text: Text without punctuation

        Returns:
            Text with punctuation (if a restorer is available) or the original text
        """
        if not self._punctuation_restorer:
            logger.debug(
                f"[Punctuation] Restorer is not initialized, returning the original text"
            )
            return text

        try:
            logger.info("[Punctuation] Applying: chars=%d", len(text))
            result = self._punctuation_restorer.restore(text)
            if result != text:
                logger.info(
                    "[Punctuation] Text changed: input_chars=%d, output_chars=%d",
                    len(text),
                    len(result),
                )
            else:
                logger.warning(f"[Punctuation] Text unchanged after applying")
            return result
        except Exception as e:
            logger.error(f"[Punctuation] Error while applying: {e}", exc_info=True)
            return text

    def recognize_audio_data(
        self, audio_data: bytes, sample_rate: int, channels: int, sample_width: int
    ) -> dict:
        """
        Recognizes speech from audio data (WAV PCM 16-bit mono format).

        Args:
            audio_data (bytes): Audio data.

        Returns:
            dict: Dictionary with recognition results in the format:
                  {"success": True/False, "text": "recognized text", "results": [...]}
        """
        try:
            # Diagnostic logging of input data
            logger.info("VoskSpeechRecognizer: Audio data received")
            logger.info(f"VoskSpeechRecognizer: Model sample rate: {self.sample_rate}")

            # Check that the data is not empty
            if not audio_data:
                logger.warning("VoskSpeechRecognizer: Received empty audio data")
                return {"success": False, "error": translate("VoiceMessages", "Пустые аудиоданные")}

            # Log the first few bytes to diagnose the format
            if len(audio_data) >= 44:  # Minimum WAV header size
                header_info = audio_data[:44]
                # Check the WAV header
                if header_info[:4] == b"RIFF" and header_info[8:12] == b"WAVE":
                    logger.info(
                        "VoskSpeechRecognizer: Valid WAV header detected"
                    )
                else:
                    logger.warning(
                        "VoskSpeechRecognizer: WAV header not found or invalid"
                    )
            else:
                logger.warning(
                    "VoskSpeechRecognizer: Audio data is too short for a WAV header"
                )

            # Recognition attempt: pass all the audio data and get the final result
            logger.info(
                "VoskSpeechRecognizer: Passing all audio data to the recognizer with AcceptWaveform"
            )
            self.recognizer.AcceptWaveform(audio_data)

            result_json = self.recognizer.FinalResult()
            result = json.loads(result_json)

            # In the final result the text is in the 'text' key
            text = result.get("text", "").strip()
            result_words = result.get("result")
            logger.info(
                "VoskSpeechRecognizer: Final result: chars=%d, words=%d",
                len(text),
                len(result_words) if isinstance(result_words, list) else 0,
            )

            # Apply punctuation to the recognized text
            punctuated_text = self._apply_punctuation(text)
            if punctuated_text != text:
                logger.info(
                    "VoskSpeechRecognizer: Punctuation applied: chars=%d",
                    len(punctuated_text),
                )

            if not text:
                logger.warning(
                    "VoskSpeechRecognizer: Text not recognized: result_keys=%s",
                    sorted(result),
                )
                return {"success": False, "error": translate("VoiceMessages", "Текст не распознан")}

            # Build word dictionaries with start and end times
            # FinalResult() returns a 'result' key with words if SetWords(True)
            words_info = []
            if "result" in result and isinstance(result["result"], list):
                words_info = [
                    {
                        "word": word_data["word"],
                        "start_time": word_data["start"],
                        "end_time": word_data["end"],
                        "confidence": word_data.get(
                            "conf", 1.0
                        ),  # Confidence for the word
                    }
                    for word_data in result["result"]
                ]

            # Form the result in the same format as Yandex
            result_item = {
                "text": punctuated_text,
                "confidence": 1.0,  # Overall confidence for the final result is not always available
                "words": words_info,
            }

            return {
                "success": True,
                "text": punctuated_text,
                "normalized_text": punctuated_text,
                "raw_text": text,  # Original text without punctuation
                "results": [result_item],
            }
        except Exception as e:
            # Error logging
            print(f"Error during Vosk audio data recognition: {e}")
            return {"success": False, "error": translate(
                "VoiceMessages",
                "Ошибка распознавания: {e}",
            ).format(e=e)}

    def recognize_file(self, file_path: str) -> dict:
        """
        Recognizes speech from an audio file (WAV PCM 16-bit mono is expected).

        Args:
            file_path (str): Path to the audio file.

        Returns:
            dict: Dictionary with recognition results in the format:
                  {"success": True/False, "text": "recognized text", "results": [...]}
        """
        if not os.path.exists(file_path):
            raise FileNotFoundError(translate(
                "VoiceMessages",
                "Аудиофайл не найден: {file_path}",
            ).format(file_path=file_path))

        try:
            with wave.open(file_path, "rb") as wf:
                if (
                    wf.getnchannels() != 1
                    or wf.getsampwidth() != 2
                    or wf.getcomptype() != "NONE"
                ):
                    # TODO: Add conversion if the format is not supported
                    # For now just raise an error or a warning
                    raise ValueError(
                        translate(
                            "VoiceMessages",
                            "Аудиофайл {file_path} должен быть в формате WAV PCM 16-bit "
                            "mono. Текущий формат: каналы={getnchannels}, ширина "
                            "сэмпла={getsampwidth}, компрессия={getcomptype}",
                        ).format(
                            file_path=file_path,
                            getnchannels=wf.getnchannels(),
                            getsampwidth=wf.getsampwidth(),
                            getcomptype=wf.getcomptype(),
                        )
                    )

                # Check sample_rate in case it differs from what the model expects
                if wf.getframerate() != self.sample_rate:
                    # TODO: Implement resampling or warn the user
                    # print(f"Warning: The sample rate of file {wf.getframerate()} Hz "
                    #       f"differs from the one expected by the model {self.sample_rate} Hz.")
                    # For now we will try to recognize it as is, but this may affect quality
                    # Vosk requires matching sample_rate to work correctly
                    # Recreate the recognizer with the file's rate, if possible and supported by the model
                    # This is a simplification; in reality it is better to convert the audio.
                    try:
                        temp_recognizer = KaldiRecognizer(self.model, wf.getframerate())
                        temp_recognizer.SetWords(True)
                    except Exception as e:
                        raise ValueError(
                            translate(
                                "VoiceMessages",
                                "Модель Vosk не поддерживает частоту дискретизации "
                                "{getframerate} Hz файла {file_path}. Ошибка: {e}",
                            ).format(getframerate=wf.getframerate(), file_path=file_path, e=e)
                        )
                else:
                    temp_recognizer = (
                        self.recognizer
                    )  # Use the main recognizer

                results = []
                while True:
                    data = wf.readframes(4000)  # Read in portions
                    if len(data) == 0:
                        break
                    if temp_recognizer.AcceptWaveform(data):
                        result_json = temp_recognizer.Result()
                        # print(f"Vosk Result: {result_json}") # For debugging
                        res = json.loads(result_json)
                        if res.get("text"):
                            words_info = []
                            if "result" in res and isinstance(res["result"], list):
                                words_info = [
                                    {
                                        "word": word_data["word"],
                                        "start_time": word_data["start"],
                                        "end_time": word_data["end"],
                                        "confidence": word_data.get("conf", 1.0),
                                    }
                                    for word_data in res["result"]
                                ]
                            results.append(
                                {
                                    "text": res["text"],
                                    "confidence": 1.0,
                                    "words": words_info,
                                }
                            )

                # Get the final result after the end of the file
                final_result_json = temp_recognizer.FinalResult()
                # print(f"Vosk Final Result: {final_result_json}") # For debugging
                final_res = json.loads(final_result_json)
                if final_res.get("text") and (
                    not results or results[-1]["text"] != final_res["text"]
                ):
                    words_info = []
                    if "result" in final_res and isinstance(final_res["result"], list):
                        words_info = [
                            {
                                "word": word_data["word"],
                                "start_time": word_data["start"],
                                "end_time": word_data["end"],
                                "confidence": word_data.get("conf", 1.0),
                            }
                            for word_data in final_res["result"]
                        ]
                    results.append(
                        {
                            "text": final_res["text"],
                            "confidence": 1.0,
                            "words": words_info,
                        }
                    )

                # Form the result in the same format as Yandex
                if results:
                    full_text = " ".join(
                        [
                            result.get("text", "")
                            for result in results
                            if result.get("text")
                        ]
                    )
                    return {
                        "success": True,
                        "text": full_text,
                        "normalized_text": full_text,
                        "results": results,
                    }
                else:
                    return {"success": False, "error": translate(
                        "VoiceMessages",
                        "Текст не распознан",
                    )}
        except wave.Error as e:
            raise ValueError(translate(
                "VoiceMessages",
                "Ошибка чтения WAV файла {file_path}: {e}",
            ).format(file_path=file_path, e=e))
        except Exception as e:
            # Error logging
            print(f"Error during Vosk file recognition ({file_path}): {e}")
            return {"success": False, "error": translate(
                "VoiceMessages",
                "Ошибка распознавания файла: {e}",
            ).format(e=e)}

    @staticmethod
    def get_supported_languages() -> List[Dict[str, str]]:
        """
        Returns the list of supported language codes.
        Depends on the available Vosk models.
        """
        # This is an approximate list. The real list depends on which models the user downloaded/installed.
        # You can scan the models directory or let the user specify them.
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
    def get_available_models(language: str = None) -> list[str]:
        """
        Returns the list of available models for the specified language.
        For Vosk, a "model" is usually a path to the model directory.
        The user must download the model and specify the path to it.
        This method can be used to show a list of "known" paths or model names.
        """
        # Vosk has no centralized list of models like cloud APIs do.
        # Models are downloaded by the user. This method can be a stub
        # or try to find models in a predefined directory.
        # Example: return ["vosk-model-ru-0.22", "vosk-model-small-en-us-0.15"]
        # At this stage we expect the user to give the full path in 'model_path'.
        if language:
            return [f"model_for_{language}"]  # Stub
        return ["general_model"]  # Stub

    @staticmethod
    def get_config_schema() -> dict:
        """
        Returns the JSON schema for the configuration dictionary of this recognizer.
        """
        return {
            "type": "object",
            "properties": {
                "model_path": {
                    "type": "string",
                    "description": translate(
                        "VoiceMessages",
                        "Путь к директории с моделью Vosk (например, "
                        "/path/to/vosk-model-ru-0.22).",
                    ),
                },
                "language": {
                    "type": "string",
                    "description": translate(
                        "VoiceMessages",
                        "Код языка (например, 'ru', 'en-us'). Используется для информации, "
                        "основная модель определяется model_path.",
                    ),
                    "default": "ru",
                },
                "sample_rate": {
                    "type": "integer",
                    "description": translate(
                        "VoiceMessages",
                        "Ожидаемая частота дискретизации аудио (Гц). По умолчанию 16000.",
                    ),
                    "default": 16000,
                },
            },
            "required": ["model_path"],
        }

    @staticmethod
    def get_audio_format_requirements() -> dict:
        """
        Returns a dictionary with the audio format requirements.
        """
        return {
            "format": "WAV",
            "encoding": "PCM_S16LE",  # 16-bit Signed Little Endian PCM
            "channels": 1,  # Mono
            "sample_rate_hertz": translate(
                "VoiceMessages",
                "Зависит от модели, обычно 8000, 16000 или 48000. Указывается в "
                "config['sample_rate']",
            ),
        }

    def cleanup(self):
        """
        Releases the resources used by the recognizer.
        """
        # Unload the model through the manager
        if hasattr(self, "model_manager"):
            self.model_manager.unload_model()

        self.model = None
        self.recognizer = None


# Usage example (for testing):
if __name__ == "__main__":
    if not VOSK_AVAILABLE:
        print("Vosk is not available, the example cannot be run.")
    else:
        # Specify the correct path to your Vosk model
        # For example, download a model from here: https://alphacephei.com/vosk/models
        # and unpack it.
        MODEL_DIR = (
            "C:/path/to/your/vosk-model-small-ru-0.22"  # <--- REPLACE WITH YOUR PATH
        )

        if not os.path.exists(MODEL_DIR) or "ЗАМЕНИТЕ НА ВАШ ПУТЬ" in MODEL_DIR:
            print(
                f"Please specify the correct path to the Vosk model in the MODEL_DIR variable."
            )
            print(f"Current path: {MODEL_DIR}")
            exit()

        config_vosk = {"model_path": MODEL_DIR, "language": "ru", "sample_rate": 16000}

        try:
            recognizer = VoskSpeechRecognizer(config_vosk)
            print("Vosk Recognizer initialized.")
            print(
                f"Supported languages (approximate list): {VoskSpeechRecognizer.get_supported_languages()}"
            )
            print(
                f"Configuration schema: {json.dumps(VoskSpeechRecognizer.get_config_schema(), indent=2, ensure_ascii=False)}"
            )
            print(
                f"Audio requirements: {json.dumps(VoskSpeechRecognizer.get_audio_format_requirements(), indent=2, ensure_ascii=False)}"
            )

            # Create a test WAV file for recognition
            test_wav_path = "test_vosk_audio.wav"
            sample_rate = 16000
            duration = 2  # seconds
            frequency = 440  # Hz (note A)
            n_frames = int(sample_rate * duration)

            # Simple sine wave data (not real speech, just for a format test)
            # In reality, use a file with real speech
            # This block will create silence, since a sine wave is not speech
            # Replace this with reading a real audio file for the recognition test
            # audio_content = b'\x00\x00' * n_frames # Silence

            # For a real test you need a test.wav file in PCM 16kHz 16bit mono format
            # Example: download a test file or record your own.
            # If you have a 'test.wav' file in the current directory:
            # test_wav_path = "test.wav"
            # if os.path.exists(test_wav_path):
            #     print(f"\nRecognizing file: {test_wav_path}")
            #     results = recognizer.recognize_file(test_wav_path)
            #     if results:
            #         for res in results:
            #             print(f"  Text: {res['text']}")
            #             if res['words']:
            #                 print(f"  Words: {res['words']}")
            #     else:
            #         print("  Nothing recognized or an error occurred.")
            # else:
            #     print(f"Test file {test_wav_path} not found. Skipping the file recognition test.")

            print(
                "\nCreate or specify a path to a real audio file (WAV, 16kHz, 16-bit, mono) for testing."
            )
            print(
                "For example, put the file 'test.wav' in the script directory and uncomment the block above."
            )

        except RuntimeError as e:
            print(f"Vosk example error: {e}")
        except FileNotFoundError as e:
            print(f"Model path error: {e}")
        except ValueError as e:
            print(f"Value error: {e}")
