from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from utils.webengine_privacy import install_webengine_geolocation_policy

from .asset_server import AssetServerHandle, start_static_asset_server
from .qtwebengine import QtWebEngineDiagnostics, inspect_qtwebengine


def monaco_assets_path() -> Path:
    return Path(__file__).resolve().parent / "monaco_assets"


def monaco_index_path() -> Path:
    return monaco_assets_path() / "index.html"


def monaco_bundled_assets_path() -> Path:
    return monaco_assets_path() / "assets"


def monaco_frontend_path() -> Path:
    return monaco_assets_path().with_name("monaco_frontend")


class MonacoBuildMissingError(RuntimeError):
    """A source checkout has no built editor yet; the text is shown to the user."""

    def __init__(self) -> None:
        super().__init__(QCoreApplication.translate(
            "CodeIntegrationMessages",
            "В исходном коде программы нет собранного редактора кода. "
            "Установите Node.js 20.19 или новее (ветка 20.x) либо 22.12 или новее "
            "и выполните две команды в папке\n{folder}\n\n"
            "npm ci\nnpm run build\n\n"
            "Затем откройте Screph Code снова. Остальные разделы программы "
            "работают и без редактора.",
        ).format(folder=monaco_frontend_path()))


def monaco_runtime_assets_ready() -> bool:
    index_path = monaco_index_path()
    assets_path = monaco_bundled_assets_path()
    if not index_path.exists() or not assets_path.exists():
        return False
    try:
        html = index_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return False
    if "monaco-editor" not in html and "assets/" not in html:
        return False
    try:
        return any(path.suffix == ".js" for path in assets_path.iterdir() if path.is_file())
    except Exception:
        return False


@dataclass(frozen=True)
class MonacoWidgetPrerequisites:
    qtwebengine: QtWebEngineDiagnostics
    assets_path: Path
    index_path: Path
    runtime_assets_ready: bool = False
    served_index_url: str = ""

    @property
    def ready_for_skeleton(self) -> bool:
        return self.qtwebengine.available and self.index_path.exists()

    @property
    def ready_for_runtime(self) -> bool:
        return self.ready_for_skeleton and self.runtime_assets_ready


def inspect_monaco_widget_prerequisites(
    *,
    import_qtwebengine_if_needed: bool = True,
) -> MonacoWidgetPrerequisites:
    return MonacoWidgetPrerequisites(
        qtwebengine=inspect_qtwebengine(import_if_needed=import_qtwebengine_if_needed),
        assets_path=monaco_assets_path(),
        index_path=monaco_index_path(),
        runtime_assets_ready=monaco_runtime_assets_ready(),
    )


class MonacoEditorWidget:
    """Thin QtWebEngine wrapper for the active Monaco editor UI."""

    def __init__(
        self,
        parent=None,
        *,
        asset_server: AssetServerHandle | None = None,
        qt_bridge=None,
    ) -> None:
        prerequisites = inspect_monaco_widget_prerequisites()
        if not prerequisites.runtime_assets_ready and monaco_frontend_path().is_dir():
            raise MonacoBuildMissingError
        if not prerequisites.ready_for_skeleton:
            raise RuntimeError(
                "Monaco editor widget prerequisites are not available: "
                f"qtwebengine={prerequisites.qtwebengine.available}, "
                f"index_exists={prerequisites.index_path.exists()}"
            )
        from PySide6.QtCore import QUrl
        from PySide6.QtWebEngineWidgets import QWebEngineView

        self._owns_asset_server = asset_server is None
        self.asset_server = asset_server or start_static_asset_server(prerequisites.assets_path)
        self._page_loaded = False
        self._frontend_ready = False
        self._load_started = False
        self._pending_commands: list[dict] = []
        # Passing a parent into QWebEngineView can hang in some Windows/QtWebEngine
        # startup paths. Create it parentless, then parent it before loading any
        # page so Windows never gets a transient top-level "screph" window.
        self.view = QWebEngineView()
        install_webengine_geolocation_policy(
            self.view.page(),
            surface="codegen.monaco",
        )
        if parent is not None:
            self.view.setParent(parent)
        try:
            self.view.loadFinished.connect(self._on_load_finished)
        except Exception:
            pass
        self.web_channel = None
        self.qt_bridge = None
        self._page_url = QUrl(self.asset_server.url_for("index.html"))
        if qt_bridge is not None:
            self.set_qt_bridge(qt_bridge)

    def widget(self):
        return self.view

    def dispatch_command(self, command: dict) -> None:
        if not bool(
            getattr(self, "_page_loaded", False)
            and getattr(self, "_frontend_ready", False)
        ):
            self._pending_commands.append(dict(command or {}))
            return
        self._dispatch_command_now(command)

    def _dispatch_command_now(self, command: dict) -> None:
        payload = json.dumps(command or {}, ensure_ascii=False)
        script = (
            "window.screphMonacoBridge && "
            f"window.screphMonacoBridge.dispatchCommand({payload});"
        )
        self.view.page().runJavaScript(script)

    def _on_load_finished(self, ok: bool) -> None:
        self._page_loaded = bool(ok)
        self._flush_pending_commands()

    def _on_bridge_event(self, event) -> None:
        if str(getattr(event, "kind", "") or "") != "ready":
            return
        self._frontend_ready = True
        self._flush_pending_commands()

    def _flush_pending_commands(self) -> None:
        if not bool(self._page_loaded and self._frontend_ready):
            return
        pending = list(self._pending_commands)
        self._pending_commands = []
        for command in pending:
            self._dispatch_command_now(command)

    def _start_page_load(self) -> None:
        self._page_loaded = False
        self._frontend_ready = False
        self._load_started = True
        self.view.setUrl(self._page_url)

    def set_qt_bridge(self, qt_bridge) -> None:
        from PySide6.QtWebChannel import QWebChannel

        if self.qt_bridge is qt_bridge:
            return
        previous = self.qt_bridge
        if previous is not None:
            raise RuntimeError(
                "Cannot replace the Monaco Qt bridge for an owned editor page."
            )
        # Native view destruction must also detach its UI language-service
        # controller. The app owns any transport still draining its process.
        qt_bridge.setParent(self.view)
        self.qt_bridge = qt_bridge
        self.web_channel = QWebChannel(self.view.page())
        self.web_channel.registerObject("screphQtBridge", qt_bridge)
        self.view.page().setWebChannel(self.web_channel)
        qt_bridge.event_received.connect(self._on_bridge_event)
        # The frontend announces readiness only once, so the channel must own
        # the page before the first navigation begins.
        if not self._load_started:
            self._start_page_load()

    def readiness_diagnostics(self) -> dict:
        return {
            "page_loaded": bool(self._page_loaded),
            "frontend_ready": bool(self._frontend_ready),
            "channel_attached": self.qt_bridge is not None,
            "load_started": bool(self._load_started),
            "pending_commands": len(self._pending_commands),
        }

    def close(self) -> None:
        if self._owns_asset_server:
            self.asset_server.stop()
