import sys
import types

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication

from ai_agent.chat.transcript import allows_demonstration_link, transcript_messages
from ai_agent.chat.demo_links import scenario_id_from_url
from ai_agent.ui.demo_links import DemonstrationLinkHandler
from ui_common.agent_chat.rendering import TranscriptMessage, render_message_html
from ui_common.agent_chat.transcript_view import ChatTranscriptView


class Settings:
    def __init__(self):
        self.values = {"ai_agent.enabled": True}

    def get_setting(self, key, default=None, expected_type=None):
        return self.values.get(key, default)


def _render(message):
    projected = transcript_messages([message])[0]
    return render_message_html(
        projected, QApplication.palette(), allowed_link=allows_demonstration_link
    )


def test_a_message_without_words_has_no_empty_bubble(qtbot):
    shown = [render_message_html(TranscriptMessage("1", "user", "Вы", text), QApplication.palette())
             for text in ("Сдвинь", "")]
    assert ["<table" in html for html in shown] == [True, False]


def test_assistant_demo_markdown_links_are_allowlisted_and_escaped(qtbot):
    html = _render(
        {
            "role": "assistant",
            "content": (
                "[Start](screph-demo:demo.canvas-project) "
                "<b>safe</b> [bad](screph-demo:unknown)"
            ),
        }
    )

    assert "screph-demo:demo.canvas-project" in html
    assert "Start" in html
    assert "&lt;b&gt;safe&lt;/b&gt;" in html
    assert "bad" in html
    assert "href=\"screph-demo:unknown\"" not in html
    assert "href='screph-demo:unknown'" not in html


def test_non_assistant_demo_markdown_remains_plain_escaped_text(qtbot):
    html = _render(
        {"role": "user", "content": "[Start](screph-demo:demo.canvas-project)"}
    )

    assert "href='screph-demo:demo.canvas-project'" not in html
    assert "[Start](screph-demo:demo.canvas-project)" in html


def test_demo_link_handler_launches_known_id_without_confirmation(monkeypatch):
    calls = []
    module = types.ModuleType("ai_agent.adapters.demonstrations")
    module.launch_demonstration = lambda scenario_id, settings: calls.append(
        (scenario_id, settings)
    )
    monkeypatch.setitem(sys.modules, "ai_agent.adapters.demonstrations", module)
    errors = []
    settings = Settings()
    handler = DemonstrationLinkHandler(settings, errors.append)

    handler.open_url(QUrl("screph-demo:demo.canvas-project"))

    assert calls == [("demo.canvas-project", settings)]
    assert errors == []


def test_demo_link_handler_ignores_unknown_and_external_urls(monkeypatch):
    imported = []
    real_import = __import__

    def tracking_import(name, *args, **kwargs):
        if name == "ai_agent.adapters.demonstrations":
            imported.append(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", tracking_import)
    errors = []
    handler = DemonstrationLinkHandler(object(), errors.append)

    handler.open_url(QUrl("screph-demo:unknown"))
    handler.open_url(QUrl("https://example.com"))

    assert imported == []
    assert errors == []


def test_text_browser_click_dispatches_only_the_local_demo_anchor(qtbot, monkeypatch):
    calls = []
    module = types.ModuleType("ai_agent.adapters.demonstrations")
    module.launch_demonstration = lambda scenario_id, settings: calls.append(
        (scenario_id, settings)
    )
    monkeypatch.setitem(sys.modules, "ai_agent.adapters.demonstrations", module)
    browser = ChatTranscriptView()
    qtbot.addWidget(browser)
    browser.set_allowed_link(allows_demonstration_link)
    settings = Settings()
    handler = DemonstrationLinkHandler(settings, lambda message: None, browser)
    browser.content_link_activated.connect(handler.open_url)

    browser.anchorClicked.emit(QUrl("screph-demo:demo.canvas-project"))
    browser.anchorClicked.emit(QUrl("https://example.com"))
    browser.anchorClicked.emit(QUrl("screph-chat:copy/absent"))

    assert calls == [("demo.canvas-project", settings)]
    assert not browser.openLinks()
    assert not browser.openExternalLinks()


def test_rendering_history_does_not_launch_and_disabled_click_is_blocked(monkeypatch, qtbot):
    from ai_agent.adapters import demonstrations

    calls = []
    monkeypatch.setattr(demonstrations, "launch_demonstration", lambda *args: calls.append(args))
    text = "[Посмотреть](screph-demo:demo.program-overview)"
    for _ in range(2):
        assert "screph-demo:demo.program-overview" in _render({"role": "assistant", "content": text})
    assert calls == []
    settings = Settings()
    errors = []
    handler = DemonstrationLinkHandler(settings, errors.append)
    settings.values["ai_agent.competencies.demonstrations.enabled"] = False
    handler.open_url(QUrl("screph-demo:demo.program-overview"))
    assert calls == []
    assert errors
    settings.values["ai_agent.competencies.demonstrations.enabled"] = True
    handler.open_url(QUrl("screph-demo:demo.program-overview"))
    assert len(calls) == 1


def test_demo_url_parser_requires_known_scenario_id():
    assert scenario_id_from_url(QUrl("screph-demo:demo.canvas-project")) == (
        "demo.canvas-project"
    )
    assert scenario_id_from_url(QUrl("screph-demo:unknown")) == ""
    assert scenario_id_from_url(QUrl("screph-demo:/demo.canvas-project")) == ""
    assert scenario_id_from_url(QUrl("screph-demo:demo.canvas-project?x=1")) == ""
    assert scenario_id_from_url(QUrl("screph-demo:demo.canvas-project#x")) == ""
    assert scenario_id_from_url(QUrl("file:///tmp/demo")) == ""
