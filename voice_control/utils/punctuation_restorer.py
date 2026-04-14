"""
Модуль для восстановления пунктуации и регистра в распознанном тексте.

Использует модели для восстановления пунктуации (recasepunc) или fallback
на простые правила, когда модель недоступна.

Модели загружаются с HuggingFace Hub или локально.
"""

import logging
import os
import re
from typing import Optional, List

logger = logging.getLogger(__name__)

# Проверка доступности transformers
try:
    from transformers import pipeline, AutoModelForTokenClassification, AutoTokenizer

    TRANSFORMERS_AVAILABLE = True
except ImportError:
    TRANSFORMERS_AVAILABLE = False

# Проверка доступности torch
try:
    import torch

    TORCH_AVAILABLE = True
except ImportError:
    TORCH_AVAILABLE = False


class PunctuationRestorer:
    """
    Восстановление пунктуации и регистра для распознанного текста.

    Поддерживает два режима:
    1. HuggingFace модели (рекомендуется) - автоматически загружаются из Hub
    2. Простые правила (fallback) - работает без зависимостей

    Пример использования:
        # С HuggingFace моделью
        restorer = PunctuationRestorer(language="ru")
        text = restorer.restore("привет как дела я хорошо")
        # Результат: "Привет, как дела? Я хорошо."

        # Или с локальной моделью
        restorer = PunctuationRestorer(model_path="/path/to/model")
    """

    _instances: dict = {}  # Кэш экземпляров
    _loaded_model_path: str = None  # Путь к загруженной модели
    _model_loaded: bool = False  # Флаг, что модель уже загружена в RAM

    # Модели HuggingFace для пунктуации по языкам
    HUGGINGFACE_MODELS = {
        "ru": "Kegro/punctuation-restoration-ru",
        "en": "oliverguhr/fullstop-punctuation-multilingual-base",
        "de": "oliverguhr/fullstop-punctuation-multilingual-base",
        "multilingual": "oliverguhr/fullstop-punctuation-multilingual-base",
    }

    def __new__(cls, model_path: str = None, language: str = "ru"):
        """Синглтон-подобное поведение для экономии памяти."""
        cache_key = model_path or language
        if cache_key in cls._instances:
            logger.debug(
                f"Используется кэшированный PunctuationRestorer для {cache_key}"
            )
            return cls._instances[cache_key]

        instance = super().__new__(cls)
        cls._instances[cache_key] = instance
        return instance

    @classmethod
    def clear_cache(cls, force: bool = False):
        """
        Очищает кэш экземпляров.

        Args:
            force: Если True, полностью очищает кэш и сбрасывает флаг загрузки.
                   Если False (по умолчанию), очищает только если путь изменился.
        """
        if force:
            cls._instances.clear()
            cls._loaded_model_path = None
            cls._model_loaded = False
            logger.info("[PunctuationRestorer] Кэш полностью очищен")
        else:
            cls._instances.clear()
            logger.info("[PunctuationRestorer] Кэш экземпляров очищен")

    @classmethod
    def is_model_loaded(cls, model_path: str = None) -> bool:
        """
        Проверяет, загружена ли модель в RAM.

        Args:
            model_path: Путь к модели для проверки. Если None, проверяет любую загруженную модель.

        Returns:
            True если модель уже загружена
        """
        if not cls._model_loaded:
            return False

        if model_path is None:
            return True

        # Проверяем совпадение пути
        return cls._loaded_model_path == model_path

    def __init__(self, model_path: str = None, language: str = "ru"):
        """
        Инициализирует PunctuationRestorer.

        Args:
            model_path: Путь к локальной модели (опционально)
            language: Код языка (ru, en, de) для автозагрузки модели
        """
        if hasattr(self, "_initialized") and self._initialized:
            return

        self.model_path = model_path
        self.language = language
        self._pipeline = None
        self._predictor = None  # Для моделей recasepunc
        self._use_simple_rules = False
        self._initialized = False

        # Определяем язык из пути модели, если указан
        if model_path:
            self.language = self._detect_language_from_path(model_path)

        logger.info(
            f"[PunctuationRestorer] Создан: language={self.language}, model_path={model_path}"
        )
        self._initialized = True

    def _ensure_loaded(self) -> bool:
        """
        Ленивая загрузка модели при первом обращении.

        Returns:
            True если модель загружена успешно или доступен fallback
        """
        if (
            self._pipeline is not None
            or self._predictor is not None
            or self._use_simple_rules
        ):
            logger.debug(
                f"[PunctuationRestorer] Уже загружен: pipeline={self._pipeline is not None}, predictor={self._predictor is not None}, simple_rules={self._use_simple_rules}"
            )
            return True

        # Проверяем доступность transformers
        if not TRANSFORMERS_AVAILABLE or not TORCH_AVAILABLE:
            logger.warning(
                f"[PunctuationRestorer] Transformers={TRANSFORMERS_AVAILABLE}, Torch={TORCH_AVAILABLE}. "
                "Используем простые правила пунктуации."
            )
            self._use_simple_rules = True
            return True

        try:
            # Проверяем, является ли это локальной моделью recasepunc
            if self.model_path and os.path.exists(self.model_path):
                recasepunc_script = os.path.join(self.model_path, "recasepunc.py")
                checkpoint_file = os.path.join(self.model_path, "checkpoint")

                if os.path.exists(recasepunc_script) and os.path.exists(
                    checkpoint_file
                ):
                    # Это модель формата recasepunc (vosk-recasepunc-*)
                    logger.info(
                        f"[PunctuationRestorer] Обнаружена модель recasepunc: {self.model_path}"
                    )
                    return self._load_recasepunc_model()
                else:
                    # Попробуем как HuggingFace модель
                    logger.info(
                        f"[PunctuationRestorer] Загрузка локальной HuggingFace модели: {self.model_path}"
                    )
                    return self._load_huggingface_model(self.model_path)
            else:
                # Загружаем из HuggingFace Hub
                model_name = self.HUGGINGFACE_MODELS.get(
                    self.language, self.HUGGINGFACE_MODELS["multilingual"]
                )
                logger.info(
                    f"[PunctuationRestorer] Загрузка модели из HuggingFace: {model_name}"
                )
                return self._load_huggingface_model(model_name)

        except Exception as e:
            logger.warning(
                f"[PunctuationRestorer] Ошибка загрузки модели: {e}. Используем простые правила.",
                exc_info=True,
            )
            self._use_simple_rules = True
            return True

    def _load_recasepunc_model(self) -> bool:
        """Загружает модель формата recasepunc (vosk-recasepunc-*)."""
        try:
            import sys
            import builtins

            # Добавляем путь к модели в sys.path для импорта recasepunc.py
            if self.model_path not in sys.path:
                sys.path.insert(0, self.model_path)

            # Сначала импортируем recasepunc, чтобы классы были доступны для unpickle
            if "recasepunc" in sys.modules:
                del sys.modules["recasepunc"]

            import recasepunc

            # Регистрируем классы из recasepunc в __main__ для корректной десериализации
            # torch.load ищет классы в __main__ при unpickle
            import __main__

            __main__.WordpieceTokenizer = recasepunc.WordpieceTokenizer
            __main__.Config = recasepunc.Config
            __main__.Model = recasepunc.Model

            # Также регистрируем BertTokenizer из transformers
            try:
                from transformers import BertTokenizer

                __main__.BertTokenizer = BertTokenizer
            except ImportError:
                pass

            # Патч для совместимости с PyTorch 2.6+
            original_torch_load = torch.load

            def patched_torch_load(*args, **kwargs):
                if "weights_only" not in kwargs:
                    kwargs["weights_only"] = False
                return original_torch_load(*args, **kwargs)

            torch.load = patched_torch_load

            # Патч для load_state_dict с strict=False (совместимость версий transformers)
            # Исправляет ошибку: Unexpected key(s) in state_dict: "bert.embeddings.position_ids"
            import torch.nn as nn

            original_load_state_dict = nn.Module.load_state_dict

            def patched_load_state_dict(self_module, state_dict, *args, **kwargs):
                if "strict" not in kwargs:
                    kwargs["strict"] = False
                return original_load_state_dict(
                    self_module, state_dict, *args, **kwargs
                )

            nn.Module.load_state_dict = patched_load_state_dict

            try:
                checkpoint_path = os.path.join(self.model_path, "checkpoint")
                logger.info(
                    f"[PunctuationRestorer] Загрузка CasePuncPredictor: {checkpoint_path}, lang={self.language}"
                )

                self._predictor = recasepunc.CasePuncPredictor(
                    checkpoint_path, lang=self.language
                )

                # Устанавливаем флаг успешной загрузки
                PunctuationRestorer._model_loaded = True
                PunctuationRestorer._loaded_model_path = self.model_path

                logger.info(
                    f"[PunctuationRestorer] Модель recasepunc успешно загружена"
                )
                return True
            finally:
                # Восстанавливаем оригинальные функции
                torch.load = original_torch_load
                nn.Module.load_state_dict = original_load_state_dict

        except Exception as e:
            logger.error(
                f"[PunctuationRestorer] Ошибка загрузки recasepunc: {e}", exc_info=True
            )
            self._use_simple_rules = True
            return True

    def _load_huggingface_model(self, model_name: str) -> bool:
        """Загружает модель из HuggingFace Hub или локальную HF модель."""
        try:
            device = "cuda" if torch.cuda.is_available() else "cpu"
            logger.info(f"[PunctuationRestorer] Используется устройство: {device}")

            # Загружаем pipeline для token-classification
            self._pipeline = pipeline(
                "token-classification",
                model=model_name,
                aggregation_strategy="simple",
                device=device,
            )

            # Устанавливаем флаг успешной загрузки
            PunctuationRestorer._model_loaded = True
            PunctuationRestorer._loaded_model_path = model_name

            logger.info(
                f"[PunctuationRestorer] HuggingFace модель успешно загружена: {model_name}"
            )
            return True

        except Exception as e:
            logger.error(
                f"[PunctuationRestorer] Ошибка загрузки HuggingFace модели: {e}",
                exc_info=True,
            )
            self._use_simple_rules = True
            return True

    def restore(self, text: str) -> str:
        """
        Добавляет пунктуацию и заглавные буквы к тексту.

        Args:
            text: Текст без пунктуации (результат распознавания Vosk)

        Returns:
            Текст с пунктуацией и правильным регистром.
        """
        if not text or not text.strip():
            logger.debug(f"[PunctuationRestorer] Пустой текст, пропускаем")
            return text

        logger.info(
            f"[PunctuationRestorer] restore() вызван для: '{text[:50]}...' (len={len(text)})"
        )

        if not self._ensure_loaded():
            logger.error("[PunctuationRestorer] Не удалось загрузить модель")
            return text

        try:
            if self._use_simple_rules:
                logger.info("[PunctuationRestorer] Применяем простые правила")
                result = self._apply_simple_rules(text)
            elif self._predictor is not None:
                logger.info("[PunctuationRestorer] Применяем recasepunc модель")
                result = self._apply_recasepunc(text)
            elif self._pipeline is not None:
                logger.info("[PunctuationRestorer] Применяем HuggingFace модель")
                result = self._apply_model_punctuation(text)
            else:
                logger.warning(
                    "[PunctuationRestorer] Нет загруженной модели, используем простые правила"
                )
                result = self._apply_simple_rules(text)

            logger.info(f"[PunctuationRestorer] Результат: '{result[:50]}...'")
            return result

        except Exception as e:
            logger.error(
                f"[PunctuationRestorer] Ошибка при восстановлении: {e}", exc_info=True
            )
            return self._apply_simple_rules(text)

    def _apply_recasepunc(self, text: str) -> str:
        """
        Применяет модель recasepunc для восстановления пунктуации.

        Args:
            text: Исходный текст без пунктуации

        Returns:
            Текст с пунктуацией и правильным регистром
        """
        if not self._predictor:
            return text

        try:
            # Токенизируем текст
            tokens = list(enumerate(self._predictor.tokenize(text)))

            # Получаем предсказания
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
            logger.error(f"[PunctuationRestorer] Ошибка recasepunc: {e}", exc_info=True)
            return self._apply_simple_rules(text)

    def _apply_model_punctuation(self, text: str) -> str:
        """
        Применяет модель для восстановления пунктуации.

        Args:
            text: Исходный текст

        Returns:
            Текст с пунктуацией
        """
        if not self._pipeline:
            return text

        # Получаем предсказания от модели
        predictions = self._pipeline(text.lower())

        # Обрабатываем результаты
        result_words = []
        current_pos = 0
        words = text.lower().split()

        for word in words:
            # Ищем соответствующее предсказание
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

        # Собираем текст и применяем капитализацию
        result = " ".join(result_words)
        result = self._capitalize_sentences(result)

        return result

    def _apply_simple_rules(self, text: str) -> str:
        """
        Применяет простые правила для базовой пунктуации.

        Правила:
        - Капитализация первой буквы
        - Точка в конце, если нет другого знака
        - Основная капитализация после точек

        Args:
            text: Исходный текст

        Returns:
            Текст с базовой пунктуацией
        """
        if not text:
            return text

        # Убираем лишние пробелы
        text = " ".join(text.split())

        # Капитализируем первую букву
        if text:
            text = text[0].upper() + text[1:]

        # Добавляем точку в конце, если нет знака препинания
        if text and text[-1] not in ".!?;:":
            text += "."

        # Капитализируем после точек
        text = self._capitalize_sentences(text)

        return text

    def _capitalize_sentences(self, text: str) -> str:
        """Капитализирует первую букву после знаков препинания."""
        # Паттерн для поиска буквы после знака препинания и пробела
        pattern = r"([.!?]\s+)([а-яa-z])"

        def capitalize_match(match):
            return match.group(1) + match.group(2).upper()

        result = re.sub(pattern, capitalize_match, text)

        # Капитализируем первую букву
        if result:
            result = result[0].upper() + result[1:]

        return result

    def restore_batch(self, texts: List[str]) -> List[str]:
        """Восстанавливает пунктуацию для списка текстов."""
        return [self.restore(text) for text in texts]

    @property
    def is_loaded(self) -> bool:
        """Проверяет, загружена ли модель."""
        return self._pipeline is not None or self._use_simple_rules

    @property
    def uses_model(self) -> bool:
        """Возвращает True, если используется ML модель (не простые правила)."""
        return self._pipeline is not None and not self._use_simple_rules

    def unload(self) -> None:
        """Выгружает модель из памяти."""
        if self._pipeline is not None:
            del self._pipeline
            self._pipeline = None
            logger.info(f"Модель пунктуации выгружена")

            # Очищаем кэш
            cache_key = self.model_path or self.language
            if cache_key in self._instances:
                del self._instances[cache_key]

    @staticmethod
    def is_model_valid(model_path: str) -> tuple:
        """
        Проверяет валидность пути к модели.

        Returns:
            tuple: (is_valid: bool, error_message: str)
        """
        if not model_path:
            return True, "Будет использована модель по умолчанию"

        if not os.path.exists(model_path):
            return False, f"Директория не существует: {model_path}"

        if not os.path.isdir(model_path):
            return False, f"Путь не является директорией: {model_path}"

        # Проверяем наличие файлов модели transformers
        required_files = ["config.json"]
        has_required = any(
            os.path.exists(os.path.join(model_path, f)) for f in required_files
        )

        if not has_required:
            return False, "Не найдены файлы модели (config.json)"

        return True, "Модель валидна"

    @staticmethod
    def _detect_language_from_path(model_path: str) -> str:
        """Определяет язык модели по имени директории."""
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
        """Возвращает информацию о доступных моделях."""
        return [
            {
                "language": "ru",
                "name": "Kegro/punctuation-restoration-ru",
                "source": "HuggingFace Hub",
                "description": "Русский язык (автозагрузка)",
            },
            {
                "language": "en",
                "name": "oliverguhr/fullstop-punctuation-multilingual-base",
                "source": "HuggingFace Hub",
                "description": "Многоязычная модель (автозагрузка)",
            },
            {
                "language": "multilingual",
                "name": "oliverguhr/fullstop-punctuation-multilingual-base",
                "source": "HuggingFace Hub",
                "description": "Поддержка нескольких языков",
            },
        ]


# Вспомогательная функция
def restore_punctuation(text: str, language: str = "ru") -> str:
    """
    Удобная функция для восстановления пунктуации.

    Args:
        text: Текст без пунктуации
        language: Код языка (ru, en, de)

    Returns:
        Текст с пунктуацией
    """
    restorer = PunctuationRestorer(language=language)
    return restorer.restore(text)
