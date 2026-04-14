"""
Google Gemini провайдер для генерации параметров CV.

Поддерживает Gemini Pro Vision и Gemini 1.5 модели.
"""

import logging
from typing import List, Optional

import numpy as np

from .base_provider import (
    BaseLLMProvider,
    LLMConfig,
    LLMConnectionError,
    LLMProviderError,
)
from .prompts import get_system_prompt, build_user_prompt
from .prompts.algorithm_selector import (
    get_algorithm_selector_prompt,
    build_algorithm_selection_prompt,
)
from vision.auto_tune.base import HeuristicResult, ImageAnalysis, AlgorithmSuggestion

logger = logging.getLogger(__name__)


class GeminiProvider(BaseLLMProvider):
    """
    Провайдер для Google Gemini API.

    Требует установки: pip install google-generativeai
    """

    provider_name = "Gemini"

    def __init__(self, config: LLMConfig):
        super().__init__(config)
        self._client = None
        self._model = None

    def _get_client(self):
        """Lazy initialization клиента Gemini."""
        if self._client is None:
            try:
                import google.generativeai as genai

                if not self.config.api_key:
                    raise LLMProviderError("Gemini API key not provided")

                genai.configure(api_key=self.config.api_key)

                # Выбираем модель
                model_name = self.config.model or "gemini-1.5-flash"
                self._model = genai.GenerativeModel(model_name)
                self._client = genai
                self._initialized = True

            except ImportError:
                raise LLMProviderError(
                    "Google Generative AI library not installed. Run: pip install google-generativeai"
                )
        return self._client

    def is_available(self) -> bool:
        """Проверяет доступность провайдера."""
        try:
            import google.generativeai  # noqa: F401

            if not self.config.api_key:
                try:
                    from secrets_config import get_secret

                    api_key = get_secret("GEMINI_API_KEY")
                    if api_key:
                        self.config.api_key = api_key
                        return True
                except ImportError:
                    logger.warning(
                        "Gemini provider: secrets_config not available for API key lookup"
                    )

                import os

                api_key = os.getenv("GEMINI_API_KEY")
                if api_key:
                    self.config.api_key = api_key
                    return True

                logger.warning(
                    "Gemini provider not available: API key is missing "
                    "(config.llm.api_key and GEMINI_API_KEY not set)"
                )
                return False

            return True
        except ImportError:
            logger.warning(
                "Gemini provider not available: google-generativeai library is not installed"
            )
            return False

    async def suggest_params(
        self,
        image: np.ndarray,
        algorithm: str,
        analysis: ImageAnalysis,
        heuristic_result: Optional[HeuristicResult] = None,
    ) -> HeuristicResult:
        """
        Генерирует параметры через Gemini API.

        Args:
            image: Изображение в формате BGR
            algorithm: Название алгоритма
            analysis: Результат анализа изображения
            heuristic_result: Результат эвристики для улучшения

        Returns:
            HeuristicResult с параметрами от Gemini
        """
        import asyncio
        from PIL import Image
        import io
        import cv2

        self._get_client()
        logger.info(
            f"Gemini suggest_params request: model={self.config.model}, "
            f"temperature={self.config.temperature}"
        )

        has_image = image is not None
        send_image = has_image
        pil_image = None
        if send_image:
            rgb_image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
            pil_image = Image.fromarray(rgb_image)

        # Подготовка данных
        analysis_dict = analysis.to_dict()
        heuristic_dict = None
        if heuristic_result:
            heuristic_dict = {
                "params": heuristic_result.params,
                "confidence": heuristic_result.confidence,
                "explanation": heuristic_result.explanation,
            }

        # Формирование промпта
        system_prompt = self._merge_custom_prompt(get_system_prompt())
        user_prompt = build_user_prompt(algorithm, analysis_dict, heuristic_dict)
        full_prompt = f"{system_prompt}\n\n{user_prompt}"

        try:
            # Gemini API call (sync, будем использовать loop)
            loop = asyncio.get_event_loop()
            response = await loop.run_in_executor(
                None,
                lambda: self._model.generate_content(
                    [full_prompt, pil_image] if pil_image is not None else [full_prompt],
                    generation_config=self._build_generation_kwargs(
                        token_key="max_output_tokens"
                    ),
                ),
            )

            response_text = response.text
            logger.info(
                f"Gemini suggest_params success: model={self.config.model}, "
                f"response_chars={len(response_text)}"
            )
            logger.debug(f"Gemini response: {response_text[:500]}")

            return self._parse_llm_response(response_text, algorithm)

        except asyncio.CancelledError:
            logger.warning("Gemini suggest_params cancelled by user")
            raise LLMConnectionError("Request cancelled by user")
        except Exception as e:
            logger.error(
                f"Gemini suggest_params error: model={self.config.model}, error={e}"
            )
            raise LLMConnectionError(f"Gemini API error: {e}")

    async def suggest_algorithm(
        self,
        image: np.ndarray,
        analysis: ImageAnalysis,
        available_algorithms: List[str],
        user_goal: Optional[str] = None,
    ) -> AlgorithmSuggestion:
        """
        Рекомендует оптимальный алгоритм через Gemini API.

        Args:
            image: Изображение в формате BGR
            analysis: Результат анализа изображения
            available_algorithms: Список доступных алгоритмов
            user_goal: Цель пользователя (опционально)

        Returns:
            AlgorithmSuggestion с рекомендацией от Gemini
        """
        import asyncio
        from PIL import Image
        import cv2

        self._get_client()
        logger.info(
            f"Gemini suggest_algorithm request: model={self.config.model}, "
            f"temperature={self.config.temperature}"
        )

        has_image = image is not None
        send_image = has_image
        pil_image = None
        if send_image:
            rgb_image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
            pil_image = Image.fromarray(rgb_image)

        # Подготовка данных
        analysis_dict = analysis.to_dict()

        # Формирование промпта
        system_prompt = self._merge_custom_prompt(get_algorithm_selector_prompt())
        user_prompt = build_algorithm_selection_prompt(analysis_dict, user_goal)
        full_prompt = f"{system_prompt}\n\n{user_prompt}"

        try:
            loop = asyncio.get_event_loop()
            response = await loop.run_in_executor(
                None,
                lambda: self._model.generate_content(
                    [full_prompt, pil_image] if pil_image is not None else [full_prompt],
                    generation_config=self._build_generation_kwargs(
                        token_key="max_output_tokens"
                    ),
                ),
            )

            response_text = response.text
            logger.info(
                f"Gemini suggest_algorithm success: model={self.config.model}, "
                f"response_chars={len(response_text)}"
            )
            logger.debug(f"Gemini algorithm response: {response_text[:500]}")

            return self._parse_algorithm_response(response_text, available_algorithms)

        except asyncio.CancelledError:
            logger.warning("Gemini suggest_algorithm cancelled by user")
            raise LLMConnectionError("Request cancelled by user")
        except Exception as e:
            logger.error(
                f"Gemini suggest_algorithm error: model={self.config.model}, error={e}"
            )
            raise LLMConnectionError(f"Gemini API error: {e}")

    async def generate_text(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> str:
        """
        Генерирует текст через Gemini API.
        """
        import asyncio

        self._get_client()

        full_prompt = f"{system_prompt}\n\n{user_prompt}"

        try:
            loop = asyncio.get_event_loop()
            response = await loop.run_in_executor(
                None,
                lambda: self._model.generate_content(
                    [full_prompt],
                    generation_config=self._build_generation_kwargs(
                        max_tokens=max_tokens,
                        temperature=temperature,
                        token_key="max_output_tokens",
                    ),
                ),
            )

            response_text = response.text
            logger.info(
                f"Gemini generate_text success: model={self.config.model}, "
                f"response_chars={len(response_text)}"
            )
            return response_text

        except asyncio.CancelledError:
            raise LLMConnectionError("Request cancelled by user")
        except Exception as e:
            logger.error(f"Gemini generate_text error: {e}")
            raise LLMConnectionError(f"Gemini API error: {e}")

    async def _call_llm_combined(
        self, system_prompt: str, user_prompt: str, image_b64: Optional[str] = None
    ) -> str:
        """
        Выполняет объединённый запрос к Gemini.

        Returns:
            Текстовый ответ от LLM
        """
        import asyncio
        from PIL import Image
        import cv2
        import base64
        import io

        self._get_client()

        # Объединяем промпты
        full_prompt = f"{system_prompt}\n\n{user_prompt}"

        # Подготавливаем контент
        content = [full_prompt]

        if image_b64:
            # Декодируем base64 в PIL Image
            image_data = base64.b64decode(image_b64)
            pil_image = Image.open(io.BytesIO(image_data))
            content.append(pil_image)

        try:
            loop = asyncio.get_event_loop()
            response = await loop.run_in_executor(
                None,
                lambda: self._model.generate_content(
                    content,
                    generation_config=self._build_generation_kwargs(
                        token_key="max_output_tokens"
                    ),
                ),
            )

            response_text = response.text
            logger.info(
                f"Gemini combined request success: model={self.config.model}, "
                f"response_chars={len(response_text)}"
            )

            return response_text

        except asyncio.CancelledError:
            logger.warning("Gemini combined request cancelled by user")
            raise LLMConnectionError("Request cancelled by user")
        except Exception as e:
            logger.error(f"Gemini combined request error: {e}")
            raise LLMConnectionError(f"Gemini API error: {e}")
