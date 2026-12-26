"""Frozen LLM routes for programmable CV operations.

This module deliberately has no provider or agent-workspace knowledge.  A
route is resolved once by the existing LLM profile owner and later supplied to
the inference-only VLM request executor.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

from llm.core.contracts import LLMProfile
from llm.core.errors import LLMNotConfiguredError
from llm.core.profiles import LLMProfileService


@dataclass(frozen=True)
class PreparedModelRoute:
    """A connection/model snapshot which must remain valid at dispatch."""

    role: str
    profile_id: str
    model_id: str
    profile: LLMProfile
    capabilities: Mapping[str, bool]
    _profile_service: object = field(repr=False, compare=False)

    @property
    def accepts_images(self) -> bool:
        return bool(self.capabilities.get("accepts_images", False))


def prepare_route(
    params: Mapping[str, Any], *, settings_manager, role: str = "agent"
) -> PreparedModelRoute:
    """Resolve one role or explicit model route, without fallback or discovery."""
    if not isinstance(params, Mapping):
        raise TypeError("params must be a mapping")
    profile_id = str(params.get("profile_id") or "").strip()
    model_id = str(params.get("model_id") or "").strip()
    normalized_role = str(role or "").strip().lower()
    if normalized_role not in {"agent", "cv", "codegen"}:
        raise ValueError("unsupported programmable CV LLM role")
    service = LLMProfileService(settings_manager=settings_manager)
    try:
        profile, effective_model = service.resolve_profile_and_model(
            profile_id=profile_id, model_id=model_id, feature=normalized_role
        )
    except Exception as exc:
        raise LLMNotConfiguredError("A selected LLM profile and model are required") from exc
    if not profile.id or not effective_model:
        raise LLMNotConfiguredError("A selected LLM profile and model are required")
    capabilities = _capability_snapshot(
        profile, effective_model, settings_manager=settings_manager
    )
    return PreparedModelRoute(
        role=normalized_role,
        profile_id=profile.id,
        model_id=effective_model,
        profile=profile,
        capabilities=MappingProxyType(capabilities),
        _profile_service=service,
    )


def _capability_snapshot(
    profile: LLMProfile, model_id: str, *, settings_manager
) -> dict[str, bool]:
    """Read already-known account metadata, then use the static classifier."""
    account_positive = False
    if profile.kind == "chatgpt":
        try:
            from llm.core.chatgpt import get_chatgpt_service

            cached_models = get_chatgpt_service(settings_manager).snapshot.models
            account_positive = any(
                str(getattr(item, "id", "") or "") == model_id
                and "image" in tuple(getattr(item, "modalities", ()) or ())
                for item in cached_models
            )
        except Exception:
            account_positive = False
    try:
        from llm.core.task_models import model_capabilities

        accepts_images, generates_images = model_capabilities(model_id)
    except Exception:
        accepts_images, generates_images = False, False
    return {
        "accepts_images": bool(account_positive or accepts_images),
        "generates_images": bool(generates_images),
        "structured_json": True,
    }


__all__ = ["PreparedModelRoute", "prepare_route"]
