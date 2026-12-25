from __future__ import annotations

import json
import logging
import math
import re
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

import cv2
import numpy as np

from llm.core.cache import get_cache
from llm.core.async_bridge import run_sync
from llm.core.connections import LLMConnectionService
from llm.core.contracts import LLMInvokeRequest
from llm.core.errors import LLMCancelledError, LLMError, LLMProviderError
from llm.core.router import LLMRuntimeRouter
from llm.core.profiles import LLMProfileService
from vision.auto_tune.config import (
    CV_VLM_DEFAULT_TIMEOUT_MINUTES,
    CV_VLM_TRANSPORT_TIMEOUT_SECONDS,
)
from screph_process.messages import translate

logger = logging.getLogger(__name__)


class CVLiteLLMClient:
    def __init__(self, llm_settings, *, settings_manager=None, frozen_route=None, runtime=None) -> None:
        self.llm_settings = llm_settings
        self.settings_manager = settings_manager
        self.frozen_route = frozen_route
        self.profile_service = LLMProfileService(settings_manager=settings_manager)
        self.connection_service = LLMConnectionService(
            profile_service=self.profile_service
        )
        self.runtime = runtime if runtime is not None else LLMRuntimeRouter(self.profile_service)

    def is_available(self) -> bool:
        try:
            self._resolve_route()
            return True
        except Exception as exc:
            logger.exception("CV LLM role profile is unavailable: %s", exc)
            return False

    def _ensure_cv_role_profile(self) -> None:
        self.connection_service.ensure_role_profile("cv")

    def _resolve_route(self):
        if self.frozen_route is None:
            self._ensure_cv_role_profile()
            return self.profile_service.resolve_profile_and_model(feature="cv")
        profile, model = self.frozen_route
        if self.profile_service.get_profile(profile.id) != profile:
            raise LLMError("The prepared CV connection changed")
        return profile, model

    def suggest_params_sync(
        self,
        image: np.ndarray,
        algorithm: str,
        analysis,
        heuristic_result=None,
        user_goal: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
        cancel_requested: Optional[Callable[[], bool]] = None,
    ):
        return run_sync(
            self.suggest_params(
                image,
                algorithm,
                analysis,
                heuristic_result,
                user_goal,
                progress_callback=progress_callback,
                cancel_requested=cancel_requested,
            )
        )

    async def suggest_params(
        self,
        image: np.ndarray,
        algorithm: str,
        analysis,
        heuristic_result=None,
        user_goal: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
        cancel_requested: Optional[Callable[[], bool]] = None,
    ):
        from llm.core.prompts import build_user_prompt, get_system_prompt

        _emit_progress(progress_callback, translate(
            "LlmMessages",
            "Формируем prompt для подбора параметров.",
        ))
        heuristic_dict = None
        if heuristic_result is not None:
            heuristic_dict = {
                "params": getattr(heuristic_result, "params", {}),
                "confidence": getattr(heuristic_result, "confidence", 0.0),
                "explanation": getattr(heuristic_result, "explanation", ""),
            }
        system_prompt = self._merge_custom_prompt(
            get_system_prompt(settings_manager=self.settings_manager)
        )
        user_prompt = build_user_prompt(algorithm, analysis.to_dict(), heuristic_dict, user_goal)
        profile, model = self._resolve_route()
        cache_context = {
            "profile_id": profile.id, "kind": profile.kind,
            "api_base": profile.api_base, "model": model,
            "system_prompt": system_prompt, "user_prompt": user_prompt,
            "generation": {
                "global": bool(getattr(self.llm_settings, "use_global_generation_params", False)),
                "temperature": getattr(self.llm_settings, "temperature", None),
                "max_tokens": getattr(self.llm_settings, "max_tokens", None),
            },
        }
        _raise_if_cancelled(cancel_requested)
        cache = get_cache() if getattr(self.llm_settings, "cache_results", False) else None
        # Own the pixels used by both hashing and the asynchronous encoder.
        request_image = np.array(image, copy=True) if cache is not None else image
        if cache is not None:
            cached = cache.get(request_image, algorithm, cache_context)
            if cached is not None:
                _emit_progress(progress_callback, translate(
                    "LlmMessages",
                    "Найден готовый VLM-результат в кэше.",
                ))
                return cached
        text = await self._invoke_with_image(
            image=request_image, system_prompt=system_prompt, user_prompt=user_prompt,
            profile_id=profile.id, model_id=model,
            progress_callback=progress_callback,
            cancel_requested=cancel_requested,
        )
        _raise_if_cancelled(cancel_requested)
        _emit_progress(progress_callback, translate(
            "LlmMessages",
            "Ответ VLM получен, разбираем параметры.",
        ))
        result = _parse_params_response(text, algorithm)
        if cache is not None:
            cache.put(request_image, algorithm, result, cache_context)
        return result

    def suggest_algorithm_sync(
        self,
        image: np.ndarray,
        analysis,
        available_algorithms: list[str],
        user_goal: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
        cancel_requested: Optional[Callable[[], bool]] = None,
    ):
        return run_sync(
            self.suggest_algorithm(
                image,
                analysis,
                available_algorithms,
                user_goal,
                progress_callback=progress_callback,
                cancel_requested=cancel_requested,
            )
        )

    async def suggest_algorithm(
        self,
        image: np.ndarray,
        analysis,
        available_algorithms: list[str],
        user_goal: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
        cancel_requested: Optional[Callable[[], bool]] = None,
    ):
        from llm.core.prompts.algorithm_selector import (
            build_algorithm_selection_prompt,
            get_algorithm_selector_prompt,
        )

        _emit_progress(progress_callback, translate(
            "LlmMessages",
            "Формируем prompt для выбора CV-метода.",
        ))
        text = await self._invoke_with_image(
            image=image,
            system_prompt=self._merge_custom_prompt(
                get_algorithm_selector_prompt(settings_manager=self.settings_manager)
            ),
            user_prompt=build_algorithm_selection_prompt(analysis.to_dict(), user_goal),
            progress_callback=progress_callback,
            cancel_requested=cancel_requested,
        )
        _emit_progress(progress_callback, translate(
            "LlmMessages",
            "Ответ VLM получен, разбираем выбор метода.",
        ))
        return _parse_algorithm_response(text, available_algorithms)

    def suggest_algorithm_with_params_sync(
        self,
        image: np.ndarray,
        analysis,
        available_algorithms: list[str],
        user_goal: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
        cancel_requested: Optional[Callable[[], bool]] = None,
    ):
        return run_sync(
            self.suggest_algorithm_with_params(
                image,
                analysis,
                available_algorithms,
                user_goal,
                progress_callback=progress_callback,
                cancel_requested=cancel_requested,
            )
        )

    async def suggest_algorithm_with_params(
        self,
        image: np.ndarray,
        analysis,
        available_algorithms: list[str],
        user_goal: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
        cancel_requested: Optional[Callable[[], bool]] = None,
    ):
        from llm.core.prompts.combined_selector import (
            build_combined_prompt,
            get_combined_system_prompt,
            parse_combined_response,
        )

        _emit_progress(
            progress_callback,
            translate("LlmMessages", "Формируем prompt для выбора метода и подбора параметров."),
        )
        text = await self._invoke_with_image(
            image=image,
            system_prompt=self._merge_custom_prompt(
                get_combined_system_prompt(settings_manager=self.settings_manager)
            ),
            user_prompt=build_combined_prompt(analysis.to_dict(), user_goal),
            progress_callback=progress_callback,
            cancel_requested=cancel_requested,
        )
        _emit_progress(progress_callback, translate(
            "LlmMessages",
            "Ответ VLM получен, разбираем JSON.",
        ))
        try:
            parsed = parse_combined_response(text)
        except Exception as exc:
            raise LLMError(f"Invalid combined response: {exc}") from exc
        algorithm = _validate_algorithm(parsed["algorithm"], available_algorithms)
        HeuristicResult, AlgorithmSuggestion = _vision_types()
        suggestion = AlgorithmSuggestion(
            algorithm=algorithm,
            confidence=float(parsed["confidence"]),
            reasoning=f"[LiteLLM] {parsed['reasoning']}",
            alternatives=parsed.get("alternatives", []),
            warnings=[],
        )
        params = HeuristicResult(
            params=parsed["params"],
            confidence=float(parsed["confidence"]),
            explanation=f"[LiteLLM] {parsed['reasoning']}",
            alternatives=[],
            warnings=[],
        )
        return suggestion, params

    def suggest_pipeline_sync(
        self,
        image: np.ndarray,
        analysis,
        catalog: dict[str, Any],
        *,
        current_spec: Optional[dict[str, Any]] = None,
        runtime_summary: Optional[dict[str, Any]] = None,
        user_goal: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
        cancel_requested: Optional[Callable[[], bool]] = None,
    ):
        return run_sync(
            self.suggest_pipeline(
                image,
                analysis,
                catalog,
                current_spec=current_spec,
                runtime_summary=runtime_summary,
                user_goal=user_goal,
                progress_callback=progress_callback,
                cancel_requested=cancel_requested,
            )
        )

    async def suggest_pipeline(
        self,
        image: np.ndarray,
        analysis,
        catalog: dict[str, Any],
        *,
        current_spec: Optional[dict[str, Any]] = None,
        runtime_summary: Optional[dict[str, Any]] = None,
        user_goal: Optional[str] = None,
        progress_callback: Optional[Callable[[str], None]] = None,
        cancel_requested: Optional[Callable[[], bool]] = None,
    ):
        from llm.core.prompts.pipeline_selector import (
            build_pipeline_selector_prompt,
            get_pipeline_selector_system_prompt,
            parse_pipeline_selector_response,
            pipeline_draft_response_format,
        )

        _emit_progress(progress_callback, translate(
            "LlmMessages",
            "Формируем prompt для черновика пайплайна.",
        ))
        system_prompt = self._merge_custom_prompt(get_pipeline_selector_system_prompt())
        user_prompt = build_pipeline_selector_prompt(
            analysis.to_dict(),
            catalog,
            current_spec=current_spec,
            user_goal=user_goal,
            runtime_summary=runtime_summary,
        )
        response_format = pipeline_draft_response_format(catalog)
        try:
            text = await self._invoke_with_image(
                image=image,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                response_format=response_format,
                progress_callback=progress_callback,
                cancel_requested=cancel_requested,
            )
        except LLMError as exc:
            lowered = str(exc).lower()
            if "response_format" not in lowered and "json_schema" not in lowered:
                raise
            raise LLMProviderError(
                translate(
                    "LlmMessages",
                    "Модель или поставщик модели не поддерживает structured JSON schema "
                    "для VLM auto-tune. Выберите другую CV-модель с поддержкой JSON schema.",
                )
            ) from exc
        _emit_progress(progress_callback, translate(
            "LlmMessages",
            "Ответ VLM получен, валидируем пайплайн.",
        ))
        try:
            parsed = parse_pipeline_selector_response(text)
        except Exception as exc:
            raise LLMError(f"Invalid pipeline draft response: {exc}") from exc

        PipelineSuggestion, PipelineStepSuggestion = _vision_pipeline_types()
        steps = [
            PipelineStepSuggestion(
                type=str(item.get("type") or "").strip(),
                params=dict(item.get("params", {}) or {}),
                enabled=bool(item.get("enabled", True)),
                explanation=str(item.get("explanation", "") or ""),
            )
            for item in list(parsed.get("steps", []) or [])
        ]
        return PipelineSuggestion(
            steps=steps,
            confidence=float(parsed.get("confidence", 0.0) or 0.0),
            goal_summary=str(parsed.get("goal_summary", "") or ""),
            explanation=f"[LiteLLM] {parsed.get('explanation', '')}",
            warnings=list(parsed.get("warnings", []) or []),
            alternatives=list(parsed.get("alternatives", []) or []),
            raw_response=dict(parsed),
        )

    async def _invoke_with_image(
        self,
        *,
        image: np.ndarray,
        system_prompt: str,
        user_prompt: str,
        response_format: Optional[dict[str, Any]] = None,
        profile_id: str = "",
        model_id: str = "",
        progress_callback: Optional[Callable[[str], None]] = None,
        cancel_requested: Optional[Callable[[], bool]] = None,
    ) -> str:
        _emit_progress(progress_callback, translate("LlmMessages", "Проверяем CV-профиль LLM."))
        if self.frozen_route is not None or not profile_id:
            profile, model_id = self._resolve_route()
            profile_id = profile.id
        _raise_if_cancelled(cancel_requested)
        attention_timeout_minutes = float(
            getattr(
                self.llm_settings,
                "timeout",
                CV_VLM_DEFAULT_TIMEOUT_MINUTES,
            )
            or CV_VLM_DEFAULT_TIMEOUT_MINUTES
        )
        if not math.isfinite(attention_timeout_minutes) or attention_timeout_minutes <= 0:
            raise ValueError("CV attention timeout must be finite and positive")
        transport_timeout_seconds = float(CV_VLM_TRANSPORT_TIMEOUT_SECONDS)
        started = time.perf_counter()
        client_request_id = f"screph-cv-{uuid.uuid4()}"
        temp_path = _write_temp_jpeg(image)
        try:
            image_bytes = temp_path.stat().st_size
            height, width = image.shape[:2]
            logger.info(
                "CV LiteLLM invoke starting: transport_timeout=%s attention_timeout_minutes=%s image=%s image_shape=%sx%s image_bytes=%s response_format=%s",
                transport_timeout_seconds,
                attention_timeout_minutes,
                temp_path,
                width,
                height,
                image_bytes,
                bool(response_format),
            )
            _emit_progress(
                progress_callback,
                translate("LlmMessages", "Изображение подготовлено: {}x{}, JPEG {} KB.").format(
                    width,
                    height,
                    max(1, int(round(image_bytes / 1024))) if image_bytes else 0,
                ),
            )
            _emit_progress(
                progress_callback,
                translate(
                    "LlmMessages",
                    "Отправляем VLM-запрос через LiteLLM; контроль ожидания {} мин, "
                    "аварийный транспортный предел {} мин.",
                ).format(
                    int(attention_timeout_minutes),
                    int(transport_timeout_seconds // 60),
                ),
            )
            _emit_progress(
                progress_callback,
                f"Client request id: {client_request_id}",
            )
            _emit_progress(
                progress_callback,
                translate(
                    "LlmMessages",
                    "Для обычного non-streaming Chat Completions поставщик модели не "
                    "возвращает отдельное подтверждение начала обработки; ждём финальный "
                    "ответ или request ID.",
                ),
            )
            _raise_if_cancelled(cancel_requested)
            response = await self.runtime.ainvoke(
                LLMInvokeRequest(
                    profile_id=profile_id,
                    expected_profile=self.frozen_route[0] if self.frozen_route else None,
                    model_id=model_id,
                    feature="cv",
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    temperature=(
                        float(getattr(self.llm_settings, "temperature", 0.0))
                        if getattr(self.llm_settings, "use_global_generation_params", False)
                        and getattr(self.llm_settings, "temperature", None) is not None
                        else None
                    ),
                    max_tokens=(
                        int(getattr(self.llm_settings, "max_tokens", 0))
                        if getattr(self.llm_settings, "use_global_generation_params", False)
                        and getattr(self.llm_settings, "max_tokens", None) is not None
                        else None
                    ),
                    timeout_seconds=transport_timeout_seconds,
                    retry_count=0,
                    image_path=str(temp_path),
                    response_format=response_format,
                    cancel_requested=cancel_requested,
                    client_request_id=client_request_id,
                )
            )
            logger.info(
                "CV LiteLLM invoke finished: model=%s profile=%s request_id=%s latency_ms=%s",
                response.model,
                response.profile_id,
                response.request_id or "",
                response.latency_ms,
            )
            _emit_progress(
                progress_callback,
                translate("LlmMessages", "LiteLLM вернул ответ за {:.1f} сек.").format(
                    response.latency_ms / 1000.0
                ),
            )
            if response.request_id:
                _emit_progress(
                    progress_callback,
                    translate(
                        "LlmMessages",
                        "Request ID поставщика модели: {request_id}",
                    ).format(request_id=response.request_id),
                )
            return response.text
        except LLMCancelledError:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.info("CV LiteLLM invoke cancelled after %sms", elapsed_ms)
            _emit_progress(
                progress_callback,
                translate("LlmMessages", "VLM-запрос отменён через {:.1f} сек.").format(
                    elapsed_ms / 1000.0
                ),
            )
            raise
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.exception("CV LiteLLM invoke failed after %sms", elapsed_ms)
            _emit_progress(
                progress_callback,
                translate("LlmMessages", "VLM-запрос завершился ошибкой через {:.1f} сек: {}").format(
                    elapsed_ms / 1000.0,
                    exc,
                ),
            )
            raise
        finally:
            try:
                temp_path.unlink()
            except Exception:
                pass

    def _merge_custom_prompt(self, system_prompt: str) -> str:
        extra = str(getattr(self.llm_settings, "custom_prompt", "") or "").strip()
        if not extra:
            return system_prompt
        return f"{system_prompt}\n\nAdditional instructions:\n{extra}"


def create_cv_client(llm_settings, *, settings_manager=None) -> CVLiteLLMClient:
    return CVLiteLLMClient(llm_settings, settings_manager=settings_manager)


def _write_temp_jpeg(image: np.ndarray) -> Path:
    if not isinstance(image, np.ndarray) or not image.size or image.ndim not in (2, 3):
        raise ValueError("CV LLM request image must be a nonempty 2D or 3D array")
    h, w = image.shape[:2]
    output = image
    if max(h, w) > 1024:
        scale = 1024 / max(h, w)
        output = cv2.resize(
            image, (max(1, round(w * scale)), max(1, round(h * scale))),
            interpolation=cv2.INTER_AREA,
        )
    ok, buffer = cv2.imencode(".jpg", output, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise ValueError("Failed to encode CV LLM image")
    path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="screph_cv_llm_", suffix=".jpg", delete=False) as stream:
            path = Path(stream.name)
            stream.write(memoryview(buffer))
    except BaseException:
        if path is not None:
            path.unlink(missing_ok=True)
        raise
    return path


def _raise_if_cancelled(cancel_requested) -> None:
    if cancel_requested is not None and cancel_requested():
        raise LLMCancelledError("VLM request cancelled")


def _emit_progress(
    progress_callback: Optional[Callable[[str], None]],
    message: str,
) -> None:
    if progress_callback is None:
        return
    try:
        progress_callback(str(message or "").strip())
    except Exception:
        logger.debug("CV LiteLLM progress callback failed", exc_info=True)


def _parse_params_response(response_text: str, algorithm: str):
    data = _extract_json_object(response_text)
    HeuristicResult, _ = _vision_types()
    confidence = float(data.get("confidence", 0.7))
    return HeuristicResult(
        params=data.get("params", {}),
        confidence=min(1.0, max(0.0, confidence)),
        explanation=f"[LiteLLM] {data.get('explanation', f'LLM suggestion for {algorithm}')}",
        alternatives=data.get("alternatives", []),
        warnings=data.get("warnings", []),
    )


def _parse_algorithm_response(response_text: str, available_algorithms: list[str]):
    data = _extract_json_object(response_text)
    recommended = _validate_algorithm(
        data.get("recommended_algorithm", data.get("algorithm", "")),
        available_algorithms,
    )
    confidence = float(data.get("confidence", 0.7))
    _, AlgorithmSuggestion = _vision_types()
    alternatives = []
    for alt in data.get("alternatives", []):
        if isinstance(alt, dict) and alt.get("algorithm") in available_algorithms:
            alternatives.append(
                {
                    "algorithm": alt.get("algorithm"),
                    "confidence": float(alt.get("confidence", 0.5)),
                    "reasoning": alt.get("reasoning", ""),
                }
            )
    default_reasoning = translate(
        "LlmMessages",
        "Рекомендован алгоритм {recommended}",
    ).format(recommended=recommended)
    return AlgorithmSuggestion(
        algorithm=recommended,
        confidence=min(1.0, max(0.0, confidence)),
        reasoning="[LiteLLM] " + str(data.get("reasoning", default_reasoning)),
        alternatives=alternatives[:3],
        warnings=data.get("warnings", []),
    )


def _extract_json_object(response_text: str) -> dict[str, Any]:
    match = re.search(r"\{[\s\S]*\}", str(response_text or ""))
    if not match:
        raise LLMError("No JSON in LLM response")
    raw = match.group()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as error:
        raise LLMError("Invalid JSON in LLM response") from error
    if not isinstance(data, dict):
        raise LLMError("LLM JSON response root must be an object")
    return data


def _validate_algorithm(algorithm: str, available_algorithms: list[str]) -> str:
    normalized = str(algorithm or "").strip()
    if normalized in available_algorithms:
        return normalized
    for candidate in available_algorithms:
        if candidate.casefold() == normalized.casefold():
            return candidate
    raise LLMError(f"Unknown algorithm in response: {normalized}")


def _vision_types():
    from vision.auto_tune.base import AlgorithmSuggestion, HeuristicResult

    return HeuristicResult, AlgorithmSuggestion


def _vision_pipeline_types():
    from vision.auto_tune.base import PipelineStepSuggestion, PipelineSuggestion

    return PipelineSuggestion, PipelineStepSuggestion
__all__ = [
    "CVLiteLLMClient",
    "LLMProviderError",
    "create_cv_client",
]
