from PySide6.QtCore import QObject, QEvent, QTimer
from PySide6.QtWidgets import QToolTip, QApplication
from PySide6.QtGui import QPalette, QColor, QFont


class TooltipManager(QObject):
    def __init__(self, settings_manager):
        super().__init__()
        self._sm = settings_manager
        self.enabled = bool(self._get("ui.tooltips_enabled", True, bool))
        self.delay_ms = int(self._get("ui.tooltip_show_delay_ms", 1000, int))
        self.max_width_px = int(self._get("ui.tooltip_max_width_px", 380, int))
        self.spoiler_enabled = bool(self._get("ui.tooltip_spoiler_enabled", True, bool))
        self._timer = None
        self._target = None
        self._pos = None
        self._text = ""

    def _get(self, key, default, t):
        try:
            return self._sm.get_setting(key, default, expected_type=t)
        except Exception:
            return default

    def apply_global_style(self):
        try:
            pal = QToolTip.palette()
            pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(30, 30, 30))
            pal.setColor(QPalette.ColorRole.ToolTipText, QColor(245, 245, 245))
            QToolTip.setPalette(pal)
            QToolTip.setFont(QFont("", 11))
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

    def set_enabled(self, enabled: bool):
        self.enabled = bool(enabled)
        try:
            self._sm.set_setting("ui.tooltips_enabled", self.enabled)
        except Exception:
            pass
        if not self.enabled:
            try:
                if QToolTip.isVisible():
                    QToolTip.hideText()
            except Exception:
                pass

    def set_delay_ms(self, ms: int):
        self.delay_ms = int(ms)
        try:
            self._sm.set_setting("ui.tooltip_show_delay_ms", self.delay_ms)
        except Exception:
            pass
        try:
            QToolTip.setShowDelay(int(self.delay_ms))
        except Exception:
            pass

    def set_max_width(self, px: int):
        self.max_width_px = int(px)
        try:
            self._sm.set_setting("ui.tooltip_max_width_px", self.max_width_px)
        except Exception:
            pass

    def set_spoiler_enabled(self, enabled: bool):
        self.spoiler_enabled = bool(enabled)
        try:
            self._sm.set_setting("ui.tooltip_spoiler_enabled", self.spoiler_enabled)
        except Exception:
            pass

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
                is_html = raw.strip().startswith("<")
                if is_html:
                    content = raw
                else:
                    esc = (
                        raw.replace("&", "&amp;")
                        .replace("<", "&lt;")
                        .replace(">", "&gt;")
                        .replace("\n", "<br>")
                    )
                    content = esc
                if self.spoiler_enabled:
                    spoiler = (
                        "<div style='margin-top:6px;color:#aaaaaa'>"
                        + QApplication.translate(
                            "TooltipManager",
                            'Подсказки можно отключить: меню "Вид" → "Показывать подсказки"',
                        )
                        + "</div>"
                    )
                else:
                    spoiler = ""
                if is_html:
                    try:
                        wrapped = content.replace(
                            "</body></html>", f"{spoiler}</body></html>"
                        )
                    except Exception:
                        wrapped = content
                else:
                    wrapped = f"<html><body><div style='width:{int(self.max_width_px)}px'>{content}{spoiler}</div></body></html>"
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
                        lambda: QToolTip.showText(self._pos, self._text, self._target)
                    )
                    self._timer.start()
                except Exception:
                    QToolTip.showText(event.globalPos(), wrapped, obj)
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
