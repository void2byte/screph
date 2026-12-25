"""Native Agent and Code must not bypass the saved account model."""

from types import SimpleNamespace

import pytest

from llm.core.chatgpt import CHATGPT_PROFILE_ID, ChatGPTModel
from llm.core.codex_routes import REASONING_EFFORTS, offered_reasoning_efforts, reasoning_effort, resolve_route
from llm.core.contracts import LLMProfile
from llm.core.profiles import LLMProfileService
from runtime.agent_hosts.codex.errors import CodexError
from test_codex_windows import Settings


@pytest.fixture
def account(monkeypatch, tmp_path):
    models = (
        ChatGPTModel("server-default", "Default", ("text", "image"), True),
        ChatGPTModel("preferred", "Preferred", ("text", "image")),
        ChatGPTModel("explicit", "Explicit", ("text", "image")),
    )
    state = SimpleNamespace(models=models, email="fixture-account")
    service = SimpleNamespace(
        executable=tmp_path / "codex.exe", home=tmp_path, inherit_user_config=False,
        require_account=lambda **kwargs: state,
    )
    monkeypatch.setattr("llm.core.chatgpt.get_chatgpt_service", lambda settings: service)
    return service


def configured_settings(model="preferred", *, enabled=True):
    settings = Settings()
    LLMProfileService(settings).save_profile(LLMProfile(
        CHATGPT_PROFILE_ID, "ChatGPT", "chatgpt", model, enabled=enabled,
    ))
    return settings


def test_a_depth_the_model_does_not_have_gives_way_to_its_own():
    model = ChatGPTModel("m", "M", ("text",), True, ("medium", "xhigh"), "medium")
    assert reasoning_effort(model, "xhigh") == "xhigh"
    assert reasoning_effort(model, "low") == "medium"
    unknown = ChatGPTModel("m", "M", ("text",))  # Codex told no depths
    assert reasoning_effort(unknown, "high") == "high" and reasoning_effort(unknown, "xhigh") == "low"


def test_the_offered_depths_are_those_of_the_saved_model(account):
    account.snapshot = SimpleNamespace(models=(
        ChatGPTModel("server-default", "Default", ("text",), True, ("low", "high")),
        ChatGPTModel("preferred", "Preferred", ("text",), False, ("minimal", "xhigh"))))
    assert offered_reasoning_efforts(configured_settings()) == ("minimal", "xhigh")
    assert offered_reasoning_efforts(Settings()) == ("low", "high")
    assert offered_reasoning_efforts(configured_settings("not in the list")) == REASONING_EFFORTS
    account.snapshot.models = ()  # nobody has asked Codex yet
    assert offered_reasoning_efforts(configured_settings()) == REASONING_EFFORTS
    proxy = configured_settings()
    proxy.set_setting("codex_agent.source", "opencodex")
    assert offered_reasoning_efforts(proxy) == REASONING_EFFORTS


def test_an_unusable_connection_still_offers_depths_to_choose_from(account):
    account.snapshot = SimpleNamespace(models=(ChatGPTModel("server-default", "Default", ("text",), True, ("xhigh",)),))
    unknown = Settings()
    unknown.set_setting("codex_agent.source", "unknown")
    for settings in (configured_settings(enabled=False), unknown):
        assert offered_reasoning_efforts(settings) == REASONING_EFFORTS


def test_unselected_native_model_uses_saved_account_choice(account):
    route = resolve_route(configured_settings())
    assert route.model.id == "preferred"
    assert route.home == account.home


def test_explicit_conversation_model_takes_precedence(account):
    assert resolve_route(configured_settings(), model_id="explicit").model.id == "explicit"


def test_shared_profile_policy_is_captured_for_agent_and_code(account):
    account.inherit_user_config = True
    route = resolve_route(configured_settings())
    account.inherit_user_config = False
    assert route.connect_arguments["inherit_user_config"] is True


@pytest.mark.parametrize("settings", [Settings(), configured_settings("")])
def test_remote_default_only_when_no_model_is_configured(account, settings):
    assert resolve_route(settings).model.id == "server-default"


@pytest.mark.parametrize("settings", [
    configured_settings("no-longer-available"),
    configured_settings(enabled=False),
])
def test_unavailable_saved_choice_never_falls_back_to_remote_default(account, settings):
    with pytest.raises(CodexError) as caught:
        resolve_route(settings)
    assert caught.value.code == "model_unavailable"


@pytest.mark.parametrize("payload", [None, [], {CHATGPT_PROFILE_ID: []},
    {CHATGPT_PROFILE_ID: {"kind": "direct", "model": "preferred"}},
])
def test_invalid_saved_profile_never_falls_back(account, payload):
    settings = Settings()
    settings.set_setting("llm.profiles", payload)
    with pytest.raises(CodexError) as caught:
        resolve_route(settings)
    assert caught.value.code == "model_unavailable"
