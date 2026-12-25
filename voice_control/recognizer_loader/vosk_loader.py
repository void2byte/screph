import logging
from voice_control.recognizers.vosk_recognizer import VoskSpeechRecognizer
from voice_control.runtime_settings import VoskRecognizerRuntimeSettings

# Import of the Vosk streaming recognizer
try:
    from voice_control.recognizers.vosk_streaming_recognizer import (
        VoskStreamingRecognizer,
    )

    VOSK_STREAMING_AVAILABLE = True
except ImportError:
    VoskStreamingRecognizer = None
    VOSK_STREAMING_AVAILABLE = False

logger = logging.getLogger(__name__)


def load_vosk_recognizer(settings_manager):
    """Loading the Vosk recognizer.

    Settings are read from the active voice settings backend.

    Supported modes:
    - batch (default): batch recognition via VoskSpeechRecognizer
    - streaming: streaming real-time recognition via VoskStreamingRecognizer
    """
    vosk_settings = VoskRecognizerRuntimeSettings.load(settings_manager)
    logger.debug("Vosk settings: %s", vosk_settings)

    if not vosk_settings.model_path:
        logger.warning("The Vosk model path is not set in the settings")
        return None

    config = vosk_settings.to_loader_config()

    logger.info(
        "Configuration for the Vosk recognizer (mode=%s): %s",
        vosk_settings.mode,
        config,
    )

    # Operating mode selection
    if vosk_settings.mode == "streaming":
        if VOSK_STREAMING_AVAILABLE:
            logger.info("Loading VoskStreamingRecognizer (streaming mode)")
            return VoskStreamingRecognizer(config)
        else:
            logger.warning(
                "VoskStreamingRecognizer is unavailable, using batch mode. "
                "Check that the file vosk_streaming_recognizer.py exists"
            )

    return VoskSpeechRecognizer(config)
