"""Captions inside the real window and an extension of the existing DemoCursor."""
from __future__ import annotations
from math import isfinite
from weakref import ref
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, Signal
from shiboken6 import isValid
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractScrollArea, QAbstractSlider, QComboBox, QFrame,
    QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
)
from ui_common.presentation_cursor import DemoCursor
from .clock import CursorClock
from ui_common.cursor_placement import place_near_cursor


class _TransientHostGuard:
    """Return presentation children before a transient host destroys them."""

    def __init__(self, widget, home):
        self._widget, self._home = ref(widget), ref(home)
        self._connection = None

    def watch(self, host):
        if self._connection is not None:
            QObject.disconnect(self._connection)
            self._connection = None
        if host is not self._home():
            self._connection = host.destroyed.connect(self._host_destroyed)

    def _host_destroyed(self):
        self._connection = None
        widget, home = self._widget(), self._home()
        if widget is not None and home is not None and isValid(widget) and isValid(home):
            # QObject emits destroyed before deleting children. Do not map a
            # cursor position through the dying QWidget or call its methods.
            widget._restore_home(home)


class CanvasTarget:
    """Minimal geometric projection for DemoCursor; not a fake QWidget."""
    def __init__(self, scene, x: float, y: float):
        self.scene, self.x, self.y = scene, x, y

    def isVisible(self):
        return self.scene.view.isVisible()

    def rect(self):
        return QRect(-5, -5, 11, 11)

    def mapTo(self, parent, point):
        return self.scene.view.mapTo(parent, self.scene.point(self.x, self.y) + point)


class TourCursor(DemoCursor):
    position_changed = Signal(QPointF)

    def __init__(self, parent, *, active_clock=None, timing=None):
        self._trace = None
        super().__init__(parent, timing=timing)
        self._host_guard = _TransientHostGuard(self, parent)
        if active_clock is not None:
            self.clock = CursorClock(active_clock)
            self._now = active_clock.elapsed
        self.setObjectName('ScrephTourCursor')
        self.timer.setInterval(16)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.trace_error = ""

    def set_host(self, host):
        self._host_guard.watch(host)
        super().set_host(host)

    def _restore_home(self, host):
        self.setParent(host)
        self.stop()
        self.setGeometry(host.rect())

    @property
    def tracing(self):
        return self._trace is not None

    def _motion_active(self):
        return self.tracing or super()._motion_active()

    def plan_action(self, kind, target, *, lead_seconds=0., action_seconds=0., position=None, identity=None):
        """Publish keyboard/modifier attention without moving or delaying input.

        A large keyboard container retains its existing authored work point
        when that point belongs to the target. Ordinary controls use their own
        visible geometry. Coordinates remain local to this cursor's host.
        """
        if kind not in {"key", "modifier", "scroll"}:
            raise ValueError("Unknown presentation action: " + kind)
        if not all(isfinite(value) and value >= 0 for value in (lead_seconds, action_seconds)):
            raise ValueError("Action durations must be finite and nonnegative")
        rectangle = QRectF(self._rectangle(target))
        if rectangle.isEmpty():
            return None
        host = self.parentWidget()
        rectangle.translate(-QPointF(host.mapToGlobal(QPoint())))
        if position is not None:
            point = QPointF(target.mapTo(host, position))
            rectangle = QRectF(point.x()-1, point.y()-1, 2, 2)
        elif (rectangle.width() > host.width()*.5 or rectangle.height() > host.height()*.5):
            frame = self.frame_rect
            if not frame.isEmpty() and rectangle.contains(frame.center()):
                rectangle = QRectF(frame.center().x()-1, frame.center().y()-1, 2, 2)
        if identity is None:
            self._action_serial += 1
            identity = self._action_serial
        local = rectangle.translated(QPointF(host.mapToGlobal(QPoint())-target.mapToGlobal(QPoint())))
        self.action_forecast = dict(id=identity, kind=kind,
            lead_s=lead_seconds, duration_s=lead_seconds+action_seconds,
            from_point=QPointF(self.position), target_rect=rectangle, issued_at=self._now(),
            target_widget=ref(target), target_local_rect=local)
        canvas = isinstance(target, QGraphicsView) or isinstance(target.parentWidget(), QGraphicsView)
        control = isinstance(target, (QAbstractButton, QAbstractScrollArea, QAbstractSlider, QComboBox, QLineEdit))
        container = target is host or (not control and target.focusProxy() is None
                                       and target.focusPolicy() == Qt.FocusPolicy.NoFocus)
        frame = self.frame_rect
        authored_frame = not frame.isEmpty() and QRectF(self._rectangle(target)).translated(
            -QPointF(host.mapToGlobal(QPoint()))).contains(frame.center())
        local_work = canvas or (container and authored_frame)
        work = frame if local_work and not frame.isEmpty() else rectangle
        work_target = target.focusProxy() or target
        work_local = work.translated(QPointF(host.mapToGlobal(QPoint())-work_target.mapToGlobal(QPoint())))
        self.action_forecast.update(work_widget=ref(work_target), work_full_widget=not local_work,
                                    work_local_rect=work_local)
        self.action_planned.emit(dict(self.action_forecast))
        return self.action_forecast["id"]

    def trace(self, resolve, duration, *, on_progress=None, reduced_motion=False):
        """One monotonic animation clock drives both the cursor and its geometry."""
        self._trace = (resolve, on_progress)
        self.trace_error = ""
        self.duration = max(1, duration)
        self.reduced_motion = reduced_motion
        self.resolve = None
        self._highlight_resolve = None
        self._highlight_timer.stop()
        self.clock.start()
        self.timer.start()
        self._refresh()
        # The initial path point is already resolved by the normal refresh.
        # Publish its budget before the first travelling tick, without reading
        # the path resolver twice or applying on_progress ahead of its clock.
        forecast = self.action_forecast
        identity = (forecast["id"] if forecast is not None and forecast["kind"] == "drag"
                    and self._now() <= forecast["issued_at"]+forecast["duration_s"] else None)
        self._announce_action(self.duration / 1000, kind="drag", identity=identity, in_action=True)

    def stop(self, *, keep_position=False):
        self._trace = None
        super().stop(keep_position=keep_position)

    def resume(self):
        super().resume()
        if self._trace is not None:
            self.timer.start()

    def freeze(self):
        """Keep the cursor at its last point while the old target moves or scrolls."""
        self._trace = None
        self.resolve = None
        if not self._feedback_active():
            self.timer.stop()

    def point(self, resolve, duration, *, reduced_motion, adaptive=True):
        self._trace = None
        return super().point(resolve, duration, reduced_motion=reduced_motion, adaptive=adaptive)

    def _refresh(self):
        if self._trace is not None:
            resolve, update = self._trace
            fraction = 1.0 if self.reduced_motion else min(1.0, self.clock.elapsed() / self.duration)
            try:
                if update:
                    update(fraction)
                target = resolve(fraction)
                if not target.isVisible():
                    raise RuntimeError("Animation target is no longer visible")
                if self._set_target(target) is None:
                    raise RuntimeError("Animation target is outside the visible area")
                self.position = QPointF(self.target_rect.center())
                self._has_position = True
                self.show()
                self.raise_()
                self._request_repaint()
                self.position_changed.emit(QPointF(self.position))
                if fraction >= 1:
                    self._trace = None
                    self._highlight_resolve = lambda: resolve(1.0)
                    self._highlight_timer.start()
                    if not self._feedback_active():
                        self.timer.stop()
            except Exception as exc:
                self.trace_error = str(exc)
                self.stop()
            return
        super()._refresh()
        if self.isVisible():
            self.position_changed.emit(QPointF(self.position))


