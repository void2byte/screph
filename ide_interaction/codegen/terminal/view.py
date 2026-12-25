"""Local xterm.js presentation of a terminal session; process ownership is elsewhere."""

from __future__ import annotations

from collections import deque
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, QUrl, Signal, Slot
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget


_PRE_READY_LIMIT = 256 * 1024
_CHUNK_LIMIT = 16 * 1024


def _output_chunks(text: str):
    """Split on Unicode boundaries so one bridge message stays reasonably small."""
    chunk: list[str] = []
    size = 0
    for char in text:
        char_size = len(char.encode("utf-8", errors="replace"))
        if chunk and size + char_size > _CHUNK_LIMIT:
            yield "".join(chunk), size
            chunk, size = [], 0
        chunk.append(char)
        size += char_size
    if chunk:
        yield "".join(chunk), size


class _TerminalBridge(QObject):
    output_chunk = Signal(str, int)
    input_enabled_changed = Signal(bool)
    theme_changed = Signal(bool)
    focus_requested = Signal()
    clear_requested = Signal()
    copy_requested = Signal()
    paste_text = Signal(str)
    resize_requested = Signal()
    shutdown_requested = Signal()

    def __init__(self, owner: "TerminalView") -> None:
        super().__init__(owner)
        self._owner = owner

    @Slot()
    def frontendReady(self) -> None:
        self._owner._frontend_ready = True
        self._owner._maybe_ready()

    @Slot(str)
    def postInput(self, data: str) -> None:
        if not self._owner._closed and self._owner._input_enabled:
            self._owner.input_received.emit(data)

    @Slot(int, int)
    def postResize(self, cols: int, rows: int) -> None:
        if not self._owner._closed and cols >= 2 and rows >= 2 and self._owner.isVisible():
            self._owner.resized.emit(cols, rows)

    @Slot(int)
    def outputConsumed(self, count: int) -> None:
        self._owner._on_output_consumed(count)

    @Slot(str)
    def postTitle(self, title: str) -> None:
        if not self._owner._closed:
            self._owner.title_changed.emit(title[:512])

    @Slot(str)
    def copyText(self, text: str) -> None:
        if not self._owner._closed and text:
            QApplication.clipboard().setText(text)

    @Slot()
    def requestPaste(self) -> None:
        self._owner.paste()

    @Slot()
    def postActivated(self) -> None:
        if not self._owner._closed:
            self._owner.activated.emit()


