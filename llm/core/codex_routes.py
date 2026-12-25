"""Resolve native Codex routes without coupling domain tools to a provider proxy."""

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from runtime.agent_hosts.codex.errors import CodexError
from runtime.agent_hosts.codex.provider import CodexProvider

REASONING_EFFORTS = ("low", "medium", "high")  # while nothing is known of the model


@dataclass(frozen=True)
class CodexRoute:
    source: str
    executable: Path
    home: Path
    model: object
    identity: str
    provider: CodexProvider | None = None
    inherit_user_config: bool = False

    @property
    def model_provider(self):
        return self.provider.name if self.provider else "openai"

    @property
    def connect_arguments(self):
        result = {"executable": self.executable, "home": self.home}
        if self.provider:
            result["provider"] = self.provider
        if self.inherit_user_config:
            result["inherit_user_config"] = True
        return result


def resolve_route(settings, *, source="chatgpt", model_id="", cancelled=None):
    if source in {"", "chatgpt"}:
        from .chatgpt import get_chatgpt_service

        account = get_chatgpt_service(settings)
        state = account.require_account(cancelled=cancelled)
        model_id = model_id or _chatgpt_profile_model(settings)
        model_id = model_id or next((m.id for m in state.models if m.default), "")
        model = next((m for m in state.models if m.id == model_id), None)
        if model is None:
            raise CodexError("Select an available ChatGPT model", code="model_unavailable")
        return CodexRoute("chatgpt", account.executable, account.home, model, state.email,
                          inherit_user_config=account.inherit_user_config)
    if source != "opencodex":
        raise CodexError("Unknown Codex connection", code="model_unavailable")
    from runtime.agent_hosts.opencodex.client import OpenCodexConnection
    from runtime.agent_hosts.opencodex.service import ensure_started
    from runtime.dependencies import codex
    from utils.app_paths import get_runtime_file

    connection = OpenCodexConnection(settings)
    if connection.managed:
        ensure_started(cancelled=cancelled)
    key, revision = connection.credential()
    models = connection.discover(cancelled=cancelled)
    model = next((m for m in models if m.id == model_id), None)
    if model is None:
        raise CodexError("Select an available OpenCodex provider/model", code="model_unavailable")
    identity = sha256(json.dumps([connection.base_url, revision, connection.managed]).encode()).hexdigest()
    home = get_runtime_file("agents", "opencodex", "codex", identity).resolve()
    return CodexRoute("opencodex", codex.selected_executable(settings), home, model,
                      identity + ":" + model.provider, CodexProvider(connection.base_url, revision, key))


def reasoning_effort(model, wanted: str) -> str:
    """How deep a turn reasons: as the person chose, or as the model does by itself when it has no such depth."""
    offered = getattr(model, "reasoning_efforts", ()) or REASONING_EFFORTS
    return wanted if wanted in offered else getattr(model, "default_effort", "") or offered[0]


def offered_reasoning_efforts(settings) -> tuple[str, ...]:
    """The depths of the model with which new dialogues begin, as far as Codex has told them already."""
    from runtime.agent_hosts.codex.settings import selected_source
    from .chatgpt import get_chatgpt_service

    try:
        if selected_source(settings) != "chatgpt":
            return REASONING_EFFORTS
        wanted = _chatgpt_profile_model(settings)
        models = get_chatgpt_service(settings).snapshot.models
    except (CodexError, ValueError):  # An unusable connection: a turn says so, a list to choose from does not.
        return REASONING_EFFORTS
    model = next((m for m in models if (m.id == wanted if wanted else m.default)), None)
    return model.reasoning_efforts if model is not None and model.reasoning_efforts else REASONING_EFFORTS


def _chatgpt_profile_model(settings):
    """Honor the account's saved model before its remote catalog default."""
    from .chatgpt import CHATGPT_PROFILE_ID
    from .errors import LLMNotConfiguredError
    from .profiles import LLMProfileService

    profiles = settings.get_setting("llm.profiles", {})
    if not isinstance(profiles, dict):
        raise CodexError("Invalid ChatGPT profile configuration", code="model_unavailable")
    if CHATGPT_PROFILE_ID not in profiles:
        return ""
    try:
        profile = LLMProfileService(settings).get_profile(CHATGPT_PROFILE_ID)
    except LLMNotConfiguredError as exc:
        raise CodexError("ChatGPT profile is unavailable", code="model_unavailable") from exc
    if profile.kind != "chatgpt":
        raise CodexError("Invalid ChatGPT profile kind", code="model_unavailable")
    return profile.model
