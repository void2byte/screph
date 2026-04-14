"""
Anthropic провайдер для генерации параметров CV.

Поддерживает Claude 3.5 Sonnet и другие модели с vision.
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


class AnthropicProvider(BaseLLMProvider):
    """
    Провайдер для Anthropic Claude 3.5.

    Требует установки: pip install anthropic
    """

    provider_name = "Anthropic"

    def __init__(self, config: LLMConfig):
        super().__init__(config)
        self._client = None

        # Устанавливаем модель по умолчанию для Anthropic
        if config.model.startswith("gpt"):
            config.model = "claude-3-5-sonnet-20241022"

    def _get_client(self):
        """Lazy initialization клиента Anthropic."""
        if self._client is None:
            try:
                from anthropic import AsyncAnthropic

                kwargs = {}
                if self.config.api_key:
                    kwargs["api_key"] = self.config.api_key
                if self.config.base_url:
                    kwargs["base_url"] = self.config.base_url

                self._client = AsyncAnthropic(**kwargs)
                self._initialized = True
            except ImportError:
                raise LLMProviderError(
                    "Anthropic library not installed. Run: pip install anthropic"
                )
        return self._client

    def is_available(self) -> bool:
        """Проверяет доступность провайдера."""
        try:
            import anthropic  # noqa: F401

            if not self.config.api_key:
                try:
                    from secrets_config import get_secret

                    api_key = get_secret("ANTHROPIC_API_KEY")
                    if api_key:
                        self.config.api_key = api_key
                        return True
                except ImportError:
                    logger.warning(
                        "Anthropic provider: secrets_config not available for API key lookup"
                    )

                import os

                api_key = os.getenv("ANTHROPIC_API_KEY")
                if api_key:
                    self.config.api_key = api_key
                    return True

                logger.warning(
                    "Anthropic provider not available: API key is missing "
                    "(config.llm.api_key and ANTHROPIC_API_KEY not set)"
                )
                return False

            return True
        except ImportError:
            logger.warning(
                "Anthropic provider not available: anthropic library is not installed"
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
        Генерирует параметры через Anthropic API.

        Args:
            image: Изображение в формате BGR
            algorithm: Название алгоритма
            analysis: Результат анализа изображения
            heuristic_result: Результат эвристики для улучшения

        Returns:
            HeuristicResult с параметрами от Claude
        """
        import asyncio

        client = self._get_client()
        logger.info(
            f"Anthropic suggest_algorithm request: model={self.config.model}, "
            f"temperature={self.config.temperature}"
        )

        # Подготовка данных
        has_image = image is not None
        image_b64 = self._encode_image_base64(image) if has_image else None
        analysis_dict = analysis.to_dict()
        heuristic_dict = None
        if heuristic_result:
            heuristic_dict = {
                "params": heuristic_result.params,
                "confidence": heuristic_result.confidence,
                "explanation": heuristic_result.explanation,
            }

        # Формирование промпта
        user_prompt = build_user_prompt(algorithm, analysis_dict, heuristic_dict)

        # Формирование сообщений для Claude
        messages = [
            {
                "role": "user",
                "content": (
                    [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/jpeg",
                                "data": image_b64,
                            },
                        },
                        {"type": "text", "text": user_prompt},
                    ]
                    if image_b64
                    else [{"type": "text", "text": user_prompt}]
                ),
            }
        ]

        try:
            request_kwargs = {
                "model": self.config.model,
                "system": self._merge_custom_prompt(get_system_prompt()),
                "messages": messages,
                **self._build_generation_kwargs(),
            }
            response = await client.messages.create(**request_kwargs)

            response_text = response.content[0].text
            logger.debug(f"Anthropic response: {response_text[:500]}")

            return self._parse_llm_response(response_text, algorithm)

        except asyncio.CancelledError:
            raise LLMConnectionError("Request cancelled by user")
        except Exception as e:
            logger.error(f"Anthropic API error: {e}")
            raise LLMConnectionError(f"Anthropic API error: {e}")

    async def suggest_algorithm(
        self,
        image: np.ndarray,
        analysis: ImageAnalysis,
        available_algorithms: List[str],
        user_goal: Optional[str] = None,
    ) -> AlgorithmSuggestion:
        """
        Рекомендует оптимальный алгоритм через Anthropic API.

        Args:
            image: Изображение в формате BGR
            analysis: Результат анализа изображения
            available_algorithms: Список доступных алгоритмов
            user_goal: Цель пользователя (опционально)

        Returns:
            AlgorithmSuggestion с рекомендацией от Claude
        """
        import asyncio

        client = self._get_client()

        # Подготовка данных
        has_image = image is not None
        image_b64 = self._encode_image_base64(image) if has_image else None
        analysis_dict = analysis.to_dict()

        # Формирование промпта
        user_prompt = build_algorithm_selection_prompt(analysis_dict, user_goal)

        # Формирование сообщений для Claude
        messages = [
            {
                "role": "user",
                "content": (
                    [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/jpeg",
                                "data": image_b64,
                            },
                        },
                        {"type": "text", "text": user_prompt},
                    ]
                    if image_b64
                    else [{"type": "text", "text": user_prompt}]
                ),
            }
        ]

        try:
            request_kwargs = {
                "model": self.config.model,
                "system": self._merge_custom_prompt(get_algorithm_selector_prompt()),
                "messages": messages,
                **self._build_generation_kwargs(),
            }
            response = await client.messages.create(**request_kwargs)

            response_text = response.content[0].text
            logger.info(
                f"Anthropic suggest_algorithm success: model={self.config.model}, "
                f"response_chars={len(response_text)}"
            )
            logger.debug(f"Anthropic algorithm response: {response_text[:500]}")

            return self._parse_algorithm_response(response_text, available_algorithms)

        except asyncio.CancelledError:
            logger.warning("Anthropic suggest_algorithm cancelled by user")
            raise LLMConnectionError("Request cancelled by user")
        except Exception as e:
            logger.error(
                f"Anthropic suggest_algorithm error: model={self.config.model}, error={e}"
            )
            raise LLMConnectionError(f"Anthropic API error: {e}")

    async def generate_text(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> str:
        """
        Генерирует текст через Anthropic API.
        """
        import asyncio

        client = self._get_client()

        messages = [
            {"role": "user", "content": [{"type": "text", "text": user_prompt}]}
        ]

        try:
            request_kwargs = {
                "model": self.config.model,
                "system": system_prompt,
                "messages": messages,
                **self._build_generation_kwargs(
                    max_tokens=max_tokens,
                    temperature=temperature,
                ),
            }
            response = await client.messages.create(**request_kwargs)

            response_text = response.content[0].text
            logger.info(
                f"Anthropic generate_text success: model={self.config.model}, "
                f"response_chars={len(response_text)}"
            )

            return response_text

        except asyncio.CancelledError:
            raise LLMConnectionError("Request cancelled by user")
        except Exception as e:
            logger.error(f"Anthropic generate_text error: {e}")
            raise LLMConnectionError(f"Anthropic API error: {e}")

    async def _call_llm_combined(
        self, system_prompt: str, user_prompt: str, image_b64: Optional[str] = None
    ) -> str:
        """
        Выполняет объединённый запрос к Anthropic.

        Returns:
            Текстовый ответ от LLM
        """
        import asyncio

        client = self._get_client()

        # Формирование контента сообщения
        if image_b64:
            user_content = [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": image_b64,
                    },
                },
                {"type": "text", "text": user_prompt},
            ]
        else:
            user_content = [{"type": "text", "text": user_prompt}]

        messages = [{"role": "user", "content": user_content}]

        try:
            request_kwargs = {
                "model": self.config.model,
                "system": system_prompt,
                "messages": messages,
                **self._build_generation_kwargs(),
            }
            response = await client.messages.create(**request_kwargs)

            response_text = response.content[0].text
            logger.info(
                f"Anthropic combined request success: model={self.config.model}, "
                f"response_chars={len(response_text)}"
            )

            return response_text

        except asyncio.CancelledError:
            logger.warning("Anthropic combined request cancelled by user")
            raise LLMConnectionError("Request cancelled by user")
        except Exception as e:
            logger.error(f"Anthropic combined request error: {e}")
            raise LLMConnectionError(f"Anthropic API error: {e}")