class TerminalView(QWidget):
    """A terminal renderer with explicit byte-level write acknowledgments.

    ``output_consumed`` counts UTF-8 bytes, emitted only by xterm's write callback.
    Writers may use it for backpressure. The pre-ready queue rejects overflow.
    """

    ready = Signal()
    failed = Signal(str)
    activated = Signal()
    input_received = Signal(str)
    resized = Signal(int, int)
    output_consumed = Signal(int)
    title_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        from PySide6.QtWebChannel import QWebChannel
        from PySide6.QtWebEngineCore import (
            QWebEnginePage,
            QWebEngineProfile,
            QWebEngineSettings,
            QWebEngineUrlRequestInterceptor,
        )
        from PySide6.QtWebEngineWidgets import QWebEngineView

        assets = Path(__file__).resolve().parent / "terminal_assets"
        index = assets / "index.html"
        if not index.is_file():
            raise RuntimeError(f"Built terminal assets missing: {index}")
        self._assets = assets.resolve()
        self._closed = False
        self._failed = False
        self._page_loaded = False
        self._frontend_ready = False
        self._ready = False
        self._input_enabled = True
        self._dark = True
        self._pending: deque[tuple[str, int]] = deque()
        self._pending_bytes = 0
        self._inflight: int | None = None
        self._discarded_bytes = 0
        self._clear_pending = False

        class LocalRequests(QWebEngineUrlRequestInterceptor):
            def interceptRequest(interceptor_self, info):
                url = info.requestUrl()
                if url.scheme() == "qrc" and url.path() == "/qtwebchannel/qwebchannel.js":
                    return
                if url.scheme() == "file":
                    candidate = Path(url.toLocalFile()).resolve()
                    if candidate == self._assets or self._assets in candidate.parents:
                        return
                info.block(True)

        class LocalPage(QWebEnginePage):
            def acceptNavigationRequest(page_self, url, navigation_type, is_main_frame):
                return url == QUrl.fromLocalFile(str(index))

            def createWindow(page_self, window_type):
                return None

        self._profile = QWebEngineProfile(self)
        self._interceptor = LocalRequests(self._profile)
        self._profile.setUrlRequestInterceptor(self._interceptor)
        self._page = LocalPage(self._profile, self)
        settings = self._page.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanPaste, False)
        self._bridge = _TerminalBridge(self)
        self._channel = QWebChannel(self._page)
        self._channel.registerObject("terminalBridge", self._bridge)
        self._page.setWebChannel(self._channel)
        self._page.renderProcessTerminated.connect(self._on_renderer_terminated)

        # QtWebEngine may hang on Windows if constructed as a native child.
        self._web_view = QWebEngineView()
        self._web_view.setParent(self)
        self._web_view.setPage(self._page)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._web_view)
        self._web_view.loadFinished.connect(self._on_load_finished)
        self._web_view.load(QUrl.fromLocalFile(str(index)))

    def write_output(self, text: str) -> None:
        if self._closed or not text:
            return
        byte_count = len(text.encode("utf-8", errors="replace"))
        if not self._ready and self._pending_bytes + byte_count > _PRE_READY_LIMIT:
            raise BufferError("Terminal output before renderer readiness exceeds 256 KiB")
        for chunk in _output_chunks(text):
            self._pending.append(chunk)
        self._pending_bytes += byte_count
        self._pump()

    def set_input_enabled(self, enabled: bool) -> None:
        self._input_enabled = bool(enabled)
        if self._ready and not self._closed:
            self._bridge.input_enabled_changed.emit(self._input_enabled)

    def set_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        if self._ready and not self._closed:
            self._bridge.theme_changed.emit(self._dark)

    def focus_terminal(self) -> None:
        if self._ready and not self._closed:
            self._web_view.setFocus()
            self._bridge.focus_requested.emit()

    def clear(self) -> None:
        if self._closed:
            return
        self._pending.clear()
        self._discarded_bytes += self._pending_bytes
        self._pending_bytes = 0
        self._clear_pending = True
        self._pump()

    def copy_selection(self) -> None:
        if self._ready and not self._closed:
            self._bridge.copy_requested.emit()

    def paste(self) -> None:
        if self._ready and not self._closed and self._input_enabled:
            text = QApplication.clipboard().text()
            if text:
                self._bridge.paste_text.emit(text)

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._pending.clear()
        self._pending_bytes = 0
        self._inflight = None
        if self._ready:
            self._bridge.shutdown_requested.emit()
        self._web_view.stop()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._ready and not self._closed:
            self._bridge.resize_requested.emit()

    def _on_load_finished(self, success: bool) -> None:
        if not success:
            self._fail(QCoreApplication.translate(
                "CodeIntegrationMessages",
                "Не удалось загрузить терминал.",
            ))
            return
        self._page_loaded = bool(success)
        self._maybe_ready()

    def _on_renderer_terminated(self, status, exit_code: int) -> None:
        if not self._closed:
            self._fail(QCoreApplication.translate(
                "CodeIntegrationMessages",
                "Процесс отображения терминала завершился (код {exit_code}).",
            ).format(exit_code=exit_code))

    def _fail(self, message: str) -> None:
        if self._failed or self._closed:
            return
        self._failed = True
        self.shutdown()
        self.failed.emit(message)

    def _maybe_ready(self) -> None:
        if self._ready or self._closed or not (self._page_loaded and self._frontend_ready):
            return
        self._ready = True
        self._bridge.input_enabled_changed.emit(self._input_enabled)
        self._bridge.theme_changed.emit(self._dark)
        self.ready.emit()
        self._pump()
        if self.isVisible():
            self._bridge.resize_requested.emit()

    def _pump(self) -> None:
        if not self._ready or self._closed or self._inflight is not None:
            return
        if self._discarded_bytes:
            count = self._discarded_bytes
            self._discarded_bytes = 0
            self.output_consumed.emit(count)
            if self._closed or self._inflight is not None:
                return
        if self._clear_pending:
            self._bridge.clear_requested.emit()
            self._clear_pending = False
        if self._pending:
            text, count = self._pending.popleft()
            self._pending_bytes -= count
            self._inflight = count
            self._bridge.output_chunk.emit(text, count)

    def _on_output_consumed(self, count: int) -> None:
        if self._closed or self._inflight is None or count != self._inflight:
            return
        self._inflight = None
        self.output_consumed.emit(count)
        self._pump()
