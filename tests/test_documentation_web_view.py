"""Native Chromium behavior, using only an isolated loopback help server."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import json

import pytest
from PySide6.QtCore import QPoint, Qt

from gui.docs.web_startup import preload_documentation_webengine


_WEBENGINE_READY = preload_documentation_webengine()
# Keep Qt's native logger for Chromium startup. These tests validate the real
# renderer; pytest's Python message handler is an additional native boundary.
pytestmark = pytest.mark.no_qt_log


HTML = b"""<!doctype html><html><body>
<button id="counter" onclick="this.textContent=String(++window.clicks)">0</button>
<a id="internal" href="user_manual.html?format=desktop#topic">Next</a>
<a id="external" href="https://example.org/reference">External</a>
<a id="popup" href="https://example.org/popup" target="_blank">Popup</a>
<a id="help-popup" href="faq.html" target="_blank">Help popup</a>
<script>window.clicks=0;window.screphTheme={set(theme){
 document.documentElement.dataset.theme=theme;}};</script>
<h2 id="topic">Topic</h2></body></html>"""


@pytest.fixture
def help_server():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(HTML)))
            self.end_headers()
            self.wfile.write(HTML)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", requests
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def javascript(qtbot, page, source):
    result = []
    # Qt 6.6's Python binding does not reliably convert JavaScript arrays.
    page.runJavaScript(f"JSON.stringify({source})", 0, result.append)
    qtbot.waitUntil(lambda: bool(result), timeout=10000)
    return json.loads(result[0])


def click_element(qtbot, host, selector):
    bounds = javascript(qtbot, host._page, f"(() => {{const r=document.querySelector('{selector}').getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]}})()")
    qtbot.mouseClick(host._view.focusProxy(), Qt.MouseButton.LeftButton,
                     pos=QPoint(round(bounds[0]), round(bounds[1])))


@pytest.fixture
def host(qtbot, help_server):
    if not _WEBENGINE_READY:
        pytest.skip("QtWebEngine runtime unavailable")
    from gui.docs.web_view import DocsWebView
    view = DocsWebView(_base_url=help_server[0])
    qtbot.addWidget(view)
    view.resize(800, 600)
    view.show()
    yield view
    profile = view._profile
    view.shutdown()
    # Wait for actual native destruction, not just the cleared Python pointer.
    # Page destruction queues a second DeferredDelete for its profile.
    from shiboken6 import isValid
    from PySide6.QtCore import QCoreApplication, QEvent
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    if profile is not None:
        qtbot.waitUntil(lambda: not isValid(profile), timeout=10000)


def load_help(qtbot, host):
    host.load_document("ru_RU")
    assert host._view is None  # No renderer/network until the owning tab is active.
    with qtbot.waitSignal(host.loaded, timeout=15000) as signal:
        host.set_active(True)
    assert signal.args == [True]
    qtbot.waitUntil(lambda: host._view.focusProxy() is not None)


def test_page_console_errors_are_page_diagnostics_not_critical_qt_messages(qtbot, host, caplog):
    import logging

    from PySide6.QtCore import QtMsgType, qInstallMessageHandler

    load_help(qtbot, host)
    critical = []
    previous = qInstallMessageHandler(
        lambda kind, _context, message: critical.append(message)
        if kind in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg) else None)
    try:
        with caplog.at_level(logging.DEBUG, logger="gui.docs.web_view"):
            host._page.runJavaScript("console.error('refused inline style'); console.log('ordinary line')")
            qtbot.waitUntil(lambda: any("ordinary line" in record.getMessage() for record in caplog.records),
                            timeout=10000)
    finally:
        qInstallMessageHandler(previous)
    by_text = {record.getMessage().split(" [")[0]: record.levelno for record in caplog.records
               if record.name == "gui.docs.web_view"}
    assert by_text["Help page console: refused inline style"] == logging.WARNING
    assert by_text["Help page console: ordinary line"] == logging.DEBUG
    # A page's console error is not a fault of the application.
    assert not any("refused inline style" in message for message in critical)


def test_real_javascript_theme_visibility_and_private_profile(qtbot, host, help_server):
    host.set_theme(True)
    load_help(qtbot, host)
    assert host._profile.isOffTheRecord()
    assert host._page.webChannel() is None
    assert not any("format=" in path for path in help_server[1])
    assert javascript(qtbot, host._page, "document.documentElement.dataset.theme") == "dark"
    click_element(qtbot, host, "#counter")

    # Chromium can answer a script query before processing the native mouse event.
    # Send the click only once and wait for its effect in the renderer.
    def counter_updated():
        assert javascript(qtbot, host._page, "window.clicks") == 1

    qtbot.waitUntil(counter_updated, timeout=10000)
    host.set_theme(False)
    assert javascript(qtbot, host._page, "[window.clicks,document.documentElement.dataset.theme]") == [1, "light"]
    host.set_active(False)
    from PySide6.QtWebEngineCore import QWebEnginePage
    qtbot.waitUntil(lambda: host._page.lifecycleState() == QWebEnginePage.LifecycleState.Frozen)
    host.set_active(True)
    assert javascript(qtbot, host._page, "window.clicks") == 1
    assert host._view.parent() is host
    assert host._page.chooseFiles(None, [], []) == []


def test_help_navigation_external_user_links_and_popup_boundary(qtbot, host, help_server):
    load_help(qtbot, host)
    external = []
    host.externalLinkRequested.connect(lambda url: external.append(url.toString()))
    # Script-created popups cannot launch the user's browser.
    javascript(qtbot, host._page, "(window.open('https://example.org/script'), true)")
    assert not external
    click_element(qtbot, host, "#external")
    qtbot.waitUntil(lambda: bool(external))
    assert external.pop() == "https://example.org/reference"
    assert javascript(qtbot, host._page, "window.clicks") == 0
    qtbot.waitUntil(lambda: not host._loading and not host._timer.isActive())
    click_element(qtbot, host, "#popup")
    qtbot.waitUntil(lambda: bool(external))
    assert external.pop() == "https://example.org/popup"
    with qtbot.waitSignal(host.loaded, timeout=10000):
        click_element(qtbot, host, "#internal")
    assert host._page_key == "user_manual"
    assert host._anchor == "topic"
    assert not any("format=" in path for path in help_server[1])
    assert host._view.history().canGoBack()
    with qtbot.waitSignal(host.loaded, timeout=10000):
        host.set_language("zh_CN")
    assert "/zh-hans/documentation/user_manual.html#topic" in host._view.url().toString()
    with qtbot.waitSignal(host.loaded, timeout=10000):
        click_element(qtbot, host, "#help-popup")
    assert host._page_key == "faq"
    with qtbot.waitSignal(host.loaded, timeout=10000):
        host.go_back()
    assert host._page_key == "user_manual"
    # Redirect/script navigation has no authority to open an external browser.
    from PySide6.QtCore import QUrl
    from PySide6.QtWebEngineCore import QWebEnginePage
    assert not host._page.acceptNavigationRequest(QUrl("https://example.org/redirect"),
        QWebEnginePage.NavigationType.NavigationTypeRedirect, True)
    assert not external
    host.shutdown()
    host.reload()
    host.set_active(True)
    assert host._view is None


def test_missing_preload_reports_offline_without_late_import(qtbot, monkeypatch):
    from gui.docs import web_startup
    from gui.docs.web_view import DocsWebView
    monkeypatch.setattr(web_startup, "documentation_webengine_available", lambda: False)
    host = DocsWebView()
    qtbot.addWidget(host)
    host.load_document()
    with qtbot.waitSignal(host.loaded) as signal:
        host.set_active(True)
    assert signal.args == [False]
    assert host._view is None
    host.shutdown()


def test_direct_parent_deletion_releases_page_before_profile(qtbot, help_server):
    if not _WEBENGINE_READY:
        pytest.skip("QtWebEngine runtime unavailable")
    from PySide6.QtWidgets import QWidget
    from shiboken6 import isValid
    from gui.docs.web_view import DocsWebView
    parent = QWidget()
    qtbot.addWidget(parent)
    host = DocsWebView(parent, _base_url=help_server[0])
    parent.show()
    host.show()
    load_help(qtbot, host)
    page, profile = host._page, host._profile
    destroyed = []
    page.destroyed.connect(lambda: destroyed.append("page"))
    profile.destroyed.connect(lambda: destroyed.append("profile"))
    parent.deleteLater()
    qtbot.waitUntil(lambda: not isValid(profile), timeout=10000)
    assert not isValid(page)
    assert destroyed == ["page", "profile"]


def test_language_form_navigation_requires_form_submission(qtbot, host):
    load_help(qtbot, host)
    from PySide6.QtCore import QUrl
    from PySide6.QtWebEngineCore import QWebEnginePage
    language_url = QUrl(host._policy.base_url + "/ru/i18n/setlang/")
    assert host._page.acceptNavigationRequest(language_url,
        QWebEnginePage.NavigationType.NavigationTypeFormSubmitted, True)
    assert not host._page.acceptNavigationRequest(language_url,
        QWebEnginePage.NavigationType.NavigationTypeOther, True)
