"""Resolve the explicitly selected connection without account/provider fallback."""

from dataclasses import asdict, replace
from hashlib import sha256
import json

from llm.core.access import direct_profile_requires_key
from llm.core.adapters.openhands import build_openhands_llm, openhands_provider_identity
from llm.core.catalog import LLMModelCatalogService
from llm.core.profiles import LLMProfileService

from ...chat.roles import llm_feature_for_role
from ..skill_scope import skill_project_path
from .errors import OpenHandsAgentError


def resolve_model(request, settings_manager, llm_type, *, context=None):
    binding = request.backend_context
    role = llm_feature_for_role(str(request.metadata.get("agent_role", {}).get("key") or ""),
                                str(request.invocation_context.get("competence") or ""))
    route = dict(request.metadata.get("task_model_route") or {}) or {
        "feature": role, "profile_id": binding.profile_id, "model_id": binding.model_id,
    }
    if not route.get("profile_id") or not route.get("model_id"):
        raise OpenHandsAgentError("model_required")
    service = LLMProfileService(settings_manager)
    try:
        profile = service.get_profile(route["profile_id"])
    except Exception as exc:
        raise OpenHandsAgentError("model_required") from exc
    if profile.kind == "chatgpt":
        raise OpenHandsAgentError("chatgpt_unsupported")
    model = route["model_id"]
    key = service.get_api_key(profile.id)
    if ((profile.kind == "proxy" and (not key or not profile.api_base))
            or (profile.kind == "direct" and direct_profile_requires_key(replace(profile, model=model)) and not key)):
        raise OpenHandsAgentError("credentials_required")
    canonical = ""
    try:
        models = LLMModelCatalogService(service).list_models(profile)
    except Exception:
        # Catalog discovery is optional for a saved/manual model. Failure must
        # not select another connection, nor block a server without /models.
        models = ()
    for item in models:
        if item.id == model:
            metadata = item.metadata or {}
            canonical = str(metadata.get("model_canonical_name") or metadata.get("canonical_model")
                            or metadata.get("canonical_model_name") or "")
            break
    llm = build_openhands_llm(llm_type, {**asdict(profile), "model": model},
                              api_key=key, usage_id="screph-agent", canonical_name=canonical)
    project = skill_project_path(request, context)
    project = binding.conversation.project_scope_path(project)
    # Models may change inside this connection. Changing its endpoint or identity
    # must never silently forward the native history to a different provider.
    scope = sha256(json.dumps([profile.id, profile.kind, profile.api_base, openhands_provider_identity(llm), project,
                                request.invocation_context.get("competence", "")]).encode()).hexdigest()
    return llm, route, scope
