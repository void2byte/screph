from html import escape

from PySide6.QtCore import QObject, QEvent, QRect, QTimer
from PySide6.QtWidgets import QApplication, QToolTip, QWidget
from PySide6.QtGui import QFont, QHelpEvent
from shiboken6 import isValid

from ui_common.widget_events import watch_widget_events

from .settings_access import (
    TooltipSettings,
    normalize_tooltip_delay_ms,
    normalize_tooltip_max_width_px,
    save_tooltip_delay_ms,
    save_tooltip_max_width_px,
    save_tooltip_spoiler_enabled,
    save_tooltips_enabled,
)

TOOLTIP_DETAILS_START = "<!--screph-tooltip-details:start-->"
TOOLTIP_DETAILS_END = "<!--screph-tooltip-details:end-->"
TOOLTIP_DISPLAY_DURATION_MS = 120_000


def _tooltip_font(app) -> QFont:
    font = QFont(app.font()) if app is not None else QFont()
    if str(font.family() or "").strip().casefold() == "ms sans serif":
        font.setFamily("Segoe UI")
    font.setPointSize(11)
    return font


def _html_text(text: object) -> str:
    return escape(str(text or ""), quote=False).replace("\n", "<br>")


def strip_tooltip_details(html: str) -> str:
    """Remove the optional learning block from a tooltip HTML fragment."""
    result = str(html or "")
    while True:
        start = result.find(TOOLTIP_DETAILS_START)
        if start < 0:
            return result
        end = result.find(TOOLTIP_DETAILS_END, start + len(TOOLTIP_DETAILS_START))
        if end < 0:
            return result[:start]
        result = result[:start] + result[end + len(TOOLTIP_DETAILS_END) :]


def build_learning_tooltip_html(
    summary: object,
    *,
    details: object | None = None,
    width: int = 380,
) -> str:
    """Build a compact tooltip with an optional extended learning section."""
    safe_width = max(120, int(width or 380))
    summary_html = _html_text(summary)
    details_text = str(details or "").strip()
    if details_text:
        details_label = QApplication.translate("TooltipManager", "Подробнее")
        details_html = (
            f"{TOOLTIP_DETAILS_START}"
            "<div style='margin-top:8px;padding-top:6px;"
            "border-top:1px solid gray'>"
            "<div style='font-weight:600;margin-bottom:4px'>"
            f"{details_label}"
            "</div>"
            f"{_html_text(details_text)}"
            "</div>"
            f"{TOOLTIP_DETAILS_END}"
        )
    else:
        details_html = ""
    return (
        "<html><body>"
        f"<div style='width:{safe_width}px'>{summary_html}{details_html}</div>"
        "</body></html>"
    )


def prepare_tooltip_html(
    raw: object,
    *,
    width: int = 380,
    details_enabled: bool = True,
) -> str:
    text = str(raw or "")
    if text.strip().startswith("<"):
        return text if details_enabled else strip_tooltip_details(text)
    return build_learning_tooltip_html(text, width=width)


class TooltipManager(QObject):
    def __init__(self, settings_manager, parent=None):
        super().__init__(parent)
        self._sm = settings_manager
        settings = TooltipSettings.load(settings_manager, context="TooltipManager")
        self.enabled = settings.enabled
        self.delay_ms = settings.delay_ms
        self.max_width_px = settings.max_width_px
        self.spoiler_enabled = settings.spoiler_enabled
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._show_pending)
        self._target = None
        self._pos = None
        self._text = ""

    def apply_global_style(self):
        try:
            app = QApplication.instance()
            if app is not None:
                QToolTip.setPalette(app.palette())
            QToolTip.setFont(_tooltip_font(app))
        except Exception:
            pass
        try:
            QToolTip.setShowDelay(int(self.delay_ms))
        except Exception:
            pass

    def install(self):
        app = QApplication.instance()
        if app:
            watch_widget_events(
                app, self, QEvent.Type.ToolTip, QEvent.Type.Leave, QEvent.Type.MouseButtonPress,
            )

    def _cancel_pending(self):
        self._timer.stop()
        self._target = None
        self._pos = None
        self._text = ""

    def _show_pending(self):
        target, pos, text = self._target, self._pos, self._text
        self._cancel_pending()
        if self.enabled and target is not None and isValid(target) and target.isVisible():
            self._show_tooltip(pos, text, target)

    def _show_tooltip(self, pos, text: str, target) -> None:
        QToolTip.showText(
            pos,
            text,
            target,
            QRect(),
            TOOLTIP_DISPLAY_DURATION_MS,
        )

    def set_enabled(self, enabled: bool):
        self.enabled = bool(enabled)
        save_tooltips_enabled(
            self._sm,
            self.enabled,
            context="TooltipManager.set_enabled",
        )
        if not self.enabled:
            self._cancel_pending()
            if QToolTip.isVisible():
                QToolTip.hideText()

    def set_delay_ms(self, ms: int):
        self.delay_ms = normalize_tooltip_delay_ms(
            ms,
            context="TooltipManager.set_delay_ms",
        )
        save_tooltip_delay_ms(
            self._sm,
            self.delay_ms,
            context="TooltipManager.set_delay_ms",
        )
        try:
            QToolTip.setShowDelay(int(self.delay_ms))
        except Exception:
            pass

    def set_max_width(self, px: int):
        self.max_width_px = normalize_tooltip_max_width_px(
            px,
            context="TooltipManager.set_max_width",
        )
        save_tooltip_max_width_px(
            self._sm,
            self.max_width_px,
            context="TooltipManager.set_max_width",
        )

    def set_spoiler_enabled(self, enabled: bool):
        self.spoiler_enabled = bool(enabled)
        save_tooltip_spoiler_enabled(
            self._sm,
            self.spoiler_enabled,
            context="TooltipManager.set_spoiler_enabled",
        )

    def eventFilter(self, obj, event):
        if not isinstance(obj, QObject) or not isinstance(event, QEvent):
            return False
        if isinstance(obj, QWidget) and isinstance(event, QHelpEvent) and event.type() == QEvent.Type.ToolTip:
            self._cancel_pending()
            raw = obj.toolTip()
            if self.enabled and raw:
                self._target = obj
                self._pos = event.globalPos()
                self._text = prepare_tooltip_html(
                    raw,
                    width=int(self.max_width_px),
                    details_enabled=bool(self.spoiler_enabled),
                )
                self._timer.start(int(self.delay_ms))
            return True
        if event.type() in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress):
            self._cancel_pending()
            if QToolTip.isVisible():
                QToolTip.hideText()
        return False
