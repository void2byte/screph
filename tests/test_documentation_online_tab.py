import json
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, Signal, QUrl
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QWidget

from gui.docs import data
from gui.docs.refresh import DocumentationRefreshResult
from gui.docs.service import DocumentationRefreshService
from test_documentation_widget import DemoPlayer, InMemorySettings, Languages


class FakeWebView(QWidget):
    """Browser lifecycle boundary; no QtWebEngine imports or network requests."""

    loaded = Signal(bool)
    loadingChanged = Signal(bool)
    navigationChanged = Signal(bool, bool)
    error = Signal(str)
    externalLinkRequested = Signal(QUrl)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.targets = []
        self.languages = []
        self.themes = []
        self.active = False
        self.reloads = self.backs = self.forwards = self.shutdowns = 0
        self.reload_active_states = []

    def load_document(self, language_code, page_key, anchor):
        self.targets.append((language_code, page_key, anchor))

    def set_language(self, language_code):
        self.languages.append(language_code)

    def set_theme(self, dark):
        self.themes.append(dark)

    def set_active(self, active):
        self.active = active

    def reload(self):
        self.reloads += 1
        self.reload_active_states.append(self.active)

    def go_back(self):
        self.backs += 1

    def go_forward(self):
        self.forwards += 1

    def shutdown(self):
        self.shutdowns += 1
        self.active = False


@pytest.fixture
def online_tab(qtbot, monkeypatch, tmp_path):
    from gui import base_tab
    from gui.docs import widget

    languages = Languages()
    monkeypatch.setattr(base_tab, "get_translation_manager", lambda: languages)
    bundle = json.loads(Path("runtime/docs/documentation_cache.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(data, "DOC_CACHE_PATH", tmp_path / "cache.json")
    data.write_doc_cache_payload(bundle)
    data.reload_doc_pages()
    service = DocumentationRefreshService()
    monkeypatch.setattr(widget, "get_documentation_service", lambda: service)
    monkeypatch.setattr(widget, "demonstration_playback", DemoPlayer)
    monkeypatch.setattr(widget, "DocsWebView", FakeWebView)
    monkeypatch.setattr("gui.docs.demonstrations.missing_demo_assets", lambda: ())
    monkeypatch.setattr("gui.demonstration_settings.missing_demo_assets", lambda: ())
    view = widget.DocumentationTab(settings_manager=InMemorySettings(), open_cv_practice=lambda: True)
    qtbot.addWidget(view)
    view.resize(1100, 760)
    yield view, languages, service
    view.shutdown()
    service.shutdown()
    service.deleteLater()
    data.reload_doc_pages()


def test_full_website_is_default_and_loads_only_when_help_is_visible(online_tab, qtbot):
    view, _languages, _service = online_tab
    web = view.web_view
    assert view.help_stack.currentWidget() is web
    assert not web.targets and not web.active
    view.content_tabs.setCurrentIndex(1)
    view.show()
    assert not web.targets and not web.active
    view.content_tabs.setCurrentIndex(0)
    assert web.targets == [("ru_RU", "index", None)] and web.active
    assert web.isVisible() and not view.nav_tree.isVisible()
    assert not view.related_demonstrations.isVisible()
    assert not view.practice_button.isVisible() and not view.refresh_button.isVisible()
    web.loadingChanged.emit(True)
    assert "Загрузка" in view.online_status.text()
    web.loadingChanged.emit(False)
    web.loaded.emit(True)
    assert "сайта" in view.online_status.text()
    view.hide()
    assert not web.active
    view.show()
    assert web.active and len(web.targets) == 1


def test_navigation_and_saved_help_toggle_preserve_both_readers(online_tab, qtbot):
    view, _languages, _service = online_tab
    view.show()
    web = view.web_view
    assert not view.back_button.isEnabled() and not view.forward_button.isEnabled()
    web.navigationChanged.emit(True, True)
    for button in (view.back_button, view.forward_button, view.reload_button):
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    assert (web.backs, web.forwards, web.reloads) == (1, 1, 1)
    qtbot.mouseClick(view.saved_button, Qt.MouseButton.LeftButton)
    assert view.help_stack.currentWidget() is view.offline_page
    assert view.browser.isVisible() and view.nav_tree.isVisible()
    assert view.refresh_button.isVisible() and not web.active
    assert not view.back_button.isVisible()
    view._open_target("cv_gui_manual", None, sync_tree=True)
    target = view._current_page_key, view._current_anchor
    qtbot.mouseClick(view.interactive_button, Qt.MouseButton.LeftButton)
    assert web.active and len(web.targets) == 1 and web.reloads == 1
    qtbot.mouseClick(view.saved_button, Qt.MouseButton.LeftButton)
    assert (view._current_page_key, view._current_anchor) == target


@pytest.mark.parametrize("failure_signal", ["error", "loaded"])
def test_network_or_runtime_failure_opens_saved_help_and_retry(online_tab, qtbot, failure_signal):
    view, _languages, _service = online_tab
    view.show()
    web = view.web_view
    if failure_signal == "error":
        web.error.emit("Engine unavailable / network refused")
        web.loaded.emit(False)
    else:
        web.loaded.emit(False)
    assert view.help_stack.currentWidget() is view.offline_page
    assert view.browser.isVisible() and view.browser.toPlainText()
    assert not web.active and view.saved_button.isChecked()
    assert "сохранённая справка" in view.online_status.text()
    assert view.online_status.toolTip() and view.reload_button.isVisible()
    assert view.reload_button.text() == "Повторить"
    retry_button = view.interactive_button if failure_signal == "error" else view.reload_button
    qtbot.mouseClick(retry_button, Qt.MouseButton.LeftButton)
    assert web.active and web.reloads == 1
    assert web.reload_active_states == [False]
    assert view.help_stack.currentWidget() is web
    web.loaded.emit(True)
    assert not view.online_status.toolTip()


def test_language_theme_and_refresh_do_not_replace_web_navigation(online_tab):
    view, languages, _service = online_tab
    view.show()
    web = view.web_view
    for language in ("en_US", "zh_CN"):
        languages.current = language
        languages.language_changed.emit()
        assert web.languages[-1] == language
    palette = view.palette()
    palette.setColor(QPalette.ColorRole.Base, QColor("#202020"))
    view.setPalette(palette)
    assert web.themes[-1] is True
    view._on_refresh_result(DocumentationRefreshResult(True, True, False, "updated"))
    assert web.targets == [("ru_RU", "index", None)]
    assert web.reloads == 0 and view.help_stack.currentWidget() is web


def test_demonstrations_and_owner_close_suspend_and_shutdown_web(online_tab):
    view, _languages, _service = online_tab
    view.show()
    web = view.web_view
    view.content_tabs.setCurrentIndex(1)
    assert not web.active and view.demonstrations_group.isVisible()
    view.content_tabs.setCurrentIndex(0)
    assert web.active and len(web.targets) == 1
    view.close()
    assert not web.active and web.shutdowns == 1
    view.shutdown()
    assert web.shutdowns == 1
    web.error.emit("Late cancelled request")
    web.loaded.emit(False)
    assert view.help_stack.currentWidget() is web


def test_host_external_link_is_opened_through_desktop_services(online_tab, monkeypatch):
    from gui.docs import widget

    view, _languages, _service = online_tab
    opened = []
    monkeypatch.setattr(widget.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    view.web_view.externalLinkRequested.emit(QUrl("https://example.org/guide"))
    assert opened == ["https://example.org/guide"]
