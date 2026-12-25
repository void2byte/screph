from __future__ import annotations

from ui_common import notifications

import asyncio
from contextlib import nullcontext
import logging
import os
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from llm.core.chatgpt import ChatGPTAccountService, CHATGPT_PROFILE_ID
from runtime.agent_hosts.codex.rpc import CodexRpcClient
from llm.core.chatgpt_runtime import invoke_chatgpt
from llm.core.connections import LLMConnectionService
from llm.core.contracts import LLMInvokeRequest, LLMProfile
from llm.core.errors import LLMCancelledError, LLMError, LLMModelNotAllowedError
from llm.core.profiles import LLMProfileService
from llm.core.router import LLMRuntimeRouter
from llm.core.usage import LLMUsageStore
from settings_core.stores import get_nested, set_nested


class Settings:
    def __init__(self):
        self.data = {}

    def get_setting(self, key, default=None, **kwargs):
        return get_nested(self.data, key, default)

    def set_setting(self, key, value):
        set_nested(self.data, key, value)
        return True


@pytest.fixture
def account_factory(tmp_path, monkeypatch):
    from runtime.dependencies import codex
    from runtime.dependencies.codex_discovery import CodexDiscovery, CodexInstallation

    services = []
    monkeypatch.setattr(codex, "probe", lambda _executable: "0.159.2")
    monkeypatch.setattr(codex, "runtime_lock", nullcontext)
    monkeypatch.setattr("runtime.dependencies.codex_widget.discover_installation", lambda *args, **kwargs:
                        CodexDiscovery(CodexInstallation(sys.executable, "0.159.2", "custom")))

    def create(mode="ready"):
        def factory(command, *, cwd, env, server_requests):
            assert env["CODEX_HOME"] != os.environ.get("CODEX_HOME")
            assert "OPENAI_API_KEY" not in env
            assert "cli_auth_credentials_store=\"keyring\"" in command
            env["SCREPH_CODEX_TEST_MODE"] = mode
            return CodexRpcClient([sys.executable, str(Path(__file__).parent / "fixtures/codex_account_server.py")],
                                  cwd=cwd, env=env, server_requests=server_requests)
        service = ChatGPTAccountService(home=tmp_path / str(len(services)), executable=sys.executable,
                                        client_factory=factory)
        services.append(service)
        return service

    yield create
    from runtime.agent_hosts.codex.service import shutdown_idle
    for service in services:
        client = service._client
        host = client._client.host if client is not None else None
        service.close()
        shutdown_idle()
        if host is not None:
            assert host.rpc._process.poll() is not None
            assert not host.rpc._reader.is_alive()


def profile():
    return LLMProfile(CHATGPT_PROFILE_ID, "ChatGPT", "chatgpt", "account-vision", timeout_seconds=5)


def test_quota_countdown_updates_cached_limits_without_account_io(account_factory, monkeypatch, qtbot):
    from llm.core.chatgpt import ChatGPTLimit, ChatGPTState
    from llm.ui.chatgpt_connection import ChatGPTConnectionCard

    now = [2_000_000_000]
    monkeypatch.setattr("llm.ui.chatgpt_connection.time.time", lambda: now[0])
    service = account_factory()
    service._state = ChatGPTState(status="ready", limits=(
        ChatGPTLimit("Codex", 25, 300, now[0] + 3600),
        ChatGPTLimit("Codex", 40, 10080, None),
        ChatGPTLimit("Other", 105, 0, now[0] - 1),
    ))
    monkeypatch.setattr(service, "refresh", lambda **kwargs: pytest.fail("Countdown must not request account data"))
    card = ChatGPTConnectionCard(Settings(), account_service=service)
    qtbot.addWidget(card)
    card.show()
    qtbot.waitUntil(lambda: not card.runtime_card.controller.jobs.is_running)
    assert card._timer.isActive()
    assert "осталось 75%" in card.limits_label.text()
    assert "до сброса 1 ч 0 мин" in card.limits_label.text()
    assert "осталось 60%" in card.limits_label.text()
    assert "время до сброса неизвестно" in card.limits_label.text()
    assert "осталось 0%" in card.limits_label.text()
    now[0] += 3590
    card._poll()
    assert "до сброса менее минуты" in card.limits_label.text()
    now[0] += 10
    card._poll()
    assert "срок сброса наступил" in card.limits_label.text()
    assert "осталось 75%" in card.limits_label.text()  # Do not invent replenished quota.
    card.hide()
    assert not card._timer.isActive()
    service._state = ChatGPTState(status="ready", limits_error="unavailable")
    card._poll()
    assert card.limits_label.text() == "Данные о лимитах пока недоступны."


