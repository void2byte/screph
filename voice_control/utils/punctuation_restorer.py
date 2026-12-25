"""
Module for restoring punctuation and letter case in recognized text.

Uses HuggingFace models or falls back to simple rules.

Legacy recasepunc bundles are not executed: they contain Python code and a pickle
checkpoint, so they are not a safe runtime artifact.
"""

import logging
import os
import re
from typing import Optional, List
from screph_process.messages import translate

logger = logging.getLogger(__name__)

# Optional ML stacks are resolved only when punctuation is actually requested.
# Importing a voice widget must not load Torch or Transformers.
pipeline = None
torch = None
TRANSFORMERS_AVAILABLE: bool | None = None
TORCH_AVAILABLE: bool | None = None


def _load_ml_dependencies() -> bool:
    global TRANSFORMERS_AVAILABLE, TORCH_AVAILABLE, pipeline, torch
    if (
        TRANSFORMERS_AVAILABLE is True
        and TORCH_AVAILABLE is True
        and pipeline is not None
        and torch is not None
    ):
        return True
    try:
        from transformers import pipeline as transformers_pipeline
        import torch as torch_module
    except ImportError:
        TRANSFORMERS_AVAILABLE = False
        TORCH_AVAILABLE = False
        return False
    pipeline = transformers_pipeline
    torch = torch_module
    TRANSFORMERS_AVAILABLE = True
    TORCH_AVAILABLE = True
    return True


