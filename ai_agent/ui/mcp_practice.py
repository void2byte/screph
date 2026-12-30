"""Explanatory scheme of work through MCP, including several agents on one project.

The scheme is a self-contained page shipped with the application
(``assets/mcp_practice/mcp-practice.html``): no network, no host bridge. The
MCP chip in the Selector header and the Agent settings open the same single
window. The narrated film of this scheme is the ordinary demonstration
``demo.mcp-practice`` started through the shared demonstration playback.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

logger = logging.getLogger(__name__)

PAGE = Path(__file__).resolve().parent / "assets" / "mcp_practice" / "mcp-practice.html"
FILM_SCENARIO_ID = "demo.mcp-practice"
_dialog: "McpPracticeDialog | None" = None


def page_locale() -> str:
    """Russian page for the Russian interface, English otherwise (Chinese uses English)."""
    try:
        from i18n.translation_manager import get_translation_manager

        language = str(get_translation_manager().current_language or "ru")
    except (ImportError, ValueError):
        language = "ru"
    return "ru" if language.lower().startswith("ru") else "en"


def page_theme(widget: QWidget) -> str:
    return "dark" if widget.palette().window().color().lightness() < 128 else "light"


def page_url(locale: str, theme: str, step: int = 0) -> QUrl:
    url = QUrl.fromLocalFile(str(PAGE))
    url.setQuery(f"lang={locale}&theme={theme}&step={int(step)}")
    return url


class McpPracticeDialog(QDialog):
    """Non-modal window with the scheme; one instance per application."""

    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self.setObjectName("mcpPracticeDialog")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._settings_manager = settings_manager
        self._locale = page_locale()
        self.view = None
        self.ready = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 8)
        layout.setSpacing(6)
        self.fallback = QLabel(self)
        self.fallback.setObjectName("mcpPracticeFallback")
        self.fallback.setWordWrap(True)
        self.fallback.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.fallback.setContentsMargins(16, 16, 16, 16)
        self.fallback.hide()
        layout.addWidget(self.fallback, 1)
        if self._webengine_ready():
            from PySide6.QtWebEngineWidgets import QWebEngineView

            self.view = QWebEngineView(self)
            self.view.setObjectName("mcpPracticeView")
            self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
            self.view.loadFinished.connect(self._loaded)
            layout.addWidget(self.view, 1)
            self.view.load(page_url(self._locale, page_theme(self)))
        else:
            self.fallback.show()
        self.buttons = QDialogButtonBox(self)
        self.film_button = QPushButton(self)
        self.film_button.setObjectName("mcpPracticeFilmButton")
        self.film_button.clicked.connect(self.play_film)
        self.buttons.addButton(self.film_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.close_button = self.buttons.addButton(QDialogButtonBox.StandardButton.Close)
        self.buttons.rejected.connect(self.close)
        buttons_row = QWidget(self)
        row_layout = QVBoxLayout(buttons_row)
        row_layout.setContentsMargins(12, 0, 12, 0)
        row_layout.addWidget(self.buttons)
        layout.addWidget(buttons_row)
        self.setMinimumSize(900, 620)
        self.resize(1280, 860)
        self.retranslate_ui()

    @staticmethod
    def _webengine_ready() -> bool:
        if not PAGE.is_file():
            logger.error("MCP practice page is missing: %s", PAGE)
            return False
        from gui.docs.web_startup import documentation_webengine_available

        return documentation_webengine_available()

    def _loaded(self, ok: bool) -> None:
        self.ready = bool(ok)
        if not ok:
            logger.error("MCP practice page did not load: %s", PAGE)
            self.view.hide()
            self.fallback.show()

    def run_script(self, script: str, callback=None) -> None:
        if self.view is None:
            return
        if callback is None:
            self.view.page().runJavaScript(script, 0)
        else:
            self.view.page().runJavaScript(script, 0, callback)

    def play_film(self) -> None:
        """Start the narrated film through the shared demonstration playback."""
        from application_test_lab.context_help import _missing_assets, _shared_player

        missing = _missing_assets()
        if missing:
            from ui_common import notifications

            notifications.information(self, self.tr("Фильм недоступен"), self.tr(
                "Учебные материалы демонстраций не установлены. Установите компонент "
                "демонстраций, чтобы смотреть фильм с озвучкой."))
            return
        _shared_player().start((FILM_SCENARIO_ID,), self._settings_manager)

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Как работать через MCP: несколько агентов и один проект"))
        self.film_button.setText(self.tr("Смотреть фильм с озвучкой"))
        self.film_button.setToolTip(self.tr("Показ этой схемы с рассказом в учебном окне Screph"))
        self.close_button.setText(self.tr("Закрыть"))
        self.fallback.setText(self.tr(
            "Встроенный браузер недоступен, поэтому схема не может быть показана. "
            "Кратко: каждый внешний агент запускает свой экземпляр Screph, подключается "
            "к нему по своему connection.json, открывает задачу с output_root в своём "
            "клоне проекта и сохраняет работу в своей ветке. Назначенный агент сливает "
            "ветки в main, открывает результат заново и публикует только main. Выход "
            "экземпляра — это запрос: агент опрашивает статус и отвечает на вопросы окон."))
        locale = page_locale()
        if locale != self._locale:
            self._locale = locale
            self.run_script(f"window.mcpPractice && window.mcpPractice.setLocale('{locale}')")

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        elif event.type() == QEvent.Type.PaletteChange and self.view is not None:
            self.run_script(f"window.mcpPractice && window.mcpPractice.setTheme('{page_theme(self)}')")

    def closeEvent(self, event) -> None:
        global _dialog
        if _dialog is self:
            _dialog = None
        super().closeEvent(event)


def current_mcp_practice() -> McpPracticeDialog | None:
    from shiboken6 import isValid

    return _dialog if _dialog is not None and isValid(_dialog) else None


def open_mcp_practice(parent: QWidget | None, settings_manager) -> McpPracticeDialog:
    """Show the single scheme window, reusing an already open one."""
    global _dialog
    dialog = current_mcp_practice()
    if dialog is None:
        dialog = _dialog = McpPracticeDialog(settings_manager, parent)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