def request(**kwargs):
    return LLMInvokeRequest(CHATGPT_PROFILE_ID, "test", "Use supplied input", "A fixture request", **kwargs)


def test_account_card_shows_credit_path_and_opens_usage_page(account_factory, monkeypatch, qtbot):
    from llm.core.chatgpt import ChatGPTState
    from llm.core.chatgpt_usage import ChatGPTCreditUsage
    from llm.ui.chatgpt_connection import ChatGPTConnectionCard
    from PySide6.QtGui import QDesktopServices
    service = account_factory()
    service._state = ChatGPTState(status="ready", ordinary_usage_allowed=False,
        credit_usage=ChatGPTCreditUsage(True, False, "60698.8051250000", False, "rate_limit_reached"))
    card = ChatGPTConnectionCard(Settings(), account_service=service)
    qtbot.addWidget(card)
    assert "60698.8051250000" in card.limits_label.text()
    assert "продолжить за кредиты" in card.limits_label.text()
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    card.usage_button.click()
    assert opened == ["https://chatgpt.com/codex/settings/usage"]


def test_account_browser_device_cancel_and_logout(account_factory):
    service = account_factory("login")
    assert service.refresh().status == "signed_out"
    state = service.start_login(device=True)
    assert state.user_code == "TEST-CODE" and state.login_id == "login-1"
    assert service.cancel_login().status == "signed_out"
    state = service.start_login()
    assert state.login_url.startswith("https://auth.openai.com/")
    service.client()._client.host.rpc.request("test/loginComplete")
    state = service.refresh()
    assert state.authenticated and state.plan == "plus"
    assert [model.id for model in state.models] == ["account-vision", "account-text"]
    assert [(model.reasoning_efforts, model.default_effort) for model in state.models] == [
        (("low", "xhigh"), "low"), ((), "")]
    assert [limit.used_percent for limit in state.limits] == [25, 40]
    assert service.logout().status == "signed_out"
    assert not service.refresh().models
    assert not (service.home / "auth.json").exists()


def test_login_completion_before_rpc_response_and_untrusted_url(account_factory):
    service = account_factory("early_login")
    state = service.start_login()
    assert state.refresh_needed and not state.login_id
    service = account_factory("bad_url")
    with pytest.raises(LLMError, match="Invalid ChatGPT login URL"):
        service.start_login()
    assert not service.snapshot.login_url


