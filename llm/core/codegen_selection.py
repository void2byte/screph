"""Explicit Screph Code backend selection from the saved codegen role."""

from __future__ import annotations

from llm.core.profiles import LLMProfileService


VALID_CODEGEN_BACKENDS = frozenset({"codex", "openhands"})


def resolve_codegen_backend(settings_manager, preferred_backend: str = "") -> str:
    """Resolve a requested backend without importing either runtime SDK."""
    requested = str(preferred_backend or "").strip().lower()
    if not requested or requested == "auto":
        if settings_manager is not None and callable(
            getattr(settings_manager, "get_setting", None)
        ):
            requested = str(
                settings_manager.get_setting("codegen.agent_backend", "auto")
                or "auto"
            ).strip().lower()
        else:
            requested = "auto"
    if requested != "auto":
        if requested not in VALID_CODEGEN_BACKENDS:
            raise ValueError(f"Unsupported Codegen backend: {preferred_backend}")
        return requested

    if settings_manager is None or not callable(
        getattr(settings_manager, "get_setting", None)
    ):
        return "unavailable"

    from runtime.agent_hosts.codex.settings import selected_source
    if selected_source(settings_manager) == "opencodex":
        return "codex"

    service = LLMProfileService(settings_manager=settings_manager)
    selection = service.get_role_selection("codegen")
    profile_id = str(selection.profile_id or "").strip().lower()
    if not profile_id:
        return "unavailable"
    profile = service.get_profile(selection.profile_id)
    if profile.kind == "chatgpt":
        return "codex"
    if profile.kind in {"direct", "proxy"}:
        return "openhands"
    return "unavailable"


__all__ = ["VALID_CODEGEN_BACKENDS", "resolve_codegen_backend"]