class PunctuationRestorer:
    """
    Restoration of punctuation and letter case for recognized text.

    Supports two modes:
    1. HuggingFace models (recommended) - loaded automatically from the Hub
    2. Simple rules (fallback) - works without dependencies

    Usage example:
        # With a HuggingFace model
        restorer = PunctuationRestorer(language="ru")
        text = restorer.restore("привет как дела я хорошо")
        # Result: "Привет, как дела? Я хорошо."

        # Or with a local model
        restorer = PunctuationRestorer(model_path="/path/to/model")
    """

    _instances: dict = {}  # Instance cache
    _loaded_model_path: str = None  # Path to the loaded model
    _model_loaded: bool = False  # Flag that the model is already loaded into RAM

    # HuggingFace punctuation models by language
    HUGGINGFACE_MODELS = {
        "ru": "Kegro/punctuation-restoration-ru",
        "en": "oliverguhr/fullstop-punctuation-multilingual-base",
        "de": "oliverguhr/fullstop-punctuation-multilingual-base",
        "multilingual": "oliverguhr/fullstop-punctuation-multilingual-base",
    }

    def __new__(cls, model_path: str = None, language: str = "ru"):
        """Singleton-like behaviour to save memory."""
        cache_key = model_path or language
        if cache_key in cls._instances:
            logger.debug(
                f"Using the cached PunctuationRestorer for {cache_key}"
            )
            return cls._instances[cache_key]

        instance = super().__new__(cls)
        cls._instances[cache_key] = instance
        return instance

    @classmethod
    def clear_cache(cls, force: bool = False):
        """
        Clears the instance cache.

        Args:
            force: If True, fully clears the cache and resets the load flag.
                   If False (default), clears only if the path has changed.
        """
        if force:
            cls._instances.clear()
            cls._loaded_model_path = None
            cls._model_loaded = False
            logger.info("[PunctuationRestorer] Cache fully cleared")
        else:
            cls._instances.clear()
            logger.info("[PunctuationRestorer] Instance cache cleared")

    @classmethod
    def is_model_loaded(cls, model_path: str = None) -> bool:
        """
        Checks whether the model is loaded into RAM.

        Args:
            model_path: Path to the model to check. If None, checks for any loaded model.

        Returns:
            True if the model is already loaded
        """
        if not cls._model_loaded:
            return False

        if model_path is None:
            return True

        # Check that the path matches
        return cls._loaded_model_path == model_path

    def __init__(self, model_path: str = None, language: str = "ru"):
        """
        Initializes PunctuationRestorer.

        Args:
            model_path: Path to a local model (optional)
            language: Language code (ru, en, de) for automatic model loading
        """
        if hasattr(self, "_initialized") and self._initialized:
            return

        self.model_path = model_path
        self.language = language
        self._pipeline = None
        self._predictor = None  # For recasepunc models
        self._use_simple_rules = False
        self._initialized = False

        # Determine the language from the model path, if given
        if model_path:
            self.language = self._detect_language_from_path(model_path)

        logger.info(
            f"[PunctuationRestorer] Created: language={self.language}, model_path={model_path}"
        )
        self._initialized = True

    def _ensure_loaded(self) -> bool:
        """
        Lazy loading of the model on first access.

        Returns:
            True if the model was loaded successfully or a fallback is available
        """
        if (
            self._pipeline is not None
            or self._predictor is not None
            or self._use_simple_rules
        ):
            logger.debug(
                f"[PunctuationRestorer] Already loaded: pipeline={self._pipeline is not None}, predictor={self._predictor is not None}, simple_rules={self._use_simple_rules}"
            )
            return True

        try:
            # Legacy recasepunc bundle contains executable Python and a pickle
            # checkpoint. Never import code from a downloaded model directory.
            if self.model_path and os.path.exists(self.model_path):
                recasepunc_script = os.path.join(self.model_path, "recasepunc.py")
                checkpoint_file = os.path.join(self.model_path, "checkpoint")

                if os.path.exists(recasepunc_script) and os.path.exists(
                    checkpoint_file
                ):
                    logger.error(
                        "[PunctuationRestorer] Legacy recasepunc bundle was "
                        "rejected because downloaded executable code and pickle "
                        "checkpoints are not trusted runtime assets"
                    )
                    self._use_simple_rules = True
                    return True

            if not _load_ml_dependencies():
                logger.warning(
                    "[PunctuationRestorer] Optional Transformers/Torch runtime "
                    "is unavailable. Using simple punctuation rules."
                )
                self._use_simple_rules = True
                return True

            if self.model_path and os.path.exists(self.model_path):
                logger.info(
                    f"[PunctuationRestorer] Loading a local HuggingFace model: {self.model_path}"
                )
                return self._load_huggingface_model(self.model_path)

            model_name = self.HUGGINGFACE_MODELS.get(
                self.language, self.HUGGINGFACE_MODELS["multilingual"]
            )
            logger.info(
                f"[PunctuationRestorer] Loading a model from HuggingFace: {model_name}"
            )
            return self._load_huggingface_model(model_name)

        except Exception as e:
            logger.warning(
                f"[PunctuationRestorer] Model loading error: {e}. Using simple rules.",
                exc_info=True,
            )
            self._use_simple_rules = True
            return True

    def _load_recasepunc_model(self) -> bool:
        """Reject legacy executable/pickle bundles and use safe local rules."""
        logger.error(
            "[PunctuationRestorer] recasepunc loading is disabled by security policy"
        )
        self._predictor = None
        self._use_simple_rules = True
        return True

    def _load_huggingface_model(self, model_name: str) -> bool:
        """Loads a model from the HuggingFace Hub or a local HF model."""
        try:
            device = "cuda" if torch.cuda.is_available() else "cpu"
            logger.info(f"[PunctuationRestorer] Device used: {device}")

            # Load the pipeline for token-classification
            self._pipeline = pipeline(
                "token-classification",
                model=model_name,
                aggregation_strategy="simple",
                device=device,
            )

            # Set the successful load flag
            PunctuationRestorer._model_loaded = True
            PunctuationRestorer._loaded_model_path = model_name

            logger.info(
                f"[PunctuationRestorer] HuggingFace model loaded successfully: {model_name}"
            )
            return True

        except Exception as e:
            logger.error(
                f"[PunctuationRestorer] Error loading the HuggingFace model: {e}",
                exc_info=True,
            )
            self._use_simple_rules = True
            return True

    def restore(self, text: str) -> str:
        """
        Adds punctuation and capital letters to the text.

        Args:
            text: Text without punctuation (Vosk recognition result)

        Returns:
            Text with punctuation and correct letter case.
        """
        if not text or not text.strip():
            logger.debug(f"[PunctuationRestorer] Empty text, skipping")
            return text

        logger.info("[PunctuationRestorer] restore(): chars=%d", len(text))

        if not self._ensure_loaded():
            logger.error("[PunctuationRestorer] Failed to load the model")
            return text

        try:
            if self._use_simple_rules:
                logger.info("[PunctuationRestorer] Applying simple rules")
                result = self._apply_simple_rules(text)
            elif self._predictor is not None:
                logger.info("[PunctuationRestorer] Applying the recasepunc model")
                result = self._apply_recasepunc(text)
            elif self._pipeline is not None:
                logger.info("[PunctuationRestorer] Applying the HuggingFace model")
                result = self._apply_model_punctuation(text)
            else:
                logger.warning(
                    "[PunctuationRestorer] No model loaded, using simple rules"
                )
                result = self._apply_simple_rules(text)

            logger.info(
                "[PunctuationRestorer] restore() finished: chars=%d", len(result)
            )
            return result

        except Exception as e:
            logger.error(
                f"[PunctuationRestorer] Error during restoration: {e}", exc_info=True
            )
            return self._apply_simple_rules(text)

    def _apply_recasepunc(self, text: str) -> str:
        """
        Applies the recasepunc model to restore punctuation.

        Args:
            text: Source text without punctuation

        Returns:
            Text with punctuation and correct letter case
        """
        if not self._predictor:
            return text

        try:
            # Tokenize the text
            tokens = list(enumerate(self._predictor.tokenize(text)))

            # Get the predictions
            results = ""
            for token, case_label, punc_label in self._predictor.predict(
                tokens, lambda x: x[1]
            ):
                prediction = self._predictor.map_punc_label(
                    self._predictor.map_case_label(token[1], case_label), punc_label
                )
                if token[1][0] != "#":
                    results = results + " " + prediction
                else:
                    results = results + prediction

            return results.strip()

        except Exception as e:
            logger.error(f"[PunctuationRestorer] recasepunc error: {e}", exc_info=True)
            return self._apply_simple_rules(text)

    def _apply_model_punctuation(self, text: str) -> str:
        """
        Applies the model to restore punctuation.

        Args:
            text: Source text

        Returns:
            Text with punctuation
        """
        if not self._pipeline:
            return text

        # Get predictions from the model
        predictions = self._pipeline(text.lower())

        # Process the results
        result_words = []
        current_pos = 0
        words = text.lower().split()

        for word in words:
            # Look for the matching prediction
            punct = ""
            for pred in predictions:
                if pred.get("word", "").strip().lower() == word.lower():
                    label = pred.get("entity_group", "").upper()
                    if label == "PERIOD" or label == "0":
                        punct = "."
                    elif label == "COMMA":
                        punct = ","
                    elif label == "QUESTION":
                        punct = "?"
                    elif label == "EXCLAMATION":
                        punct = "!"
                    break

            result_words.append(word + punct)

        # Assemble the text and apply capitalization
        result = " ".join(result_words)
        result = self._capitalize_sentences(result)

        return result

    def _apply_simple_rules(self, text: str) -> str:
        """
        Applies simple rules for basic punctuation.

        Rules:
        - Capitalization of the first letter
        - A period at the end if there is no other mark
        - Basic capitalization after periods

        Args:
            text: Source text

        Returns:
            Text with basic punctuation
        """
        if not text:
            return text

        # Remove extra spaces
        text = " ".join(text.split())

        # Capitalize the first letter
        if text:
            text = text[0].upper() + text[1:]

        # Add a period at the end if there is no punctuation mark
        if text and text[-1] not in ".!?;:":
            text += "."

        # Capitalize after periods
        text = self._capitalize_sentences(text)

        return text

    def _capitalize_sentences(self, text: str) -> str:
        """Capitalizes the first letter after punctuation marks."""
        # Pattern for finding a letter after a punctuation mark and a space
        pattern = r"([.!?]\s+)([а-яa-z])"

        def capitalize_match(match):
            return match.group(1) + match.group(2).upper()

        result = re.sub(pattern, capitalize_match, text)

        # Capitalize the first letter
        if result:
            result = result[0].upper() + result[1:]

        return result

    def restore_batch(self, texts: List[str]) -> List[str]:
        """Restores punctuation for a list of texts."""
        return [self.restore(text) for text in texts]

    @property
    def is_loaded(self) -> bool:
        """Checks whether the model is loaded."""
        return self._pipeline is not None or self._use_simple_rules

    @property
    def uses_model(self) -> bool:
        """Returns True if an ML model is used (not simple rules)."""
        return self._pipeline is not None and not self._use_simple_rules

    def unload(self) -> None:
        """Unloads the model from memory."""
        if self._pipeline is not None:
            del self._pipeline
            self._pipeline = None
            logger.info(f"Punctuation model unloaded")

            # Clear the cache
            cache_key = self.model_path or self.language
            if cache_key in self._instances:
                del self._instances[cache_key]

    @staticmethod
    def is_model_valid(model_path: str) -> tuple:
        """
        Checks the validity of the model path.

        Returns:
            tuple: (is_valid: bool, error_message: str)
        """
        if not model_path:
            return True, translate("VoiceMessages", "Будет использована модель по умолчанию")

        if not os.path.exists(model_path):
            return False, translate(
                "VoiceMessages",
                "Директория не существует: {model_path}",
            ).format(model_path=model_path)

        if not os.path.isdir(model_path):
            return False, translate(
                "VoiceMessages",
                "Путь не является директорией: {model_path}",
            ).format(model_path=model_path)

        # Check that the transformers model files are present
        required_files = ["config.json"]
        has_required = any(
            os.path.exists(os.path.join(model_path, f)) for f in required_files
        )

        if not has_required:
            return False, translate("VoiceMessages", "Не найдены файлы модели (config.json)")

        return True, translate("VoiceMessages", "Модель валидна")

    @staticmethod
    def _detect_language_from_path(model_path: str) -> str:
        """Determines the model language from the directory name."""
        basename = os.path.basename(model_path).lower()

        if "ru" in basename or "russian" in basename:
            return "ru"
        elif "en" in basename or "english" in basename:
            return "en"
        elif "de" in basename or "german" in basename:
            return "de"
        else:
            return "multilingual"

    @staticmethod
    def get_available_models_info() -> List[dict]:
        """Returns information about the available models."""
        return [
            {
                "language": "ru",
                "name": "Kegro/punctuation-restoration-ru",
                "source": "HuggingFace Hub",
                "description": translate("VoiceMessages", "Русский язык (автозагрузка)"),
            },
            {
                "language": "en",
                "name": "oliverguhr/fullstop-punctuation-multilingual-base",
                "source": "HuggingFace Hub",
                "description": translate("VoiceMessages", "Многоязычная модель (автозагрузка)"),
            },
            {
                "language": "multilingual",
                "name": "oliverguhr/fullstop-punctuation-multilingual-base",
                "source": "HuggingFace Hub",
                "description": translate("VoiceMessages", "Поддержка нескольких языков"),
            },
        ]


# Helper function
def restore_punctuation(text: str, language: str = "ru") -> str:
    """
    Convenience function for restoring punctuation.

    Args:
        text: Text without punctuation
        language: Language code (ru, en, de)

    Returns:
        Text with punctuation
    """
    restorer = PunctuationRestorer(language=language)
    return restorer.restore(text)
