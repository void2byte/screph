"""
Базовый класс для LLM провайдеров.

Определяет интерфейс для всех LLM провайдеров, используемых
для генерации параметров CV-алгоритмов.
"""

import asyncio
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import numpy as np

from vision.auto_tune.base import HeuristicResult, ImageAnalysis, AlgorithmSuggestion

logger = logging.getLogger(__name__)


class LLMProviderError(Exception):
    """Базовое исключение для ошибок LLM провайдеров."""

    pass


class LLMConnectionError(LLMProviderError):
    """Ошибка подключения к LLM API."""

    pass


class LLMResponseError(LLMProviderError):
    """Ошибка в ответе LLM (невалидный JSON, неожиданный формат)."""

    pass


@dataclass
class LLMConfig:
    """Конфигурация LLM провайдера."""

    api_key: Optional[str] = None
    model: str = "gpt-4o"
    base_url: Optional[str] = None
    max_tokens: Optional[int] = None
    temperature: float = 0.3
    retry_count: int = 0  # По умолчанию без повторных попыток
    custom_prompt: Optional[str] = None


class BaseLLMProvider(ABC):
    """
    Абстрактный базовый класс для LLM провайдеров.

    Наследники должны реализовать методы:
    - suggest_params: генерация параметров для CV-алгоритма
    - suggest_algorithm: рекомендация оптимального алгоритма
    - is_available: проверка доступности провайдера
    """

    def __init__(self, config: LLMConfig):
        self.config = config
        self._initialized = False

    def _build_generation_kwargs(
        self,
        *,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        token_key: str = "max_tokens",
    ) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {}
        resolved_max_tokens = (
            self.config.max_tokens if max_tokens is None else max_tokens
        )
        if resolved_max_tokens is not None:
            kwargs[token_key] = int(resolved_max_tokens)

        resolved_temperature = (
            self.config.temperature if temperature is None else temperature
        )
        if resolved_temperature is not None:
            kwargs["temperature"] = float(resolved_temperature)
        return kwargs

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Имя провайдера для логирования."""
        pass

    @abstractmethod
    async def suggest_params(
        self,
        image: np.ndarray,
        algorithm: str,
        analysis: ImageAnalysis,
        heuristic_result: Optional[HeuristicResult] = None,
    ) -> HeuristicResult:
        """
        Генерирует параметры CV-алгоритма на основе анализа изображения.

        Args:
            image: Изображение в формате BGR (numpy array)
            algorithm: Название алгоритма (e.g., "Edges", "Color")
            analysis: Результат предварительного анализа изображения
            heuristic_result: Результат эвристики (для режима LLM_ASSISTED)

        Returns:
            HeuristicResult с параметрами от LLM

        Raises:
            LLMProviderError: При ошибке запроса к LLM
        """
        pass

    @abstractmethod
    async def suggest_algorithm(
        self,
        image: np.ndarray,
        analysis: ImageAnalysis,
        available_algorithms: List[str],
        user_goal: Optional[str] = None,
    ) -> AlgorithmSuggestion:
        """
        Рекомендует оптимальный CV-алгоритм на основе анализа изображения.

        Args:
            image: Изображение в формате BGR (numpy array)
            analysis: Результат анализа изображения
            available_algorithms: Список доступных алгоритмов
            user_goal: Опциональное описание цели пользователя

        Returns:
            AlgorithmSuggestion с рекомендованным алгоритмом

        Raises:
            LLMProviderError: При ошибке запроса к LLM
        """
        pass

    @abstractmethod
    async def generate_text(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> str:
        """
        Генерирует текст на основе промптов.

        Args:
            system_prompt: Системный промпт
            user_prompt: Пользовательский промпт
            max_tokens: Максимальное количество токенов (опционально)
            temperature: Температура генерации (опционально)

        Returns:
            Сгенерированный текст
        """
        pass

    def generate_text_sync(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> str:
        """
        Синхронная обёртка над generate_text.
        """
        return self._run_sync(
            self.generate_text(system_prompt, user_prompt, max_tokens, temperature)
        )

    @abstractmethod
    def is_available(self) -> bool:
        """
        Проверяет доступность провайдера.

        Returns:
            True если провайдер готов к использованию
        """
        pass

    def suggest_params_sync(
        self,
        image: np.ndarray,
        algorithm: str,
        analysis: ImageAnalysis,
        heuristic_result: Optional[HeuristicResult] = None,
    ) -> HeuristicResult:
        """
        Синхронная обёртка над suggest_params.

        Используется для интеграции с синхронным кодом UI.
        """
        return self._run_sync(
            self.suggest_params(image, algorithm, analysis, heuristic_result)
        )

    def suggest_algorithm_sync(
        self,
        image: np.ndarray,
        analysis: ImageAnalysis,
        available_algorithms: List[str],
        user_goal: Optional[str] = None,
    ) -> AlgorithmSuggestion:
        """
        Синхронная обёртка над suggest_algorithm.

        Используется для интеграции с синхронным кодом UI.
        """
        return self._run_sync(
            self.suggest_algorithm(image, analysis, available_algorithms, user_goal)
        )

    async def suggest_algorithm_with_params(
        self,
        image: np.ndarray,
        analysis: ImageAnalysis,
        available_algorithms: List[str],
        user_goal: Optional[str] = None,
    ) -> tuple:
        """
        Объединённый запрос: выбор алгоритма И параметры в одном LLM-вызове.

        Args:
            image: Изображение в формате BGR (numpy array)
            analysis: Результат анализа изображения
            available_algorithms: Список доступных алгоритмов
            user_goal: Опциональное описание цели пользователя

        Returns:
            Tuple[AlgorithmSuggestion, HeuristicResult]
        """
        from .prompts.combined_selector import (
            get_combined_system_prompt,
            build_combined_prompt,
            parse_combined_response,
        )

        # Кодируем изображение
        has_image = image is not None
        image_b64 = self._encode_image_base64(image) if has_image else None

        # Строим промпт
        system_prompt = self._merge_custom_prompt(get_combined_system_prompt())
        user_prompt = build_combined_prompt(analysis.to_dict(), user_goal)

        # Выполняем запрос к LLM (используем реализацию подкласса)
        response_text = await self._call_llm_combined(
            system_prompt, user_prompt, image_b64
        )

        # Парсим объединённый ответ
        try:
            parsed = parse_combined_response(response_text)
        except Exception as e:
            logger.error(f"Failed to parse combined response: {e}")
            raise LLMResponseError(f"Invalid combined response: {e}")

        # Валидируем алгоритм
        algorithm = parsed["algorithm"]
        if algorithm not in available_algorithms:
            for algo in available_algorithms:
                if (
                    algo.lower() in algorithm.lower()
                    or algorithm.lower() in algo.lower()
                ):
                    algorithm = algo
                    break
            else:
                raise LLMResponseError(
                    f"Unknown algorithm in combined response: {algorithm}"
                )

        # Создаём AlgorithmSuggestion
        algo_suggestion = AlgorithmSuggestion(
            algorithm=algorithm,
            confidence=parsed["confidence"],
            reasoning=f"[{self.provider_name}] {parsed['reasoning']}",
            alternatives=parsed.get("alternatives", []),
            warnings=[],
        )

        # Создаём HeuristicResult для параметров
        params_result = HeuristicResult(
            params=parsed["params"],
            confidence=parsed["confidence"],
            explanation=f"[{self.provider_name}] {parsed['reasoning']}",
            alternatives=[],
            warnings=[],
        )

        return algo_suggestion, params_result

    def suggest_algorithm_with_params_sync(
        self,
        image: np.ndarray,
        analysis: ImageAnalysis,
        available_algorithms: List[str],
        user_goal: Optional[str] = None,
    ) -> tuple:
        """
        Синхронная обёртка над suggest_algorithm_with_params.
        """
        return self._run_sync(
            self.suggest_algorithm_with_params(
                image, analysis, available_algorithms, user_goal
            )
        )

    def _run_sync(self, coroutine):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            try:
                asyncio.set_event_loop(loop)
                return loop.run_until_complete(coroutine)
            finally:
                loop.close()
                asyncio.set_event_loop(None)

        isolated_loop = asyncio.new_event_loop()
        try:
            return isolated_loop.run_until_complete(coroutine)
        finally:
            isolated_loop.close()

    def _merge_custom_prompt(self, system_prompt: str) -> str:
        extra = str(getattr(self.config, "custom_prompt", "") or "").strip()
        if not extra:
            return system_prompt
        return f"{system_prompt}\n\nAdditional instructions:\n{extra}"

    async def _call_llm_combined(
        self, system_prompt: str, user_prompt: str, image_b64: Optional[str] = None
    ) -> str:
        """
        Выполняет запрос к LLM. Переопределяется в подклассах.

        По умолчанию использует существующий механизм suggest_algorithm + suggest_params.
        """
        raise NotImplementedError(
            "Subclass must implement _call_llm_combined for combined requests"
        )

    def _encode_image_base64(self, image: np.ndarray, max_size: int = 512) -> str:
        """
        Кодирует изображение в base64 для отправки в LLM.

        Args:
            image: Изображение в формате BGR
            max_size: Максимальный размер стороны (для экономии токенов)

        Returns:
            Base64-строка изображения
        """
        import base64
        import cv2

        # Уменьшаем размер если нужно
        h, w = image.shape[:2]
        if max(h, w) > max_size:
            scale = max_size / max(h, w)
            new_w, new_h = int(w * scale), int(h * scale)
            image = cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_AREA)

        # Кодируем в JPEG (меньше размер чем PNG)
        _, buffer = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
        return base64.b64encode(buffer).decode("utf-8")

    def _parse_llm_response(
        self,
        response_text: str,
        algorithm: str,
    ) -> HeuristicResult:
        """
        Парсит ответ LLM в HeuristicResult.

        Args:
            response_text: Текст ответа от LLM
            algorithm: Название алгоритма
        Returns:
            HeuristicResult с параметрами от LLM
        """
        import json
        import re

        # Пытаемся извлечь JSON из ответа
        json_match = re.search(r"\{[\s\S]*\}", response_text)
        if not json_match:
            logger.warning(f"No JSON found in LLM response: {response_text[:200]}")
            raise LLMResponseError("No JSON in LLM response")

        try:
            data = json.loads(json_match.group())
        except json.JSONDecodeError as e:
            logger.error(f"JSON decode error: {e}")
            raise LLMResponseError(f"Invalid JSON: {e}")

        # Извлекаем поля
        params = data.get("params", {})
        confidence = float(data.get("confidence", 0.7))
        explanation = data.get("explanation", f"LLM suggestion for {algorithm}")

        return HeuristicResult(
            params=params,
            confidence=min(1.0, max(0.0, confidence)),
            explanation=f"[{self.provider_name}] {explanation}",
            alternatives=data.get("alternatives", []),
            warnings=data.get("warnings", []),
        )

    def _parse_algorithm_response(
        self, response_text: str, available_algorithms: List[str]
    ) -> AlgorithmSuggestion:
        """
        Парсит ответ LLM в AlgorithmSuggestion.

        Args:
            response_text: Текст ответа от LLM
            available_algorithms: Список доступных алгоритмов для валидации

        Returns:
            AlgorithmSuggestion с рекомендацией
        """
        import json
        import re

        # Сохраняем сырой ответ для диагностики
        logger.debug(
            f"Raw LLM response ({len(response_text)} chars): {response_text[:1000]}"
        )

        # Пытаемся извлечь JSON из ответа
        json_match = re.search(r"\{[\s\S]*\}", response_text)
        if not json_match:
            logger.warning(
                f"No JSON found in algorithm response: {response_text[:200]}"
            )
            raise LLMResponseError("No JSON in algorithm response")

        json_str = json_match.group()

        # Пытаемся несколько вариантов парсинга
        data = None
        parse_errors = []

        # Попытка 1: Прямой парсинг
        try:
            data = json.loads(json_str)
        except json.JSONDecodeError as e:
            parse_errors.append(f"Direct parse: {e}")

        # Попытка 2: Исправление trailing commas
        if data is None:
            try:
                fixed = re.sub(r",(\s*[}\]])", r"\1", json_str)
                data = json.loads(fixed)
            except json.JSONDecodeError as e:
                parse_errors.append(f"After trailing comma fix: {e}")

        # Попытка 3: Удаление проблемных символов
        if data is None:
            try:
                # Удаляем управляющие символы
                fixed = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", json_str)
                fixed = re.sub(r",(\s*[}\]])", r"\1", fixed)
                data = json.loads(fixed)
            except json.JSONDecodeError as e:
                parse_errors.append(f"After control char removal: {e}")

        # Попытка 4: Извлечение только нужных полей regex
        if data is None:
            logger.warning(
                f"JSON parse failed, trying regex extraction. Errors: {parse_errors}"
            )
            raise LLMResponseError(
                f"Invalid JSON in algorithm response: {'; '.join(parse_errors)}"
            )

        # Извлекаем рекомендованный алгоритм
        recommended = data.get("recommended_algorithm", data.get("algorithm", ""))

        # Валидируем алгоритм
        if recommended not in available_algorithms:
            # Пытаемся найти похожий
            for algo in available_algorithms:
                if (
                    algo.lower() in recommended.lower()
                    or recommended.lower() in algo.lower()
                ):
                    recommended = algo
                    break
            else:
                raise LLMResponseError(
                    f"Unknown algorithm in response: {recommended}"
                )

        confidence = float(data.get("confidence", 0.7))
        reasoning = data.get("reasoning", f"Рекомендован алгоритм {recommended}")

        # Обрабатываем альтернативы
        alternatives = []
        for alt in data.get("alternatives", []):
            alt_algo = alt.get("algorithm", "")
            if alt_algo in available_algorithms:
                alternatives.append(
                    {
                        "algorithm": alt_algo,
                        "confidence": float(alt.get("confidence", 0.5)),
                        "reasoning": alt.get("reasoning", ""),
                    }
                )

        return AlgorithmSuggestion(
            algorithm=recommended,
            confidence=min(1.0, max(0.0, confidence)),
            reasoning=f"[{self.provider_name}] {reasoning}",
            alternatives=alternatives[:3],
            warnings=data.get("warnings", []),
        )

