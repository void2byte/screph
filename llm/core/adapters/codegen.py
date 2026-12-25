from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Dict

from llm.core.access import direct_profile_requires_key
from llm.core.catalog import LLMModelCatalogService
from llm.core.contracts import CodegenRequest, CodegenResponse, LLMInvokeRequest
from llm.core.profiles import LLMProfileService
from llm.core.service import invoke_llm
from screph_process.messages import translate


def read_secret_default(key: str, default: str = "") -> str:
    from llm.core.profiles import read_profile_secret

    return read_profile_secret(key, default)


def build_codegen_secret_reader(
    read_secret: Callable[[str, str], str] = read_secret_default,
    *,
    provider_override: str | None = None,
) -> Callable[[str, str], str]:
    return read_secret


def get_codegen_status(
    read_secret: Callable[[str, str], str] = read_secret_default,
    *,
    settings_manager,
    discover_models: bool = True,
    preferred_backend: str = "",
) -> Dict[str, Any]:
    """Check the selected Codegen connection without silently rerouting it."""
    try:
        service = LLMProfileService(
            settings_manager=settings_manager,
            read_secret=read_secret,
        )
        # Resolve the engine through the same saved setting/role mapping used
        # by the request builder.  This keeps status and dispatch from
        # silently selecting different engines.
        from llm.core.codegen_selection import (
            resolve_codegen_backend,
        )

        selected_backend = resolve_codegen_backend(
            settings_manager, preferred_backend
        )
        from runtime.agent_hosts.codex.settings import selected_source
        if selected_backend == "codex" and selected_source(settings_manager) == "opencodex":
            model = str(settings_manager.get_setting("codex_cli.model", "") or "").strip()
            return {
                "available": bool(model), "backend": "codex", "kind": "opencodex",
                "profile_id": "opencodex", "profile_label": "OpenCodex", "provider": "OpenCodex",
                "model": model, "model_id": model, "runtime_validation_required": True,
                "error_code": "" if model else "codegen_model_required",
                "details": "" if model else translate(
                    "LlmMessages",
                    "Не выбрана модель OpenCodex для кодовых задач",
                ),
            }
        if selected_backend == "unavailable":
            return {
                "available": False,
                "backend": "unavailable",
                "error_code": "codegen_connection_required",
                "profile_id": "",
                "model_id": "",
                "model": "",
                "details": translate("LlmMessages", "Не выбран профиль подключения для Screph Code"),
            }
        selection = service.get_role_selection("codegen")
        profile = service.get_profile(selection.profile_id)
        if selected_backend == "codex" and profile.kind != "chatgpt":
            return {
                "available": False,
                "backend": "codex",
                "error_code": "codegen_codex_profile_required",
                "profile_id": profile.id,
                "profile_label": profile.label,
                "kind": profile.kind,
                "model": profile.model,
                "model_id": profile.model,
                "details": "Codex requires a saved ChatGPT codegen connection",
            }
        if selected_backend == "codex":
            model_id = service.get_role_model_id("codegen") or profile.model
            if not str(model_id or "").strip():
                return {
                    "available": False,
                    "backend": "codex",
                    "error_code": "codegen_model_required",
                    "profile_id": profile.id,
                    "profile_label": profile.label,
                    "kind": profile.kind,
                    "model": "",
                    "model_id": "",
                    "details": translate("LlmMessages", "Не выбрана модель Codegen"),
                }
            return {
                "available": True,
                "backend": "codex",
                "provider": profile.label,
                "profile_id": profile.id,
                "profile_label": profile.label,
                "kind": profile.kind,
                "model": model_id,
                "model_id": model_id,
                "details": "",
                "runtime_validation_required": True,
            }
        if profile.kind == "chatgpt":
            return {
                "available": False,
                "backend": "openhands",
                "error_code": "chatgpt_unsupported",
                "profile_id": selection.profile_id,
                "kind": "chatgpt",
                "details": "ChatGPT account inference is not supported for OpenHands",
            }
        profile, model_id = service.resolve_profile_and_model(feature="codegen")
    except Exception as exc:
        return {
            "available": False,
            "backend": "unavailable",
            "error_code": "codegen_connection_required",
            "provider": "",
            "profile_id": "",
            "profile_label": "",
            "model": "",
            "details": translate("LlmMessages", "Не выбран профиль подключения для Screph Code"),
            "details_full": str(exc),
        }

    api_key = service.get_api_key(profile.id)
    if profile.kind == "proxy" and (not profile.api_base or not api_key):
        return {
            "available": False,
            "backend": "openhands",
            "error_code": "codegen_connection_required",
            "provider": profile.label,
            "profile_id": profile.id,
            "profile_label": profile.label,
            "model": model_id,
            "model_id": model_id,
            "details": translate(
                "LlmMessages",
                "Профиль Codegen требует LiteLLM Proxy URL и virtual key",
            ),
            "details_full": f"Missing api_base or {profile.id} profile key",
        }
    if profile.kind == "direct" and direct_profile_requires_key(replace(profile, model=model_id)) and not api_key:
        return {"available": False, "backend": "openhands", "error_code": "codegen_connection_required",
                "profile_id": profile.id, "model": model_id,
                "details": "OpenHands requires an API key for the selected profile"}

    model_label = model_id
    model_canonical_name = ""
    try:
        models = LLMModelCatalogService(service).list_models(profile) if discover_models else ()
        for item in models:
            if str(item.id or "").strip() != model_id:
                continue
            model_label = str(item.label or model_id).strip() or model_id
            metadata = item.metadata if isinstance(item.metadata, dict) else {}
            model_canonical_name = str(
                metadata.get("model_canonical_name")
                or metadata.get("canonical_model")
                or metadata.get("canonical_model_name")
                or ""
            ).strip()
            break
    except Exception:
        pass

    status: Dict[str, Any] = {
        "available": True,
        "backend": "openhands",
        "provider": profile.label,
        "profile_id": profile.id,
        "profile_label": profile.label,
        "kind": profile.kind,
        "model": model_id,
        "model_id": model_id,
        "model_label": model_label,
        "model_canonical_name": model_canonical_name,
        "details": "",
        "has_api_key": bool(api_key),
        "timeout_seconds": float(profile.timeout_seconds),
        "retry_count": int(profile.retry_count),
    }
    if profile.api_base:
        status["api_base"] = profile.api_base
        status["base_url"] = profile.api_base
    return status


def generate_codegen_text(
    *,
    status: Dict[str, Any],
    request: CodegenRequest,
    read_secret: Callable[[str, str], str] = read_secret_default,
    settings_manager,
) -> CodegenResponse:
    profile_id = str(status.get("profile_id") or status.get("provider") or "").strip()
    response = invoke_llm(
        LLMInvokeRequest(
            profile_id=profile_id,
            feature="codegen",
            system_prompt=request.system_prompt,
            user_prompt=request.user_prompt,
            model_id=str(status.get("model_id") or status.get("model") or "").strip(),
            temperature=request.temperature,
            max_tokens=request.max_tokens,
            allow_tool_calls_passthrough=True,
            timeout_seconds=None,
            retry_count=None,
        ),
        profile_service=LLMProfileService(
            settings_manager=settings_manager,
            read_secret=read_secret,
        ),
    )
    return CodegenResponse(
        text=response.text,
        profile_id=response.profile_id,
        model=response.model,
        usage=response.usage,
        cost_usd=response.cost_usd,
    )


__all__ = [
    "CodegenRequest",
    "CodegenResponse",
    "build_codegen_secret_reader",
    "get_codegen_status",
    "generate_codegen_text",
]
