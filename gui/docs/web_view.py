"""Lazy QtWebEngine presentation of public Screph help, without a host bridge."""

from __future__ import annotations

import json
import logging

from PySide6.QtCore import QTimer, QUrl, Signal
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from .web_policy import DocumentationWebPolicy, documentation_language, is_external_web_url

logger = logging.getLogger(__name__)


class DocsWebView(QWidget):
    loaded = Signal(bool)
    loadingChanged = Signal(bool)
    navigationChanged = Signal(bool, bool)
    error = Signal(str)
    externalLinkRequested = Signal(QUrl)

    def __init__(self, parent=None, *, _base_url=None, _load_timeout_ms=20000):
        super().__init__(parent)
        self.setObjectName("documentation_web_view")
        self._policy = DocumentationWebPolicy() if _base_url is None else DocumentationWebPolicy(_base_url)
        self._language = "ru"
        self._page_key = "index"
        self._anchor = None
        self._dark = False
        self._active = False
        self._closed = False
        self._loading = False
        self._pending_url = None
        self._view = self._page = self._profile = self._interceptor = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_load_timeout_ms)
        self._timer.timeout.connect(self._on_timeout)

    def _ensure_view(self) -> bool:
        if self._closed:
            return False
        if self._view is not None:
            return True
        from .web_startup import documentation_webengine_available
        if not documentation_webengine_available():
            self._fail(self.tr("Веб-справка недоступна. Открыта сохранённая версия."))
            return False
        from PySide6.QtWebEngineCore import (
            QWebEnginePage, QWebEngineProfile, QWebEngineSettings,
            QWebEngineUrlRequestInterceptor,
        )
        from PySide6.QtWebEngineWidgets import QWebEngineView

        owner = self

        class HelpRequests(QWebEngineUrlRequestInterceptor):
            def interceptRequest(self, info):
                if not owner._policy.allows_resource(info.requestUrl().toString()):
                    info.block(True)

        class HelpPage(QWebEnginePage):
            def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
                if owner._closed:
                    return False
                if not is_main_frame:
                    return owner._policy.canonical_document_url(url.toString()) is not None
                if (
                    navigation_type == QWebEnginePage.NavigationType.NavigationTypeFormSubmitted
                    and owner._policy.allows_language_form(url.toString())
                ):
                    return True
                canonical = owner._policy.canonical_document_url(url.toString())
                if canonical is not None:
                    if QUrl(canonical) != url:
                        QTimer.singleShot(0, owner, lambda: owner._navigate(QUrl(canonical)))
                        return False
                    return True
                if navigation_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
                    owner._external_link(url)
                return False

            def chooseFiles(self, mode, old_files, accepted_mime_types):
                return []

            def javaScriptConsoleMessage(self, level, message, line_number, source_id):
                # The console of the public help page is that page's own
                # diagnostics. Qt's default turns an error line into a
                # critical Qt message, so a style the site's CSP refused was
                # reported as a failure of the application.
                owner._log_page_console(level, message, line_number, source_id)

        # An unnamed profile is off the record; it never shares site login,
        # cookies, permissions or storage with Code, voice or another browser.
        # The application, rather than this widget, owns the profile so native
        # QWidget child deletion can never destroy it before its page. The
        # page's destroyed signal releases this isolated profile afterwards.
        self._profile = QWebEngineProfile(QApplication.instance())
        self._interceptor = HelpRequests(self._profile)
        self._profile.setUrlRequestInterceptor(self._interceptor)
        self._profile.downloadRequested.connect(lambda download: download.cancel())
        self._view = QWebEngineView()
        self._view.setParent(self)  # Parent before navigation; see Monaco's Windows workaround.
        self._view.setObjectName("documentation_web_browser")
        self._page = HelpPage(self._profile, self._view)
        self._page.destroyed.connect(self._profile.deleteLater)
        QApplication.instance().aboutToQuit.connect(self.shutdown)
        self._view.setPage(self._page)
        settings = self._page.settings()
        for attribute in (
            "LocalContentCanAccessRemoteUrls", "LocalContentCanAccessFileUrls",
            "JavascriptCanAccessClipboard", "JavascriptCanPaste", "PluginsEnabled",
            "FullScreenSupportEnabled", "ScreenCaptureEnabled", "AllowRunningInsecureContent",
            "AllowGeolocationOnInsecureOrigins", "AllowWindowActivationFromJavaScript",
            "NavigateOnDropEnabled", "HyperlinkAuditingEnabled", "PdfViewerEnabled",
        ):
            settings.setAttribute(getattr(QWebEngineSettings.WebAttribute, attribute), False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, True)
        page = self._page
        page.featurePermissionRequested.connect(
            lambda origin, feature: page.setFeaturePermission(
                origin, feature, QWebEnginePage.PermissionPolicy.PermissionDeniedByUser)
        )
        self._page.newWindowRequested.connect(self._on_new_window)
        self._page.loadingChanged.connect(self._on_loading_info)
        self._page.renderProcessTerminated.connect(self._on_renderer_terminated)
        self._view.urlChanged.connect(self._on_url_changed)
        self._layout.addWidget(self._view)
        self._install_theme_script()
        self._view.setVisible(self._active)
        return True

    def load_document(self, language_code="ru_RU", page_key="index", anchor=None):
        if self._closed:
            return
        url = QUrl(self._policy.document_url(language_code, page_key, anchor))
        self._language = documentation_language(language_code)
        self._page_key, self._anchor = page_key, anchor
        self._pending_url = url
        if self._active and self._ensure_view():
            self._navigate_pending()

    def _navigate_pending(self):
        if self._pending_url is not None:
            url, self._pending_url = self._pending_url, None
            self._navigate(url)

    def _navigate(self, url):
        if self._closed:
            return
        if not self._active:
            self._pending_url = url
            return
        if self._ensure_view():
            self._set_loading(True)
            self._timer.start()
            self._view.load(url)

    @staticmethod
    def _log_page_console(level, message, line_number, source_id) -> None:
        from PySide6.QtWebEngineCore import QWebEnginePage

        is_error = level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel
        logger.log(
            logging.WARNING if is_error else logging.DEBUG,
            "Help page console: %s [%s:%s]",
            str(message)[:2000], str(source_id)[:300], line_number,
        )

    def reload(self):
        if self._closed:
            return
        if self._view is None or self._pending_url is not None:
            self.load_document(self._language, self._page_key, self._anchor)
        elif self._active:
            self._timer.start()
            self._view.reload()
        else:
            self._pending_url = self._view.url()

    def go_back(self):
        if not self._closed and self._active and self._view is not None:
            self._view.back()

    def go_forward(self):
        if not self._closed and self._active and self._view is not None:
            self._view.forward()

    def set_language(self, language_code):
        language = documentation_language(language_code)
        if not self._closed and language != self._language:
            self.load_document(language, self._page_key, self._anchor)

    def set_theme(self, dark):
        self._dark = bool(dark)
        if self._page is not None and not self._closed:
            self._install_theme_script()
            self._apply_theme()

    def _theme_source(self):
        theme = json.dumps("dark" if self._dark else "light")
        return (
            "(() => {const theme = " + theme + ";"
            "try {localStorage.setItem('screph-theme', theme);} catch (_) {}"
            "if (window.screphTheme) window.screphTheme.set(theme);"
            "else if (document.documentElement) {"
            "document.documentElement.dataset.theme = theme;"
            "document.documentElement.dataset.bsTheme = theme;} })();"
        )

    def _install_theme_script(self):
        from PySide6.QtWebEngineCore import QWebEngineScript
        scripts = self._page.scripts()
        for old in scripts.toList():
            if old.name() == "screph-docs-theme":
                scripts.remove(old)
        script = QWebEngineScript()
        script.setName("screph-docs-theme")
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(False)
        script.setSourceCode(self._theme_source())
        scripts.insert(script)

    def _apply_theme(self):
        if not self._closed and self._page is not None:
            self._page.runJavaScript(self._theme_source())

    def set_active(self, active):
        if self._closed:
            return
        self._active = bool(active)
        if self._view is None:
            if self._active and self._pending_url is not None and self._ensure_view():
                self._navigate_pending()
            return
        from PySide6.QtWebEngineCore import QWebEnginePage
        self._view.setVisible(self._active)
        self._page.setAudioMuted(not self._active)
        self._page.setLifecycleState(
            QWebEnginePage.LifecycleState.Active if self._active else QWebEnginePage.LifecycleState.Frozen)
        if self._active:
            self._navigate_pending()
            if self._loading:
                self._timer.start()
        else:
            self._timer.stop()

    def _external_link(self, url):
        if not self._closed and self._active and is_external_web_url(url.toString()):
            self.externalLinkRequested.emit(url)

    def _on_new_window(self, request):
        if self._closed or not self._active or not request.isUserInitiated():
            return
        url = request.requestedUrl()
        canonical = self._policy.canonical_document_url(url.toString())
        if canonical is not None:
            self._navigate(QUrl(canonical))
        else:
            self._external_link(url)

    def _on_url_changed(self, url):
        if self._closed:
            return
        target = self._policy.target_for_url(url.toString())
        if target is not None:
            self._language, self._page_key, self._anchor = target
        history = self._view.history()
        self.navigationChanged.emit(history.canGoBack(), history.canGoForward())

    def _set_loading(self, loading):
        if self._loading != loading:
            self._loading = loading
            self.loadingChanged.emit(loading)

    def _on_loading_info(self, info):
        if self._closed:
            return
        from PySide6.QtWebEngineCore import QWebEngineLoadingInfo
        status = info.status()
        if status == QWebEngineLoadingInfo.LoadStatus.LoadStartedStatus:
            self._set_loading(True)
            if self._active:
                self._timer.start()
        elif status == QWebEngineLoadingInfo.LoadStatus.LoadSucceededStatus:
            # The language form response is only useful after its redirect to
            # an allowed help page, never as a new embedded application surface.
            if self._policy.target_for_url(self._view.url().toString()) is None:
                self._fail(self.tr("Не удалось открыть страницу справки. Открыта сохранённая версия."))
                return
            self._timer.stop()
            self._set_loading(False)
            self._apply_theme()
            self._on_url_changed(self._view.url())
            if not self._active:
                self.set_active(False)
            self.loaded.emit(True)
        elif status == QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus:
            self._fail(self.tr("Не удалось загрузить веб-справку. Открыта сохранённая версия."))
        elif status == QWebEngineLoadingInfo.LoadStatus.LoadStoppedStatus:
            # Link rejection and canonicalization also stop a navigation. Let
            # any replacement start first; otherwise clear its watchdog so an
            # external click cannot make the retained help page time out.
            QTimer.singleShot(0, self, self._settle_stopped_load)

    def _settle_stopped_load(self):
        if not self._closed and self._page is not None and not self._page.isLoading():
            self._timer.stop()
            self._set_loading(False)

    def _on_timeout(self):
        if not self._closed:
            if self._view is not None:
                self._view.stop()
            self._fail(self.tr("Сайт справки не ответил. Открыта сохранённая версия."))

    def _on_renderer_terminated(self, status, exit_code):
        if not self._closed:
            self._fail(self.tr("Веб-справка завершила работу. Открыта сохранённая версия."))

    def _fail(self, message):
        if self._closed:
            return
        self._timer.stop()
        self._set_loading(False)
        self.error.emit(message)
        self.loaded.emit(False)

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        self._timer.stop()
        self._pending_url = None
        self._set_loading(False)
        if self._view is not None:
            self._view.stop()
            self._view.hide()
            # Destroy page before its private profile. Deferred destruction is
            # on the GUI thread and cannot call back into a closed surface.
            self._view.deleteLater()
            self._view = self._page = self._profile = self._interceptor = None

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)
