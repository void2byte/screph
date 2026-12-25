from html import escape

from PySide6.QtCore import QObject, QEvent, QRect, QTimer
from PySide6.QtWidgets import QToolTip, QApplication
from PySide6.QtGui import QFont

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
    def __init__(self, settings_manager):
        super().__init__()
        self._sm = settings_manager
        settings = TooltipSettings.load(settings_manager, context="TooltipManager")
        self.enabled = settings.enabled
        self.delay_ms = settings.delay_ms
        self.max_width_px = settings.max_width_px
        self.spoiler_enabled = settings.spoiler_enabled
        self._timer = None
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
            app.installEventFilter(self)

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
            try:
                if QToolTip.isVisible():
                    QToolTip.hideText()
            except Exception:
                pass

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
        try:
            if event and event.type() == QEvent.Type.ToolTip:
                if not self.enabled:
                    return True
                try:
                    raw = obj.toolTip()
                except Exception:
                    raw = ""
                if not raw:
                    return True
                wrapped = prepare_tooltip_html(
                    raw,
                    width=int(self.max_width_px),
                    details_enabled=bool(self.spoiler_enabled),
                )
                try:
                    if self._timer and self._timer.isActive():
                        self._timer.stop()
                    self._target = obj
                    self._pos = event.globalPos()
                    self._text = wrapped
                    self._timer = QTimer(self)
                    self._timer.setSingleShot(True)
                    self._timer.setInterval(int(self.delay_ms))
                    self._timer.timeout.connect(
                        lambda: self._show_tooltip(
                            self._pos,
                            self._text,
                            self._target,
                        )
                    )
                    self._timer.start()
                except Exception:
                    self._show_tooltip(event.globalPos(), wrapped, obj)
                return True
            elif event and event.type() in (
                QEvent.Type.Leave,
                QEvent.Type.MouseButtonPress,
            ):
                try:
                    if self._timer and self._timer.isActive():
                        self._timer.stop()
                    if QToolTip.isVisible():
                        QToolTip.hideText()
                except Exception:
                    pass
        except Exception:
            pass
        return False
