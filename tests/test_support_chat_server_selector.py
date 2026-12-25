"""Both chat views expose one route owner without changing application auth."""

from types import SimpleNamespace

import pytest

from auth.chat.server_route import initial_target
from auth.chat.session import SupportChatSession
from auth.chat.widget import DeveloperSupportChatWidget


@pytest.fixture
def chat_views(qtbot, monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr("auth.chat.server_route.has_backend_checkout", lambda: True)
    values = {}
    settings = SimpleNamespace(
        get_setting=lambda key, default=None: values.get(key, default),
        set_setting=lambda key, value: values.__setitem__(key, value) is None,
    )
    session = SupportChatSession(auth_manager=None, settings_manager=settings)
    monkeypatch.setattr(session.controller, "start_polling", lambda: None)
    first = DeveloperSupportChatWidget(auth_manager=None, settings_manager=settings, session=session)
    second = DeveloperSupportChatWidget(auth_manager=None, settings_manager=settings, session=session)
    qtbot.addWidget(first)
    qtbot.addWidget(second)
    first.show()
    second.show()
    try:
        yield session, first, second, values
    finally:
        first.cleanup()
        second.cleanup()
        session.cleanup()


def test_selecting_server_updates_both_views_and_preserves_draft(chat_views):
    session, first, second, values = chat_views
    first.message_edit.setPlainText("Draft for review")
    assert first.server_selector.currentData() == "remote"
    assert "screph.com" in first.mode_label.text()
    first.server_selector.setCurrentIndex(first.server_selector.findData("local"))
    assert session.controller.base_url == "https://127.0.0.1:8000"
    assert second.server_selector.currentData() == "local"
    assert "127.0.0.1:8000" in second.mode_label.text()
    assert session.draft.text == "Draft for review"
    assert session.scope_review_required
    assert first.review_scope_action.isVisible()
    assert not first.send_button.isEnabled()
    assert values["auth.support_chat.server_target"] == "local"


def test_route_controls_disable_for_inflight_requests(chat_views):
    session, first, second, _values = chat_views
    session.controller._set_busy(True)
    assert not first.server_selector.isEnabled()
    assert not second.server_selector.isEnabled()
    # A programmatic change must still pass through the session guard.
    first.server_selector.setCurrentIndex(first.server_selector.findData("local"))
    assert first.server_selector.currentData() == "remote"
    assert session.server_target == "remote"
    session.controller._set_busy(False)
    assert first.server_selector.isEnabled() and second.server_selector.isEnabled()


@pytest.mark.parametrize("target, value", [
    ("is_packaged_runtime", lambda **_kwargs: True),
    ("has_backend_checkout", lambda: False),
])
def test_chat_without_local_backend_hides_development_selector(chat_views, monkeypatch, target, value):
    session, first, second, values = chat_views
    assert first.server_selector.isVisible()
    monkeypatch.setattr(f"auth.chat.server_route.{target}", value)
    first.server_selector.sync()
    second.server_selector.sync()
    assert not first.server_selector.isVisible()
    assert not second.server_selector.isVisible()
    assert not session.set_server_target("local")
    # A preference saved by another checkout must not select the missing server.
    values["auth.support_chat.server_target"] = "local"
    settings = SimpleNamespace(get_setting=lambda key, default=None: values.get(key, default))
    assert initial_target(settings) == "remote"