@pytest.mark.parametrize("image_count", (1, 2))
def test_inference_image_schema_stream_and_usage(account_factory, tmp_path, image_count):
    service = account_factory()
    from PIL import Image
    image_path = tmp_path / "input.png"
    Image.new("RGB", (2, 2)).save(image_path)
    deltas = []
    schema = {"type": "object", "properties": {"answer": {"type": "string"}},
              "required": ["answer"], "additionalProperties": False}
    attachments = {"image_path": str(image_path)} if image_count == 1 else {"image_paths": (str(image_path), str(image_path))}
    response = invoke_chatgpt(service, request(
        **attachments, stream=True, on_stream_delta=deltas.append,
        response_format={"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}},
    ), profile(), "account-vision")
    assert response.text == '{"answer":"ok"}' == "".join(deltas)
    assert response.usage.total_tokens == 30 and response.usage.cache_read_tokens == 5
    assert response.cost_usd is None and response.image_sent
    sent = service.client()._client.host.rpc.request("test/requests")["requests"]
    turn = next(row["params"] for row in sent if row["method"] == "turn/start")
    assert turn["outputSchema"] == schema
    assert turn["input"][1] == {"type": "localImage", "path": str(image_path.resolve())}
    assert len(turn["input"]) == image_count + 1
    assert sent[-2]["method"] == "thread/unsubscribe"


@pytest.mark.parametrize("mode,code", [("limit", "rate_limited"), ("tool", "unsupported_capability"),
                                     ("crash", "runtime_disconnected")])
def test_inference_errors_never_switch_provider(account_factory, mode, code):
    service = account_factory(mode)
    with pytest.raises(LLMError) as failure:
        invoke_chatgpt(service, request(), profile(), "account-vision")
    assert failure.value.code == code
    assert "sensitive provider text" not in str(failure.value)


def test_inference_cancellation_interrupts_exact_turn(account_factory, monkeypatch):
    service = account_factory("wait")
    cancelled = threading.Event()
    rpc = service.client()._client.host.rpc
    original_request = rpc.request

    def cancel_started_turn(method, *args, **kwargs):
        response = original_request(method, *args, **kwargs)
        if method == "turn/start":
            cancelled.set()
        return response

    monkeypatch.setattr(rpc, "request", cancel_started_turn)
    with pytest.raises(LLMCancelledError):
        invoke_chatgpt(service, request(cancel_requested=cancelled.is_set), profile(), "account-vision")
    sent = service.client()._client.host.rpc.request("test/requests")["requests"]
    interrupt = next(row for row in sent if row["method"] == "turn/interrupt")
    assert interrupt["params"] == {"threadId": "thread-1", "turnId": "turn-1"}


def test_router_role_persistence_and_verified_catalog(account_factory, monkeypatch, tmp_path):
    service = account_factory()
    service.refresh()
    settings = Settings()
    secret_reads = []
    profiles = LLMProfileService(settings, read_secret=lambda key, default: secret_reads.append(key) or default)
    profiles.save_profile(profile())
    profiles.set_role_selection("agent", CHATGPT_PROFILE_ID, "account-text")
    profiles.set_role_selection("codegen", CHATGPT_PROFILE_ID, "account-text")
    assert profiles.get_role_selection("codegen").model_id == "account-text"
    with pytest.raises(ValueError, match="Unknown LLM role"):
        profiles.set_role_selection("assistant", CHATGPT_PROFILE_ID, "account-text")
    monkeypatch.setattr("llm.core.router.get_chatgpt_service", lambda _settings: service)
    monkeypatch.setattr("llm.core.connections.get_chatgpt_service", lambda _settings: service)
    usage = LLMUsageStore(tmp_path / "usage.jsonl")
    response = LLMRuntimeRouter(profiles, usage).invoke(replace(request(), feature="agent", profile_id=""))
    assert response.model == "account-text"
    assert secret_reads == []
    assert usage.tail(limit=1)[0]["cost_usd"] is None
    connections = LLMConnectionService(profiles)
    rows = connections.list_available_models(role="cv")
    assert [row.model_id for row in rows if row.connection_id == "chatgpt"] == ["account-vision"]
    assert {row.model_id for row in connections.list_available_models(role="codegen")
            if row.connection_id == "chatgpt"} == {"account-text", "account-vision"}
    service.logout()
    assert not [row for row in connections.list_available_models(role="test") if row.connection_id == "chatgpt"]


def test_unavailable_model_or_image_capability_is_explicit(account_factory):
    service = account_factory()
    with pytest.raises(LLMModelNotAllowedError):
        invoke_chatgpt(service, request(), profile(), "removed-model")
    with pytest.raises(LLMModelNotAllowedError, match="images"):
        invoke_chatgpt(service, request(image_path="not-read.png"), profile(), "account-text")


def test_async_cancel_waits_for_turn_cleanup(account_factory, monkeypatch, tmp_path):
    service = account_factory("wait")
    started = threading.Event()
    rpc = service.client()._client.host.rpc
    original_request = rpc.request

    def observe_started_turn(method, *args, **kwargs):
        response = original_request(method, *args, **kwargs)
        if method == "turn/start":
            started.set()
        return response

    monkeypatch.setattr(rpc, "request", observe_started_turn)
    profiles = LLMProfileService(Settings())
    profiles.save_profile(profile())
    monkeypatch.setattr("llm.core.router.get_chatgpt_service", lambda _settings: service)
    router = LLMRuntimeRouter(profiles, LLMUsageStore(tmp_path / "usage.jsonl"))

    async def run():
        task = asyncio.create_task(router.ainvoke(request()))
        assert await asyncio.to_thread(started.wait, 5), "Fixture turn did not start"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    sent = service.client()._client.host.rpc.request("test/requests")["requests"]
    assert any(row["method"] == "turn/interrupt" for row in sent)


@pytest.mark.parametrize("device", [False, True])
def test_settings_login_model_selection_limits_and_logout(account_factory, monkeypatch, qtbot, tmp_path, device):
    from PySide6.QtCore import Qt, QTranslator
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QApplication
    import gui.llm_settings_tab as tab_module
    import llm.ui.chatgpt_connection as card_module
    import llm.ui.llm_test_window as test_window_module

    service = account_factory("login")
    settings = Settings()
    monkeypatch.setattr(card_module, "get_chatgpt_service", lambda _settings: service)
    monkeypatch.setattr("llm.core.connections.get_chatgpt_service", lambda _settings: service)
    monkeypatch.setattr("llm.core.profiles.read_profile_secret", lambda _key, default="": default)
    monkeypatch.setattr(tab_module, "_CONFIG_AVAILABLE", False)
    monkeypatch.setattr(tab_module, "_SECRETS_AVAILABLE", False)
    monkeypatch.setattr(tab_module, "is_codegen_mode_available", lambda: False)
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    tab = tab_module.LLMSettingsTab(settings)
    qtbot.addWidget(tab)
    tab.resize(1000, 900)
    tab.show()
    card = tab.chatgpt_card.account
    qtbot.waitUntil(lambda: card.account_state.status == "signed_out" and not card._jobs.is_running)
    qtbot.mouseClick(card.device_button if device else card.login_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: card.account_state.status == "login_pending" and not card._jobs.is_running)
    assert opened == ["https://auth.openai.com/codex/device" if device
                      else "https://auth.openai.com/authorize?state=fixture"]
    if device:
        assert "TEST-CODE" in card.status_label.text()
    assert settings.data["runtime_dependencies"]["components"]["codex.runtime"]["enabled"]
    assert settings.data["runtime_dependencies"]["components"]["codex.runtime"]["custom_path"] == sys.executable
    assert not card.runtime_card.advanced.isVisible()
    assert not card.login_button.isEnabled() and card.cancel_button.isVisible()
    service.client()._client.host.rpc.request("test/loginComplete")
    qtbot.waitUntil(lambda: card.account_state.authenticated and tab.agent_task_model_combo.count() == 3)
    assert "75%" in card.limits_label.text() and "60%" in card.limits_label.text()
    combo = tab.agent_task_model_combo
    index = next(index for index in range(combo.count()) if combo.itemData(index).get("model_id") == "account-text")
    combo.setCurrentIndex(index)
    selection = tab.profile_service.get_role_selection("agent")
    assert selection.profile_id == CHATGPT_PROFILE_ID and selection.model_id == "account-text"
    assert "chatgpt" not in tab._connection_rows  # The account has a dedicated card, no API-key field.
    assert "openai" in tab._connection_rows
    monkeypatch.setattr(test_window_module, "_load_json_secret", lambda _key, default: default)
    tab.profile_service.save_profile(LLMProfile("fixture_api", "API fixture", "direct", "openai/fixture"))
    test_window = test_window_module.LLMTestWindow(tab)
    qtbot.addWidget(test_window)
    test_combo = test_window.test_model_combo
    test_combo.setCurrentIndex(test_combo.findData({"profile_id": CHATGPT_PROFILE_ID, "model_id": "account-text"}))
    assert test_window._get_profile_and_model_for_test() == (CHATGPT_PROFILE_ID, "account-text")
    assert tab.grab().save(str(tmp_path / "chatgpt-settings.png"))
    app = QApplication.instance()
    for locale, label in (("en_US", "Sign in to ChatGPT"), ("zh_CN", "登录 ChatGPT")):
        translator = QTranslator()
        assert translator.load(str(Path(__file__).resolve().parents[1] / "i18n" / f"{locale}_auto.qm"))
        app.installTranslator(translator)
        try:
            app.processEvents()
            assert card.login_button.text() == label
            assert ("75% remaining" if locale == "en_US" else "剩余 75%") in card.limits_label.text()
            assert tab.profile_service.get_role_selection("agent") == selection
        finally:
            app.removeTranslator(translator)
            app.processEvents()
    tab.retranslate_ui()
    assert tab.profile_service.get_role_selection("agent") == selection
    qtbot.mouseClick(card.logout_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not card.account_state.authenticated and not card._jobs.is_running)
    assert tab.profile_service.get_role_selection("agent") == selection
    assert "account-text" in combo.currentText()  # Preserve unavailable selection, no provider switch.
    assert test_window._get_profile_and_model_for_test() == (CHATGPT_PROFILE_ID, "account-text")
    assert "Недоступная модель" in test_combo.currentText()
    card._timer.stop()


def test_discovered_runtime_failure_is_visible_and_logged(account_factory, monkeypatch, qtbot, caplog):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox
    from llm.ui.chatgpt_connection import ChatGPTConnectionCard

    service = account_factory("login")
    monkeypatch.setattr("llm.ui.chatgpt_connection.get_chatgpt_service", lambda settings: service)
    alerts = []
    monkeypatch.setattr(notifications, "warning", lambda parent, title, text: alerts.append((parent, text)))
    card = ChatGPTConnectionCard(Settings())
    qtbot.addWidget(card)
    card.show()
    qtbot.waitUntil(lambda: card.login_button.isEnabled())
    assert not alerts  # The automatic account check only updates the status label.
    from runtime.dependencies import codex
    def removed_runtime(path):
        raise codex.CodexRuntimeError("The detected executable was removed.")
    monkeypatch.setattr(codex, "probe", removed_runtime)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="llm.ui.chatgpt_connection"):
        qtbot.mouseClick(card.login_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(alerts) == 1)
    assert alerts == [(card, card._error_message("runtime_unavailable"))]
    assert alerts[0][1] in card.status_label.text()
    assert "operation started" in caplog.text and "code=runtime_unavailable" in caplog.text
    assert card.login_button.isEnabled()


