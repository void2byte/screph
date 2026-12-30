"""A thumbnail of the agent's frame or a one-click return to the person's own frame."""

from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtCore import (
    QAbstractAnimation, QEasingCurve, QEvent, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal, Slot,
)
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QAbstractButton, QMenu

from screen_selector.capture.domain.temporal_identity import TimelinePlacement
from screen_selector.cv.timeline.hover_preview_source import TimelineHoverPreviewSource
from ui_common.agent_glow import draw_agent_border
from ui_common.literal_text import literal_text

from .agent_frame_visit import AgentCanvasHighlight, FrameVisit
from .agent_monitor_picture import MonitorPicture, draw_case, draw_monitor_icon, draw_probe
from .companion_target import current_frame

_WIDTH = {"small": 174, "normal": 224, "large": 294}
_MARGIN = 9
_ICON = 28
_RIGHT_SPACE = 50  # room beside the screen for the agent, even while the figure is off


@dataclass(frozen=True)
class _Preview:
    target: TimelinePlacement
    frame: int
    line: object | None
    returning: bool


class _FoldButton(QAbstractButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("agentMonitorFold")
        self.setFixedSize(_ICON, _ICON)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def paintEvent(self, _event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            draw_monitor_icon(painter, QRectF(self.rect()).center(), folded=False, hover=self.underMouse())


class AgentMonitor(QAbstractButton):
    """The frame belongs to Capture. Only a reduced image lives here, never a camera or a playhead."""

    changed = Signal()
    fold_requested = Signal(bool)
    settings_requested = Signal()
    replay_requested = Signal()
    visit_ready = Signal()

    def __init__(self, window, view):
        pane = window.canvas_workspace.primary_pane()
        super().__init__(pane.scroll_area.viewport())
        self.setObjectName("canvasAgentMonitor")
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        self.setMouseTracking(True)
        self._pointer = None
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide()
        self._window = window
        self._view = view
        self._places = window.agent_places
        self.highlight = AgentCanvasHighlight(window)
        self._preview = None
        self._pressed = None
        self._visit = None
        self._restore = None
        self._arriving = False
        model = window.screen_capture_widget.controller.model
        self._manager = model.frame_manager
        self._source = TimelineHoverPreviewSource(model, parent=self)
        self._source.ready.connect(self._receive)
        self._source.failed.connect(self._failed)
        self._source.invalidated.connect(self._invalidated)
        self._load = QTimer(self, singleShot=True, interval=95, timeout=self._request)
        self._zoom = QVariantAnimation(self)
        self._zoom.setDuration(1100)
        self._zoom.setStartValue(0.)
        self._zoom.setEndValue(1.)
        self._zoom.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._zoom.valueChanged.connect(self._advance_zoom)
        self._zoom.finished.connect(self._schedule_overview)
        self._overview = QTimer(self, singleShot=True, interval=6000, timeout=self._pull_back)
        self._presented = False
        self._progress = 0.
        self._image = None
        self.picture = None
        self._unavailable = False
        self._closed = False
        self._options = None
        self._character = False
        self._expand_small = False
        self._folded = False
        self.fold = _FoldButton(self)
        self.fold.clicked.connect(lambda: self.fold_requested.emit(True))
        self.pressed.connect(self._remember_press)
        self.clicked.connect(self._activate)
        self.parentWidget().installEventFilter(self)
        view.anchors_changed.connect(self.sync)
        view.timeline_frame_activated.connect(self._timeline_activated)
        view.caption.exchange_requested.connect(self._swap)
        self._manager.current_frame_changed.connect(self.sync)
        window.canvas_controller.projection_hub.source_published.connect(
            self._published, Qt.ConnectionType.QueuedConnection)
        self._places.changed.connect(self._guard)
        self._places.reset.connect(self.reset)

    def configure(self, options, *, character):
        previous = self._options
        changed_character = character != self._character
        self._options = options
        self._character = character
        if changed_character:
            self._presented = False
        if previous is not None and previous.collapsed and not options.collapsed:
            self._expand_small = True
        if options.collapsed:
            self._expand_small = False
        self.sync()
        if previous != options:
            self.update()
        if previous and previous.detail != options.detail and self.picture:
            self._start_zoom()
        elif changed_character:
            self._schedule_overview()

    def other_frame(self, line) -> bool:
        if line is None or line.frame is None or line.place.target is None:
            return False
        current = self._manager.get_current_frame_number()
        return current is not None and current >= 0 and line.frame != current

    @property
    def line(self):
        """Only an agent's work is a target for light, gestures and pixel inspection."""
        return self._preview.line if self._preview else None

    def _valid(self, line) -> bool:
        if line is None or line.frame is None or not line.place.highlights_frame:
            return False
        # The view coalesces updates. A decode may finish between "proposed"
        # and "applied" on the same frame, and is still the correct source.
        place = self._places.current(line.place.agent_key)
        return (place is not None and place.target == line.place.target and place.highlights_frame
                and self._places.locate(place.target)[0] == line.frame)

    def _selected(self):
        line = next((x for x in self._view.lines if x.place.agent_key == self._view.shown_key()), None)
        return line if self._valid(line) else None

    def _current_preview(self, line):
        current = self._manager.get_current_frame_number()
        if self._visit:
            frame = self._visit.return_index(self._places, current)
            if frame is not None:
                # The agent may move on during the visit. Keep the person's way back.
                return _Preview(self._visit.home, frame, line if line and line.frame == frame else None, True)
            self._visit = None
            self._arriving = False
        if self.other_frame(line):
            return _Preview(line.place.target, line.frame, line, False)
        return None

    def _still_shown(self):
        return (not self._closed and self._preview is not None and not self._folded
                and self._current_preview(self._selected()) == self._preview)

    @Slot(int)
    def _timeline_activated(self, frame):
        # The timeline owns this seek. Capture the old camera before it changes,
        # then let current_frame_changed and source_published confirm the visit.
        if self._closed or frame == self._manager.get_current_frame_number():
            return
        line = self._selected()
        if line is None or line.frame != frame:
            return
        target = line.place.target
        if self._visit is None:
            self._visit = FrameVisit.start(self._window, self._manager, target)
        elif self._places.locate(self._visit.home)[0] == frame:
            self._restore, self._visit = self._visit, None
        else:
            # Changing agents should keep the person's original way back.
            self._visit = replace(self._visit, away=target)
        self._arriving = self._visit is not None

    @Slot()
    def _published(self):
        if self._closed:
            return
        # Capture removes its loading cover after publishing. This slot runs
        # on the following event turn, when source pixels and camera agree.
        if self._window.capture_bridge.pending_frame_publication() is not None:
            return
        current = self._manager.get_current_frame_number()
        if self._restore:
            visit, self._restore = self._restore, None
            if self._places.locate(visit.home)[0] == current:
                visit.restore(self._window, current)
        self.highlight.update()
        if self._arriving and self._visit:
            self._arriving = False
            self._visit.show(self._window, current)
            line = self._selected()
            if line and line.frame == current and current_frame(self._window, line):
                self.visit_ready.emit()

    @Slot()
    def _guard(self):
        # Drop a revoked or replaced frame immediately. Ordinary updates arrive
        # through anchors_changed once the caption has selected its new line.
        if self.highlight.isVisible() or (self.line and not self._valid(self.line)):
            self.sync()

    @Slot()
    def sync(self):
        if self._closed or self._options is None:
            return
        selected = self._selected()
        if self._restore and self._places.locate(self._restore.home)[0] != self._manager.get_current_frame_number():
            self._restore = None
        preview = self._current_preview(selected)
        self._view.caption.offer_exchange(
            self._address(preview), return_frame=preview.frame if preview and preview.returning else None)
        host = self.parentWidget()
        local = selected if selected and selected.frame == self._manager.get_current_frame_number() else None
        self.highlight.present(local, visiting=self._visit is not None)
        if (not self._options.preview or not host.isVisible() or preview is None
                or min(host.width(), host.height()) < _ICON + _MARGIN * 2):
            self._dismiss()
            return
        old, line = self.line, preview.line
        previous = (self.geometry(), self._folded)
        changed = preview != self._preview
        new_step = line != old and (not line or not old or old.place.operation_id != line.place.operation_id)
        if new_step or (line and old and old.place.phase != line.place.phase):
            self._presented = False
            self._overview.stop()
        # A new phase of the same step only changes the overlay. An earlier
        # worker may still be decoding it, so do not ask it to start again.
        same_image = (self._preview is not None and self._preview.target == preview.target
                      and self._preview.frame == preview.frame)
        self._preview = preview
        self._arrange()
        if not same_image or self._folded and not previous[1]:
            self._release()
        if self._folded and not previous[1]:
            self._source.invalidate()
        if not self._folded:
            if self._image is None:
                if not self._load.isActive() and (not same_image or previous[1] or self._unavailable and changed):
                    self._unavailable = False
                    self._load.start()
            elif changed and (not old or not line or old.place != line.place):
                # Resolving name collisions or changing a filter updates the
                # caption only. Keep the current crop and its review timer.
                self._set_picture(new_step=new_step)
        if not changed and previous == (self.geometry(), self._folded) and self.isVisible():
            return
        self._describe()
        if self.isHidden():
            self.show()
        self.raise_()
        self.update()
        self.changed.emit()

    def _arrange(self):
        host = self.parentWidget()
        width, height = host.width(), host.height()
        # At ordinary desk sizes this takes about five percent of the pane.
        # Shrink first, then offer a single restore target in a narrow split.
        tight = width < 440 or height < 290
        if not tight:
            self._expand_small = False
        self._folded = self._options.collapsed or (tight and not self._expand_small) or not self._can_expand()
        if self._folded:
            size = QSize(_ICON, _ICON)
        else:
            preferred = _WIDTH[self._options.size]
            fraction = preferred / _WIDTH["normal"]
            cap = min(width - _RIGHT_SPACE - _MARGIN * 2, int((height - 56) * 16 / 9))
            w = min(cap, preferred, max(136, round(min(width * .24, height * .38) * fraction)))
            size = QSize(w, round(w * 9 / 16) + (42 if self._character else 32))
        self.setGeometry(_MARGIN, height - _MARGIN - size.height(), size.width(), size.height())
        self.fold.setVisible(not self._folded)
        self.fold.move(self.width() - _ICON - 1, 0)

    def _describe(self):
        number = self._preview.frame + 1
        if self._preview.returning:
            title = self.tr("Ваш кадр {number}").format(number=number)
            heading = (self.tr("Ваш кадр {number} · Агент здесь") if self.line
                       else self.tr("Ваш кадр {number} · Вернуть"))
            self._titles = (heading.format(number=number), title)
            action = self.tr("Вернуть свой кадр на холст")
        else:
            title = self.tr("Агент · кадр {number}").format(number=number)
            self._titles = self._agent_titles(title, number)
            action = self.tr("Поменять кадры местами")
        self.fold.setAccessibleName(self.tr("Свернуть миниатюру"))
        self.fold.setToolTip(self.fold.accessibleName())
        hint = self.tr("Развернуть миниатюру") if self._folded and self._can_expand() else action
        self.setAccessibleName(f"{hint} · {title}")
        details = self.line.hint if self.line else title
        self.setToolTip(literal_text(f"{details}\n{hint}"))

    def _agent_titles(self, title, number):
        place = self.line.place
        short = ""
        if place.phase == "proposed" and place.regions:
            short = self.tr("Предложено {count}").format(count=len(place.regions))
        elif place.phase == "applied" and place.regions:
            wording = (self.tr("Добавлено {count}") if place.kind == "canvas.create_regions"
                       else self.tr("Изменено {count}"))
            short = wording.format(count=len(place.regions))
        elif place.phase == "done" and place.found is not None:
            short = self.tr("Найдено {count}").format(count=place.found)
        elif place.phase == "done" and place.image_delivered is not None:
            short = self.tr("Изображение передано") if place.image_delivered else self.tr("Только данные")
        elif place.method:
            short = place.method
        elif place.phase == "running":
            short = self.tr("В работе")
        concise = self.tr("Агент · {number}").format(number=number)
        if short:
            return (f"{title} · {short}", f"{concise} · {short}", title, concise)
        return (title, concise)

    @Slot()
    def _request(self):
        if self._still_shown():
            self._source.request(self._preview.frame, QSize(768, 768))

    @Slot(int, QImage)
    def _receive(self, index, image):
        if not self._still_shown() or index != self._preview.frame:
            return
        self._image = image
        self._set_picture()
        self.changed.emit()

    def _set_picture(self, *, new_step=False):
        updated = MonitorPicture.from_frame(self._image, self.line.place if self.line else None)
        approach = (self.picture is None or self.picture.focus != updated.focus
                    or self.picture.size != updated.size)
        self.picture = updated
        if approach:
            self._start_zoom()
        elif new_step:
            self.replay()
        else:
            self._schedule_overview()
        self.update()

    def _start_zoom(self):
        self._overview.stop()
        self._zoom.stop()
        self._progress = 0.
        if self.picture and self.picture.detail_scale > 1.1 and self._options.detail:
            self._zoom.setDirection(QAbstractAnimation.Direction.Forward)
            self._zoom.start()
            if self._pointer is not None:
                self._zoom.pause()
        self.update()

    def _advance_zoom(self, progress):
        self._progress = progress
        self.update()

    def presented(self):
        """A long flight to the monitor must not consume the time for reviewing the result."""
        if not self._presented:
            self._presented = True
            self._schedule_overview()

    def replay(self):
        self._presented = False
        self._overview.stop()
        if self._zoom.direction() == QAbstractAnimation.Direction.Backward and self._progress > 0.:
            self._zoom.setDirection(QAbstractAnimation.Direction.Forward)
        elif self.picture and not self._progress:
            self._start_zoom()
        self._schedule_overview()

    def _schedule_overview(self):
        self._overview.stop()
        if (self.line and self.picture and self._progress == 1. and self._pointer is None
                and (self._presented or not self._character) and self.line.place.phase in ("applied", "done")):
            self._overview.start()

    def _pull_back(self):
        if self.picture and self._progress == 1.:
            self._overview.stop()
            self._zoom.setDirection(QAbstractAnimation.Direction.Backward)
            self._zoom.start()

    @Slot(int, str)
    def _failed(self, index, _reason):
        if self._still_shown() and index == self._preview.frame:
            self._unavailable = True
            self.update()
            self.changed.emit()

    @Slot()
    def _invalidated(self):
        if self._preview and not self._closed and not self._folded:
            self._clear()

    def _release(self):
        self._load.stop()
        self._overview.stop()
        self._zoom.stop()
        self._image = self.picture = None
        self._pointer = None
        self._unavailable = False
        self._source.cancel()

    def _clear(self):
        self._preview = None
        self._pressed = None
        self.hide()
        self._release()
        self._titles = ()
        self.setToolTip("")
        self.setAccessibleName("")
        self.changed.emit()

    def _dismiss(self):
        if self._preview is not None:
            self._clear()
            self._source.invalidate()

    @Slot()
    def reset(self):
        self._visit = self._restore = None
        self._arriving = False
        self._view.caption.offer_exchange(None)
        self.highlight.present(None)
        self._dismiss()

    def cleanup(self):
        self._closed = True
        self.reset()
        self._source.close()

    def _can_expand(self):
        return self.parentWidget().width() >= 196 and self.parentWidget().height() >= 136

    def _address(self, preview):
        if preview is None:
            return None
        return (preview.target, preview.returning, self._manager.get_current_frame_number(),
                preview.line.place.agent_key if preview.line else None)

    @Slot()
    def _remember_press(self):
        self._pressed = self._address(self._preview)

    @Slot()
    def _activate(self):
        if self._pressed is None or self._pressed != self._address(self._preview):
            return
        if self._folded and self._can_expand():
            self._expand_small = True
            self.fold_requested.emit(False)
        else:
            self._swap(self._pressed)

    @Slot(object)
    def _swap(self, address):
        if self._closed or address is None:
            return
        # A caption click can request the exchange without a visible thumbnail.
        preview = self._current_preview(self._selected())
        if preview is None or self._address(preview) != address:
            self.sync()
            return
        # Capture emits current_frame_changed synchronously inside visit_frame.
        # Prepare both roles before the signal; roll back if navigation is refused.
        visit = self._visit
        if preview.returning:
            self._visit, self._restore = None, visit
        else:
            self._visit = FrameVisit.start(self._window, self._manager, preview.target)
            if self._visit is None:
                self._window.statusBar().showMessage(self.tr("Для обмена откройте исходный кадр таймлайна на холсте."), 5000)
                return
            self._restore = None
        self._arriving = not preview.returning
        ok, reason = self._places.visit_frame(preview.target)
        if not ok:
            self._visit, self._restore, self._arriving = visit, None, False
            self._window.statusBar().showMessage(reason, 5000)
        self.sync()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        address = self._address(self._preview)
        action = self.tr("Вернуть свой кадр на холст") if self._visit else self.tr("Поменять кадры местами")
        menu.addAction(action, lambda: self._swap(address))
        if self.line:
            key = self.line.place.agent_key
            menu.addAction(self.tr("Подробности шага…"), lambda: self._view.open_details(key))
        if self._character and self.picture is not None and self.line:
            replay = menu.addAction(self.tr("Повторить анимацию"))
            replay.setObjectName("replayMonitor")
            replay.triggered.connect(self.replay_requested)
        if self.picture and self.picture.detail_scale > 1.1 and self._options.detail:
            if self._progress == 1.:
                menu.addAction(self.tr("Показать весь кадр"), self._pull_back)
            elif not self._progress:
                menu.addAction(self.tr("Приблизить правку"), self._start_zoom)
        menu.addAction(self.tr("Настройки Скрепа…")).triggered.connect(self.settings_requested)
        menu.popup(event.globalPos())

    def eventFilter(self, watched, event):
        if watched is self.parentWidget() and event.type() in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.Resize):
            self.sync()
        return False

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange and self._preview is not None:
            self._describe()
        super().changeEvent(event)

    @property
    def expanded(self):
        return self._preview is not None and self.isVisible() and not self._folded

    @property
    def screen(self):
        margin = 5 if self._character else 3
        return QRectF(self.rect()).adjusted(margin, 26, -margin, -16 if self._character else -5)

    def projection(self):
        return self.picture.projection(self.screen, self._progress)

    def mouseMoveEvent(self, event):
        self._pointer = event.position() if not event.buttons() else None
        self._overview.stop()
        if self._zoom.state() == QAbstractAnimation.State.Running:
            self._zoom.pause()
        if self._options.inspect and self.picture:
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._pointer is not None:
            self._pointer = None
            self.update()
        if self._zoom.state() == QAbstractAnimation.State.Paused:
            self._zoom.resume()
        else:
            self._schedule_overview()
        super().leaveEvent(event)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip and self.inspection() is not None:
            return True  # Leave the image unobscured while inspecting it.
        return super().event(event)

    def inspection(self):
        """Return the local pointer and source pixel. Never report a decoder's reduced indices."""
        point = self._pointer
        if (point is None or self.line is None or self.picture is None or not self._options.inspect
                or self.picture.size != self.line.place.source_size or not self.screen.contains(point)):
            return None
        bounds = self.projection()
        width, height = self.picture.size
        x = (point.x() - bounds.left()) * width / bounds.width()
        y = (point.y() - bounds.top()) * height / bounds.height()
        if 0 <= x < width and 0 <= y < height:
            return point, int(x), int(y)
        return None

    def interest(self):
        sample = self.inspection()
        if sample:
            return sample[0]
        if self.picture and not self.picture.focus.isEmpty():
            bounds = self.projection()
            center = self.picture.focus.center()
            w, h = self.picture.size
            return bounds.topLeft() + QPointF(center.x() * bounds.width() / w, center.y() * bounds.height() / h)
        return self.screen.center()

    def paintEvent(self, _event):
        if self._preview is None:
            return
        with QPainter(self) as painter:
            rect = QRectF(self.rect())
            if self._folded:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                draw_monitor_icon(painter, rect.center(), folded=True, hover=self.underMouse())
                return
            frame = rect.adjusted(1., 1., -1., -11. if self._character else -1.)
            place = self.line.place if self.line else None
            sample = self.inspection()
            draw_case(painter, frame, self.screen, character=self._character,
                      active=bool(place and place.phase == "running"),
                      proposed=bool(place and place.phase == "proposed"), titles=self._titles)
            if self.picture:
                self.picture.draw(painter, self.screen, self._progress)
                if place:
                    draw_agent_border(painter, self.screen.intersected(self.projection()), 6.)
                if sample is not None:
                    draw_probe(painter, self.screen, sample)
            else:
                message = self.tr("Нет снимка") if self._unavailable else self.tr("Загрузка…")
                painter.drawText(self.screen, Qt.AlignmentFlag.AlignCenter, message)