class TourOverlay(QFrame):
    description_finished = Signal()
    pause_requested = Signal()
    cancel_requested = Signal()

    def __init__(self, host, *, max_width=460):
        super().__init__(host)
        self._max_width = max(360, int(max_width))
        self.setObjectName('ScrephTourOverlay')
        self.setAutoFillBackground(True)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._host = host
        self._host_guard = _TransientHostGuard(self, host)
        self._anchor = QPoint(host.width() // 2, host.height() // 3)
        self._avoid_rect = None
        self.hints_enabled = True
        font = self.font()
        font.setPointSizeF(11.0)
        self.setFont(font)
        # Intentional tutorial skin: recognisable over either application theme.
        self.setStyleSheet('''
            QFrame#ScrephTourOverlay { background: #102736; color: #f4f8fb;
                border: 1px solid #66e0cc; border-left: 4px solid #66e0cc; border-radius: 4px; }
            QFrame#ScrephTourOverlay QLabel { color: #f4f8fb; background: transparent; border: 0; }
            QLabel#ScrephTourBadge { color: #84eedc; font-size: 10pt; font-weight: 700; }
            QLabel#ScrephTourTitle { font-size: 13pt; font-weight: 700; }
            QLabel#ScrephTourStatus { color: #b2f1df; background: #193d45; padding: 8px; border-radius: 3px; }
            QFrame#ScrephTourOverlay QPushButton { background: #244656; color: #f4f8fb;
                border: 1px solid #527382; border-radius: 3px; padding: 5px 9px; }
            QFrame#ScrephTourOverlay QPushButton:hover { background: #365c6b; }
            QFrame#ScrephTourOverlay QPushButton:focus { border: 2px solid #84eedc; }
        ''')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 12, 12)
        layout.setSpacing(10)
        header = QHBoxLayout()
        self.badge = QLabel(self.tr('ПОДСКАЗКА ТУРА'), self)
        self.badge.setObjectName('ScrephTourBadge')
        header.addWidget(self.badge, 1)
        self.title = QLabel(self)
        self.title.setObjectName('ScrephTourTitle')
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(True)
        bold = self.title.font()
        bold.setBold(True)
        self.title.setFont(bold)
        self.pause_button = QPushButton(self.tr('Пауза'), self)
        self.pause_button.setObjectName('ScrephTourPause')
        self.cancel_button = QPushButton('×', self)
        self.cancel_button.setObjectName('ScrephTourCancel')
        self.cancel_button.setAccessibleName(self.tr('Отменить тур'))
        self.cancel_button.setToolTip(self.tr('Отменить тур'))
        for button in (self.pause_button, self.cancel_button):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            header.addWidget(button)
        layout.addLayout(header)
        layout.addWidget(self.title)
        self.caption = QLabel(self)
        self.narration = QLabel(self)
        self.status = QLabel(self)
        self.status.setObjectName('ScrephTourStatus')
        for label in (self.caption, self.narration, self.status):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            layout.addWidget(label)
        self.pause_button.clicked.connect(self.pause_requested.emit)
        self.cancel_button.clicked.connect(self.cancel_requested.emit)
        host.installEventFilter(self)

    def set_host(self, host):
        if isValid(self._host):
            self._host.removeEventFilter(self)
        self._host_guard.watch(host)
        self.setParent(host)
        self._host = host
        self._anchor = QPoint(host.width() // 2, host.height() // 3)
        self._avoid_rect = None
        host.installEventFilter(self)
        self.reflow()
        self.setVisible(self.hints_enabled)

    def _restore_home(self, host):
        self.setParent(host)
        self._host = host
        self._anchor = QPoint(host.width() // 2, host.height() // 3)
        self._avoid_rect = None
        host.installEventFilter(self)
        self.hide()

    def present(self, step: dict, narration: str, *, preparing: bool = False):
        self.title.setText(f"{step['id']} · {step['title']}")
        self.caption.setText(step['on_screen'])
        self.narration.setText(narration)
        self.set_status(self.tr('Подготовка главы — не входит в монтаж') if preparing
                        else self.tr('Выполнение — результат ещё не подтверждён'))
        self.reflow()
        self.show()
        self.raise_()
        if not self.hints_enabled:
            self.hide()

    def set_hints_enabled(self, enabled):
        self.hints_enabled = bool(enabled)
        if self.hints_enabled:
            self.reflow()
        self.setVisible(self.hints_enabled)

    def set_status(self, text: str):
        self.status.setText(text)
        self.reflow()

    def set_paused(self, paused: bool):
        self.pause_button.setText(self.tr('Продолжить') if paused else self.tr('Пауза'))
        if paused:
            self.set_status(self.tr('Пауза. Уже отправленная операция может завершиться.'))

    def avoid(self, rectangle: QRect):
        self._avoid_rect = QRect(rectangle)
        self._reposition()

    def follow_cursor(self, position: QPointF):
        source = self.sender()
        parent = source.parentWidget() if isinstance(source, DemoCursor) else None
        self._anchor = (self._host.mapFromGlobal(parent.mapToGlobal(position.toPoint()))
                        if parent is not None and parent is not self._host else position.toPoint())
        self._reposition()

    def _reposition(self):
        bounds = self._host.rect().adjusted(12, 12, -12, -12)
        point = place_near_cursor(self._anchor, self.size(), bounds, gap=24,
                                  avoid=self._avoid_rect)
        self.move(point)

    def reflow(self):
        if not self.hints_enabled:
            self.setProperty('tourLayoutError', None)
            return
        width = min(self._max_width, self._host.width() - 24)
        if width < 360:
            raise RuntimeError('Окно слишком узкое для читаемых подписей тура')
        self.setFixedWidth(width)
        self.ensurePolished()
        self.layout().invalidate()
        self.layout().activate()
        height = max(self.sizeHint().height(), self.minimumSizeHint().height(),
                     self.layout().totalHeightForWidth(width))
        if height > self._host.height() - 24:
            raise RuntimeError('Полный текст плашки не помещается в кадр; увеличьте viewport')
        self.resize(width, height)
        self._reposition()
        self.setProperty('tourLayoutError', None)

    def eventFilter(self, watched, event):
        if watched is self._host and event.type() == QEvent.Type.Resize:
            # The execution check records the geometry error; we do not raise from the Qt event filter.
            try:
                self.reflow()
            except RuntimeError as exc:
                self.setProperty('tourLayoutError', str(exc))
        return super().eventFilter(watched, event)

    def dispose(self):
        if isValid(self._host):
            self._host.removeEventFilter(self)
        self.hide()
        self.deleteLater()
