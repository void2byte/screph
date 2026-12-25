from abc import ABC, abstractmethod
from typing import List, Dict, Any, Union


class BaseRecognizer(ABC):
    """Abstract base class for all speech recognizers."""

    @abstractmethod
    def __init__(self, config: Dict[str, Any]):
        """
        Initializes the recognizer with the given configuration.

        :param config: Dictionary with configuration parameters.
        """
        pass

    @abstractmethod
    def recognize_file(
        self, file_path: str
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        """
        Recognizes speech from an audio file.

        :param file_path: Path to the audio file.
        :return: List of dictionaries, each representing one recognition variant.
                 Each variant contains 'text' (recognized text),
                 'confidence' (confidence, if available),
                 and optionally 'words' (list of words with timestamps).
        """
        pass

    @abstractmethod
    def recognize_audio_data(
        self, audio_data: bytes, sample_rate: int, channels: int, sample_width: int
    ) -> List[Dict[str, Union[str, float, List[Dict[str, Union[str, float]]]]]]:
        """
        Recognizes speech from audio data in memory.

        :param audio_data: Audio data as bytes.
        :return: List of dictionaries, like the one returned by `recognize_file`.
        """
        pass

    @staticmethod
    @abstractmethod
    def get_supported_languages() -> List[Dict[str, str]]:
        """
        Returns the list of supported languages.

        :return: List of dictionaries, each containing 'code' (language code, for example 'ru-RU')
                 and 'name' (language name, for example 'Russian').
        """
        pass

    @staticmethod
    @abstractmethod
    def get_available_models(language_code: str) -> List[Dict[str, str]]:
        """
        Returns the list of available models for the specified language.

        :param language_code: Language code.
        :return: List of dictionaries, each containing 'id' (model identifier)
                 and 'name' (model description).
        """
        pass

    @staticmethod
    @abstractmethod
    def get_config_schema() -> Dict[str, Any]:
        """
        Returns the JSON schema for the configuration parameters of this recognizer.

        :return: Dictionary representing the JSON schema.
        """
        pass

    @staticmethod
    @abstractmethod
    def get_audio_format_requirements() -> Dict[str, Any]:
        """
        Returns the audio format requirements.

        :return: Dictionary describing the requirements, for example:
                 {'format': 'wav', 'sample_rate_hz': 16000, 'channels': 1, 'encoding': 'pcm_s16le'}
        """
        pass

    # --- Streaming Interface (Optional) ---

    @property
    def supports_streaming(self) -> bool:
        """
        Returns True if the recognizer supports streaming recognition.
        False by default.
        """
        return False

    def start_streaming_session(self) -> None:
        """
        Starts a streaming recognition session.
        Must be overridden if supports_streaming returns True.
        """
        raise NotImplementedError("Streaming is not supported by this recognizer")

    def stop_streaming_session(self) -> None:
        """
        Stops the streaming recognition session.
        Must be overridden if supports_streaming returns True.
        """
        pass

    def submit_chunk(self, chunk: bytes) -> None:
        """
        Sends an audio data chunk to the streaming recognizer.
        Must be overridden if supports_streaming returns True.

        :param chunk: Audio bytes (LPCM).
        """
        pass
