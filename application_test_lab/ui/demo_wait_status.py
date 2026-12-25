"""Visible, bounded progress during genuinely silent operational waits."""
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget
from shiboken6 import isValid


class DemoWaitStatus(QFrame):
    def __init__(self, execution, host):
        super().__init__(host)
        self.execution = execution
        self.setObjectName("demoWaitStatus")
        self.setProperty("robotSurfaceOverlay", True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setAutoFillBackground(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        self.title = QLabel(self)
        self.reason = QLabel(self)
        self.reason.setWordWrap(True)
        self.reason.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.title)
        layout.addWidget(self.reason)
        self.wait_id = None
        self.row = None
        self.elapsed = 0.
        self._second = None
        self.hide()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self._refresh()
        super().changeEvent(event)

    def _refresh(self):
        self.title.setText(QCoreApplication.translate("DemoWaitStatus", "Ожидание результата · {seconds} с").format(
            seconds=int(self.elapsed)))
        if self.row is not None:
            self.reason.setText(self.row["reason"])

    def present(self, wait_id, reason, elapsed):
        from ..demo_timing import emit_timing
        if self.wait_id != wait_id:
            self.finish("replaced")
            self.wait_id = wait_id
            self.row = dict(wait_id=wait_id, reason=str(reason), status="showing",
                            shown_at_active_s=self.execution.clock.elapsed(), wait_seconds=elapsed)
            rows = self.execution.final_evidence.setdefault("demo_silent_waits", [])
            rows.append(self.row)
            del rows[:-128]
            emit_timing(self.execution, "demo_wait_status", wait_id=wait_id, phase="shown", reason=str(reason))
        self.elapsed = elapsed
        self.row["wait_seconds"] = round(elapsed, 3)
        if self._second != int(elapsed) or not self.isVisible():
            self._second = int(elapsed)
            self._refresh()
            host = self.parentWidget()
            self.setFixedWidth(min(420, max(160, host.width()-32)))
            self.adjustSize()
            self.move(max(8, host.width()-self.width()-16), max(8, host.height()-self.height()-16))
            self.show()
            self.raise_()

    def finish(self, reason="completed"):
        if self.row is not None:
            from ..demo_timing import emit_timing
            self.row.update(status="completed" if reason == "completed" else "hidden", end_reason=reason,
                            visible_seconds=round(max(0., self.execution.clock.elapsed()-self.row["shown_at_active_s"]), 3))
            emit_timing(self.execution, "demo_wait_status", wait_id=self.wait_id, phase="hidden", reason=reason)
        self.wait_id = self.row = self._second = None
        self.hide()


def update_wait_status(execution, wait_id, reason, elapsed, *, completed, timed_hold):
    """Run from the source wait predicate; never create another polling timer."""
    if not str(getattr(execution, "scenario_id", "")).startswith(("demo.", "agent.annotation-demo.")):
        return
    if getattr(execution, "clock", None) is None:
        return
    card = getattr(execution, "_demo_wait_status", None)
    if card is not None and not isValid(card):
        card = execution._demo_wait_status = None
    voice = getattr(execution, "demo_narration", None)
    cursor = getattr(execution, "cursor", None)
    if isinstance(cursor, QWidget) and not isValid(cursor):
        cursor = None
    motion = bool(cursor is not None and (getattr(cursor, "tracing", False) or
        (getattr(getattr(cursor, "timer", None), "isActive", lambda: False)()
         and getattr(cursor, "clock", None) is not None
         and cursor.clock.elapsed() < getattr(cursor, "duration", 0))))
    editor = getattr(execution, "demo_editor", None)
    zoom = getattr(editor, "zoom", None)
    zoom_busy = zoom is not None and isValid(zoom) and zoom.busy
    if completed or timed_hold or elapsed < 2. or bool(getattr(voice, "busy", False)) or motion or zoom_busy:
        if card is not None and card.wait_id == wait_id:
            card.finish("completed" if completed else "presentation_resumed")
        return
    host = getattr(execution, "host", None)
    if not isinstance(host, QWidget) or not isValid(host) or not host.isVisible():
        if card is not None:
            card.finish("host_unavailable")
        return
    from ..demo_humor import fill_silent_wait
    if fill_silent_wait(execution, wait_id):
        if card is not None:
            card.finish("presentation_resumed")
        return
    if card is not None and card.parentWidget() is not host:
        card.finish("host_changed")
        card.deleteLater()
        card = None
    if card is None:
        if getattr(execution, "final_evidence", None) is None:
            execution.final_evidence = {}
        card = execution._demo_wait_status = DemoWaitStatus(execution, host)
        def close_card():
            if isValid(card):
                card.finish("closed")
                card.deleteLater()
        execution.finishing.connect(close_card)
    card.present(wait_id, reason, elapsed)
