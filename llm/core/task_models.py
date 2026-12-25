"""Explicit per-job model choices; never changes a shared role binding."""

from dataclasses import dataclass

from .catalog import LLMModelCatalogService
from .chatgpt import get_chatgpt_service
from .connections import LLMConnectionService
from .contracts import LLMProfile
from .errors import LLMModelNotAllowedError
from .lite_runtime import _validate_profile

# Explicit Images API contract additions to the installed LiteLLM catalog.
# Source: https://developers.openai.com/api/docs/guides/image-generation (2026-09-14).
# These describe capabilities, not a default model or provider selection.
OPENAI_IMAGE_MODELS = frozenset({"gpt-image-2.5-sunburst", "gpt-image-2.5-flare"})


@dataclass(frozen=True)
class TaskModel:
    profile_id: str
    model_id: str
    label: str
    accepts_images: bool
    generates_images: bool
    evidence: str


@dataclass(frozen=True)
class TaskModelCatalog:
    models: tuple[TaskModel, ...]
    failed_profiles: tuple[str, ...] = ()


def model_capabilities(model_id, metadata=None):
    """Project provider metadata plus the installed LiteLLM capability catalog."""
    from litellm import model_cost

    metadata = metadata if isinstance(metadata, dict) else {}
    canonical = str(metadata.get("model_canonical_name") or model_id)
    info = dict(
        model_cost.get(canonical)
        or model_cost.get(canonical.removeprefix("openai/"))
        or {}
    )
    if isinstance(metadata.get("model_info"), dict):
        info.update(metadata["model_info"])
    info.update(metadata)
    if canonical.removeprefix("openai/") in OPENAI_IMAGE_MODELS:
        info["mode"] = "image_generation"
    architecture = info.get("architecture")
    architecture = architecture if isinstance(architecture, dict) else {}
    input_modes = (
        architecture.get("input_modalities") or info.get("input_modalities") or ()
    )
    input_modes = input_modes if isinstance(input_modes, (list, tuple)) else ()
    return (
        (info.get("supports_vision") is True or "image" in input_modes)
        and info.get("mode") != "image_generation",
        info.get("mode") == "image_generation",
    )


def discover_task_models(
    profile_service, *, refresh=False, checkpoint=lambda: None
) -> TaskModelCatalog:
    connections = LLMConnectionService(profile_service=profile_service)
    rows = connections.list_available_models(role="agent", include_advanced=True)
    result = {}
    failures = []
    account_profiles = set()
    for row in rows:
        if row.source == "chatgpt_account":
            account_profiles.add(row.profile_id)
            state = get_chatgpt_service(profile_service.settings_manager).snapshot
            item = next(
                (item for item in state.models if item.id == row.model_id), None
            )
            accepts = bool(item and "image" in item.modalities)
            result[row.profile_id, row.model_id] = TaskModel(
                row.profile_id,
                row.model_id,
                row.display_label,
                accepts,
                False,
                "account_input_modalities; image output adapter unavailable",
            )
            continue
        accepts, generates = model_capabilities(row.model_id)
        result[row.profile_id, row.model_id] = TaskModel(
            row.profile_id,
            row.model_id,
            row.display_label,
            accepts,
            generates,
            "installed_litellm_catalog",
        )
    for profile in profile_service.list_profiles():
        if (
            profile.kind == "chatgpt"
            or not profile.enabled
            or any(key[0] == profile.id for key in result)
        ):
            continue
        try:
            _validate_profile(profile, profile_service.get_api_key(profile.id))
        except Exception:
            continue
        if profile.model:
            accepts, generates = model_capabilities(profile.model)
            result[profile.id, profile.model] = TaskModel(
                profile.id,
                profile.model,
                f"{profile.model} · {profile.label}",
                accepts,
                generates,
                "installed_litellm_catalog",
            )
    if refresh:
        catalog = LLMModelCatalogService(profile_service=profile_service)
        for profile_id in dict.fromkeys(
            model.profile_id
            for model in result.values()
            if model.profile_id not in account_profiles
        ):
            checkpoint()
            try:
                profile = profile_service.get_profile(profile_id)
                models = catalog.list_models(profile)
            except Exception:
                failures.append(profile_id)
                continue
            for model in models:
                accepts, generates = model_capabilities(model.id, model.metadata)
                result[profile.id, model.id] = TaskModel(
                    profile.id,
                    model.id,
                    f"{model.label} · {profile.label}",
                    accepts,
                    generates,
                    model.source,
                )
    checkpoint()
    return TaskModelCatalog(
        tuple(
            sorted(
                result.values(),
                key=lambda item: (
                    item.label.casefold(),
                    item.profile_id,
                    item.model_id,
                ),
            )
        ),
        tuple(failures),
    )


def freeze_task_profile(
    profile_service, selection: TaskModel, *, operation: str
) -> LLMProfile:
    if operation not in {"annotation", "generation"}:
        raise ValueError("Unknown image task")
    supported = (
        selection.accepts_images
        if operation == "annotation"
        else selection.generates_images
    )
    if not supported:
        raise LLMModelNotAllowedError(
            "The selected route does not support this image task"
        )
    profile = LLMConnectionService(
        profile_service=profile_service
    ).ensure_profile_for_id(selection.profile_id)
    if profile.kind == "chatgpt" and operation == "generation":
        raise LLMModelNotAllowedError(
            "This account transport does not return generated images"
        )
    return profile