def test_login_waits_for_shared_runtime_job(account_factory, monkeypatch, qtbot):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QDesktopServices
    from llm.ui.chatgpt_connection import ChatGPTConnectionCard
    from runtime.dependencies import codex

    service = account_factory("login")
    service.refresh()
    settings = Settings()
    cards = [ChatGPTConnectionCard(settings, account_service=service) for _ in range(2)]
    for card in cards:
        qtbot.addWidget(card)
        card.show()
    first, second = cards
    qtbot.waitUntil(lambda: first.login_button.isEnabled() and second.login_button.isEnabled())
    started = threading.Event()

    def install(**kwargs):
        started.set()
        while not kwargs["cancelled"]():
            threading.Event().wait(0.01)

    monkeypatch.setattr(codex, "install", install)
    monkeypatch.setattr("llm.core.chatgpt.release_idle_chatgpt_runtimes", lambda: None)
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    qtbot.mouseClick(first.runtime_card.advanced_toggle, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(first.runtime_card.install_button, Qt.MouseButton.LeftButton)
    try:
        qtbot.waitUntil(started.is_set)
        assert not second.login_button.isEnabled() and not second.device_button.isEnabled()
        assert second.status_label.text() == second.tr("Подготовка Codex…")
    finally:
        qtbot.mouseClick(first.runtime_card.cancel_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: not first.runtime_card.controller.jobs.is_running)
    assert second.login_button.isEnabled()
    qtbot.mouseClick(second.login_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: bool(opened))
    assert opened == ["https://auth.openai.com/authorize?state=fixture"]


def test_missing_codex_disables_login_until_search_finds_it(account_factory, monkeypatch, qtbot):
    from PySide6.QtCore import Qt
    from llm.ui.chatgpt_connection import ChatGPTConnectionCard
    from runtime.dependencies.codex_discovery import CodexDiscovery, CodexInstallation

    service = account_factory("login")
    results = iter([CodexDiscovery(error_code="runtime_unavailable"),
                    CodexDiscovery(CodexInstallation(sys.executable, "0.159.2", "custom"))])
    monkeypatch.setattr("runtime.dependencies.codex_widget.discover_installation", lambda *args, **kwargs: next(results))
    card = ChatGPTConnectionCard(Settings(), account_service=service)
    qtbot.addWidget(card)
    card.show()
    qtbot.waitUntil(lambda: card.runtime_card.controller.discovery is not None and not card.runtime_card.controller.jobs.is_running)
    assert not card.login_button.isEnabled() and not card.device_button.isEnabled()
    assert card.runtime_card.advanced.isHidden()
    assert card.runtime_card.install_button.isVisible()
    assert card.runtime_card.browse_button.isVisible()
    qtbot.mouseClick(card.runtime_card.search_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: card.login_button.isEnabled())
    assert card.device_button.isEnabled() and not card.runtime_card.advanced.isVisible()
    assert card.runtime_card.path.text() == sys.executable


def test_browser_failure_is_visible_and_retry_clears_error(account_factory, monkeypatch, qtbot, caplog):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QMessageBox
    from llm.ui.chatgpt_connection import ChatGPTConnectionCard

    service = account_factory("login")
    opened, alerts = [], []
    monkeypatch.setattr(QDesktopServices, "openUrl",
                        lambda url: opened.append(url.toString()) or len(opened) > 1)
    monkeypatch.setattr(notifications, "warning", lambda parent, title, text: alerts.append(text))
    card = ChatGPTConnectionCard(Settings(), account_service=service)
    qtbot.addWidget(card)
    card.show()
    qtbot.waitUntil(lambda: card.account_state.status == "signed_out" and not card._jobs.is_running)
    qtbot.mouseClick(card.login_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: len(alerts) == 1)
    assert alerts[0] in card.status_label.text()
    assert "code=browser_failed" in caplog.text
    assert "auth.openai.com" not in caplog.text and "state=fixture" not in caplog.text
    qtbot.mouseClick(card.open_button, Qt.MouseButton.LeftButton)
    assert len(opened) == 2 and len(alerts) == 1
    assert alerts[0] not in card.status_label.text()
    assert card.account_state.status == "login_pending"


def test_version_gate_and_closed_process(account_factory, monkeypatch):
    from runtime.dependencies import codex

    service = account_factory()
    def incompatible_runtime(_executable):
        raise codex.CodexRuntimeError("Codex 0.159.x is required.", "runtime_incompatible")

    monkeypatch.setattr(codex, "probe", incompatible_runtime)
    with pytest.raises(LLMError) as error:
        service.refresh()
    assert error.value.code == "runtime_incompatible"
    assert not service.snapshot.authenticated


def test_malformed_rpc_error_does_not_expose_provider_payload(account_factory):
    service = account_factory("invalid_error")
    with pytest.raises(LLMError) as error:
        service.refresh()
    assert error.value.code == "protocol_error"
    assert "sensitive provider text" not in str(error.value)
    assert not service.snapshot.authenticated
