"""LiteLLM-backed client for action CV delegated labeling."""

from __future__ import annotations

import logging
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from llm.core.contracts import LLMInvokeRequest, LLMInvokeResponse, LLMUsage
from llm.core.errors import LLMError, LLMNotConfiguredError
from llm.core.router import LLMRuntimeRouter
from llm.core.profiles import LLMProfileService
from vision.auto_tune.config import (
    AutoTuneConfig,
    CV_VLM_DEFAULT_TIMEOUT_MINUTES,
    CV_VLM_TRANSPORT_TIMEOUT_SECONDS,
)

from .planning_queue import ActionLlmClientResponse
from .request_builder import ActionLlmLabelingRequest

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ActionLlmVisualAttachment:
    path: Path | None
    cleanup: bool = False
    image_count: int = 0


class ActionCvLiteLlmClient:
    """Action-labeling client that reuses the existing CV LiteLLM role."""

    def __init__(
        self,
        *,
        settings_manager=None,
        layout_root: str | Path | None = None,
        runtime: LLMRuntimeRouter | None = None,
        profile_service: LLMProfileService | None = None,
        llm_settings=None,
    ) -> None:
        self.settings_manager = settings_manager
        self.layout_root = Path(layout_root) if layout_root is not None else None
        self.llm_settings = (
            llm_settings
            if llm_settings is not None
            else AutoTuneConfig.load(settings_manager=settings_manager).llm
        )
        self.profile_service = profile_service or LLMProfileService(
            settings_manager=settings_manager
        )
        self.runtime = runtime or LLMRuntimeRouter(self.profile_service)

    def client_id(self) -> str:
        try:
            profile_id, model_id = self._cv_role_selection()
        except LLMNotConfiguredError:
            return "litellm:cv:not_configured"
        if profile_id and model_id:
            return f"litellm:{profile_id}:{model_id}"
        return "litellm:cv:unresolved"

    def invoke_action_labeling(
        self,
        request: ActionLlmLabelingRequest,
        *,
        cancel_requested: Callable[[], bool] | None = None,
        progress_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> ActionLlmClientResponse:
        profile_id, model_id = self._cv_role_selection()
        attention_timeout_minutes = float(
            getattr(
                self.llm_settings,
                "timeout",
                CV_VLM_DEFAULT_TIMEOUT_MINUTES,
            )
            or CV_VLM_DEFAULT_TIMEOUT_MINUTES
        )
        timeout_seconds = float(CV_VLM_TRANSPORT_TIMEOUT_SECONDS)
        retry_count = int(getattr(self.llm_settings, "retry_count", 0) or 0)
        attachment = build_visual_attachment(request, layout_root=self.layout_root)
        client_request_id = f"screph-action-cv-{request.request_id}-{uuid.uuid4()}"
        logger.info(
            "Action CV LiteLLM invoke starting: action_id=%s request_id=%s images=%s attachment=%s cv_profile=%s cv_model=%s transport_timeout=%s attention_timeout_minutes=%s retry_count=%s",
            request.action_id,
            request.request_id,
            len(request.image_refs),
            str(attachment.path) if attachment.path else "",
            profile_id,
            model_id,
            timeout_seconds,
            attention_timeout_minutes,
            retry_count,
        )
        _emit_progress(
            progress_callback,
            "llm_transport_starting",
            action_id=request.action_id,
            request_id=request.request_id,
            client_request_id=client_request_id,
            images_total=len(request.image_refs),
            attachment=str(attachment.path) if attachment.path else "",
            transport_timeout_minutes=int(timeout_seconds // 60),
            wait_check_minutes=int(attention_timeout_minutes),
        )
        try:
            response = self.runtime.invoke(
                LLMInvokeRequest(
                    profile_id=profile_id,
                    feature="cv",
                    model_id=model_id,
                    system_prompt=self._system_prompt(request),
                    user_prompt=self._user_prompt(request, attachment),
                    temperature=_generation_temperature(self.llm_settings),
                    max_tokens=_generation_max_tokens(self.llm_settings),
                    timeout_seconds=timeout_seconds,
                    retry_count=retry_count,
                    image_path=str(attachment.path) if attachment.path else None,
                    cancel_requested=cancel_requested,
                    client_request_id=client_request_id,
                )
            )
        finally:
            if attachment.cleanup and attachment.path is not None:
                try:
                    attachment.path.unlink()
                except Exception:
                    pass
        logger.info(
            "Action CV LiteLLM invoke finished: action_id=%s request_id=%s provider_request_id=%s model=%s profile=%s latency_ms=%s warnings=%s",
            request.action_id,
            request.request_id,
            response.request_id or "",
            response.model,
            response.profile_id,
            response.latency_ms,
            len(response.warnings),
        )
        _emit_progress(
            progress_callback,
            "llm_transport_finished",
            action_id=request.action_id,
            request_id=request.request_id,
            client_request_id=client_request_id,
            provider_request_id=response.request_id or "",
            model=response.model,
            provider=response.profile_id,
            latency_ms=response.latency_ms,
        )
        return ActionLlmClientResponse(
            text=response.text,
            model=response.model,
            provider=response.profile_id,
            latency_ms=response.latency_ms,
            usage=_usage_to_dict(response),
            warnings=tuple(response.warnings),
        )

    def _cv_role_selection(self) -> tuple[str, str]:
        try:
            selection = self.profile_service.get_role_selection("cv")
        except Exception:
            selection = None
        profile_id = str(getattr(selection, "profile_id", "") or "").strip()
        model_id = str(getattr(selection, "model_id", "") or "").strip()
        if not profile_id or not model_id:
            raise LLMNotConfiguredError(
                "CV/VLM model is not selected. Select an explicit model for the cv role."
            )
        return profile_id, model_id

    def _system_prompt(self, request: ActionLlmLabelingRequest) -> str:
        extra = str(getattr(self.llm_settings, "custom_prompt", "") or "").strip()
        if not extra:
            return request.system_prompt
        return f"{request.system_prompt}\n\nAdditional instructions:\n{extra}"

    @staticmethod
    def _user_prompt(
        request: ActionLlmLabelingRequest,
        attachment: ActionLlmVisualAttachment,
    ) -> str:
        if attachment.image_count <= 1:
            return request.user_prompt
        return (
            f"{request.user_prompt}\n\n"
            "Visual attachment: the image is a contact sheet made only from "
            "privacy-prepared action frames. Tile labels match payload.frames "
            "order, phase, and primary markers."
        )


def build_visual_attachment(
    request: ActionLlmLabelingRequest,
    *,
    layout_root: str | Path | None = None,
) -> ActionLlmVisualAttachment:
    from PIL import Image

    image_items = []
    for image_ref in request.image_refs:
        path = _resolve_image_ref_path(image_ref.path, layout_root=layout_root)
        if path is None or not path.is_file():
            raise LLMError("An Action CV image attachment is missing.", code="invalid_image")
        try:
            with Image.open(path) as source:
                source.verify()
        except (OSError, ValueError) as exc:
            raise LLMError("An Action CV image attachment cannot be decoded.", code="invalid_image") from exc
        image_items.append((image_ref, path))
    if not image_items:
        return ActionLlmVisualAttachment(path=None, image_count=0)
    if len(image_items) == 1:
        return ActionLlmVisualAttachment(path=image_items[0][1], image_count=1)
    return _write_contact_sheet(image_items)


def _write_contact_sheet(image_items: list[tuple[Any, Path]]) -> ActionLlmVisualAttachment:
    from PIL import Image, ImageDraw, ImageOps

    tiles = []
    for index, (ref, path) in enumerate(image_items, start=1):
        with Image.open(path) as source:
            image = source.convert("RGB")
        image.thumbnail((512, 384))
        label = f"{index}. {ref.phase}"
        if ref.primary:
            label += " primary"
        label_height = 28
        tile = Image.new("RGB", (image.width, image.height + label_height), "white")
        tile.paste(image, (0, label_height))
        draw = ImageDraw.Draw(tile)
        draw.text((8, 7), label, fill=(20, 20, 20))
        tiles.append(ImageOps.expand(tile, border=1, fill=(180, 180, 180)))
    if not tiles:
        return ActionLlmVisualAttachment(path=None, image_count=0)

    spacing = 10
    width = max(tile.width for tile in tiles)
    height = sum(tile.height for tile in tiles) + spacing * (len(tiles) - 1)
    sheet = Image.new("RGB", (width, height), "white")
    y = 0
    for tile in tiles:
        sheet.paste(tile, (0, y))
        y += tile.height + spacing

    handle = tempfile.NamedTemporaryFile(
        prefix="screph_action_cv_llm_",
        suffix=".jpg",
        delete=False,
    )
    path = Path(handle.name)
    handle.close()
    try:
        sheet.save(path, format="JPEG", quality=88, optimize=True)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return ActionLlmVisualAttachment(path=path, cleanup=True, image_count=len(tiles))


def _resolve_image_ref_path(
    raw_path: str,
    *,
    layout_root: str | Path | None,
) -> Path | None:
    if not raw_path:
        return None
    path = Path(raw_path)
    if path.is_absolute():
        return path
    if layout_root is not None:
        return Path(layout_root) / path
    return path


def _generation_temperature(llm_settings) -> float | None:
    if (
        getattr(llm_settings, "use_global_generation_params", False)
        and getattr(llm_settings, "temperature", None) is not None
    ):
        return float(getattr(llm_settings, "temperature"))
    return None


def _generation_max_tokens(llm_settings) -> int | None:
    if (
        getattr(llm_settings, "use_global_generation_params", False)
        and getattr(llm_settings, "max_tokens", None) is not None
    ):
        return int(getattr(llm_settings, "max_tokens"))
    return None


def _usage_to_dict(response: LLMInvokeResponse) -> dict[str, Any]:
    usage = response.usage if isinstance(response.usage, LLMUsage) else LLMUsage()
    return {
        "prompt_tokens": usage.prompt_tokens,
        "completion_tokens": usage.completion_tokens,
        "total_tokens": usage.total_tokens,
        "cache_read_tokens": usage.cache_read_tokens,
        "cache_write_tokens": usage.cache_write_tokens,
        "cost_usd": response.cost_usd,
    }


def _emit_progress(
    progress_callback: Callable[[dict[str, Any]], None] | None,
    event: str,
    **payload: Any,
) -> None:
    if progress_callback is None:
        return
    message = {"event": str(event or "llm_progress")}
    message.update(payload)
    try:
        progress_callback(message)
    except Exception:
        logger.debug("Action CV LiteLLM progress callback failed", exc_info=True)


def create_action_cv_litellm_client(
    *,
    settings_manager=None,
    layout_root: str | Path | None = None,
) -> ActionCvLiteLlmClient:
    return ActionCvLiteLlmClient(
        settings_manager=settings_manager,
        layout_root=layout_root,
    )
