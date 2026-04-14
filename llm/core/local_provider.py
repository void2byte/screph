"""
Локальный провайдер для генерации параметров CV.

Поддерживает локальные LLM через OpenAI-совместимый API:
- Ollama
- LM Studio
- llama.cpp server
- vLLM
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


class LocalProvider(BaseLLMProvider):
    """
    Провайдер для локальных LLM через OpenAI-совместимый API.

    Поддерживает:
    - Ollama (по умолчанию http://localhost:11434/v1)
    - LM Studio (http://localhost:1234/v1)
    - llama.cpp server
    - vLLM

    Для vision используйте модели типа LLaVA, bakllava и т.д.
    """

    provider_name = "Local"

    # Популярные локальные модели с vision
    VISION_MODELS = [
        "llava",
        "bakllava",
        "llava-llama3",
        "moondream",
        "minicpm-v",
    ]

    def __init__(self, config: LLMConfig):
        super().__init__(config)
        self._client = None

        # Устанавливаем base_url по умолчанию для Ollama
        if not config.base_url:
            config.base_url = "http://localhost:11434/v1"

        # Модель по умолчанию для локального использования
        if config.model.startswith("gpt") or config.model.startswith("claude"):
            config.model = "llava"

        # Для локальных моделей API ключ не обязателен
        if not config.api_key:
            config.api_key = "local"  # Placeholder

    def _get_client(self):
        """Lazy initialization клиента OpenAI (совместимого)."""
        if self._client is None:
            try:
                from openai import AsyncOpenAI

                self._client = AsyncOpenAI(
                    api_key=self.config.api_key,
                    base_url=self.config.base_url,
                )
                self._initialized = True
            except ImportError:
                raise LLMProviderError(
                    "OpenAI library not installed. Run: pip install openai"
                )
        return self._client

    def is_available(self) -> bool:
        """Проверяет доступность локального сервера."""
        try:
            import httpx
        except ImportError:
            logger.warning("Local LLM availability check skipped: httpx is not installed")
            return False

        base_url = self.config.base_url or "http://localhost:11434/v1"
        check_url = base_url.replace("/v1", "")

        try:
            response = httpx.get(f"{check_url}/", timeout=2.0)
            ok = response.status_code in (200, 404)
            if not ok:
                logger.warning(
                    f"Local LLM not available: server responded with "
                    f"status={response.status_code} at {check_url}/"
                )
            return ok
        except httpx.RequestError as e:
            logger.warning(
                f"Local LLM not available: HTTP error when checking {check_url}/: {e}"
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
        Генерирует параметры через локальный LLM.

        Args:
            image: Изображение в формате BGR
            algorithm: Название алгоритма
            analysis: Результат анализа изображения
            heuristic_result: Результат эвристики для улучшения

        Returns:
            HeuristicResult с параметрами от локальной модели
        """
        import asyncio

        client = self._get_client()
        logger.info(
            f"Local suggest_algorithm request: model={self.config.model}, "
            f"base_url={self.config.base_url}, "
            f"temperature={self.config.temperature}"
        )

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
        user_prompt = build_user_prompt(algorithm, analysis_dict, heuristic_dict)

        # Формирование сообщений
        has_image = image is not None
        if has_image:
            image_b64 = self._encode_image_base64(image)
            messages = [
                {
                    "role": "system",
                    "content": self._merge_custom_prompt(get_system_prompt()),
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                        },
                        {"type": "text", "text": user_prompt},
                    ],
                },
            ]
        else:
            messages = [
                {
                    "role": "system",
                    "content": self._merge_custom_prompt(get_system_prompt()),
                },
                {"role": "user", "content": user_prompt},
            ]

        try:
            request_kwargs = {
                "model": self.config.model,
                "messages": messages,
                **self._build_generation_kwargs(),
            }
            response = await client.chat.completions.create(**request_kwargs)

            response_text = response.choices[0].message.content
            logger.debug(f"Local LLM response: {response_text[:500]}")

            return self._parse_llm_response(response_text, algorithm)

        except asyncio.CancelledError:
            raise LLMConnectionError("Request cancelled by user")
        except Exception as e:
            logger.error(f"Local LLM API error: {e}")
            raise LLMConnectionError(f"Local LLM API error: {e}")

    async def suggest_algorithm(
        self,
        image: np.ndarray,
        analysis: ImageAnalysis,
        available_algorithms: List[str],
        user_goal: Optional[str] = None,
    ) -> AlgorithmSuggestion:
        """
        Рекомендует оптимальный алгоритм через локальный LLM.

        Args:
            image: Изображение в формате BGR
            analysis: Результат анализа изображения
            available_algorithms: Список доступных алгоритмов
            user_goal: Цель пользователя (опционально)

        Returns:
            AlgorithmSuggestion с рекомендацией от локальной модели
        """
        import asyncio

        client = self._get_client()

        # Подготовка данных
        analysis_dict = analysis.to_dict()

        # Формирование промпта
        user_prompt = build_algorithm_selection_prompt(analysis_dict, user_goal)

        # Формирование сообщений
        has_image = image is not None
        if has_image:
            image_b64 = self._encode_image_base64(image)
            messages = [
                {
                    "role": "system",
                    "content": self._merge_custom_prompt(get_algorithm_selector_prompt()),
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                        },
                        {"type": "text", "text": user_prompt},
                    ],
                },
            ]
        else:
            messages = [
                {
                    "role": "system",
                    "content": self._merge_custom_prompt(get_algorithm_selector_prompt()),
                },
                {"role": "user", "content": user_prompt},
            ]

        try:
            request_kwargs = {
                "model": self.config.model,
                "messages": messages,
                **self._build_generation_kwargs(),
            }
            response = await client.chat.completions.create(**request_kwargs)

            response_text = response.choices[0].message.content
            logger.info(
                f"Local suggest_algorithm success: model={self.config.model}, "
                f"response_chars={len(response_text)}"
            )
            logger.debug(f"Local LLM algorithm response: {response_text[:500]}")

            return self._parse_algorithm_response(response_text, available_algorithms)

        except asyncio.CancelledError:
            logger.warning("Local suggest_algorithm cancelled by user")
            raise LLMConnectionError("Request cancelled by user")
        except Exception as e:
            logger.error(
                f"Local suggest_algorithm error: model={self.config.model}, error={e}"
            )
            raise LLMConnectionError(f"Local LLM API error: {e}")

    async def generate_text(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> str:
        """
        Генерирует текст через локальный API.
        """
        import asyncio

        client = self._get_client()

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        try:
            request_kwargs = {
                "model": self.config.model,
                "messages": messages,
                **self._build_generation_kwargs(
                    max_tokens=max_tokens,
                    temperature=temperature,
                ),
            }
            response = await client.chat.completions.create(**request_kwargs)

            response_text = response.choices[0].message.content
            logger.info(
                f"Local generate_text success: model={self.config.model}, "
                f"response_chars={len(response_text)}"
            )
            return response_text

        except asyncio.CancelledError:
            raise LLMConnectionError("Request cancelled by user")
        except Exception as e:
            logger.error(f"Local generate_text error: {e}")
            raise LLMConnectionError(f"Local LLM API error: {e}")

    async def _call_llm_combined(
        self, system_prompt: str, user_prompt: str, image_b64: Optional[str] = None
    ) -> str:
        """
        Выполняет объединённый запрос к локальному LLM.

        Returns:
            Текстовый ответ от LLM
        """
        import asyncio

        client = self._get_client()

        # Формирование сообщений
        if image_b64:
            user_content = [
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                },
                {"type": "text", "text": user_prompt},
            ]
        else:
            user_content = user_prompt

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]

        try:
            request_kwargs = {
                "model": self.config.model,
                "messages": messages,
                **self._build_generation_kwargs(),
            }
            response = await client.chat.completions.create(**request_kwargs)

            response_text = response.choices[0].message.content
            logger.info(
                f"Local combined request success: model={self.config.model}, "
                f"response_chars={len(response_text)}"
            )

            return response_text

        except asyncio.CancelledError:
            logger.warning("Local combined request cancelled by user")
            raise LLMConnectionError("Request cancelled by user")
        except Exception as e:
            logger.error(f"Local combined request error: {e}")
            raise LLMConnectionError(f"Local LLM API error: {e}")
