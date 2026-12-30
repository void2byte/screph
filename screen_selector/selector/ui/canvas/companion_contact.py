"""Direct interaction with the optional character. The Canvas still owns every other gesture."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer, Slot
from PySide6.QtGui import QCursor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from screen_selector.selector.application.canvas_object_inventory import object_item

from .actions.selection import set_to_extend
from .companion_speech import CompanionSpeech
from .companion_talk import CompanionTalk, TalkChoices, TalkFacts, fill_talk_menu


def figure_rect(actor):
    """The rig, without the transient trail, in its host's coordinates."""
    bounds = actor.robot.mapRectToScene(actor.robot.paint_bounds(include_boost=False))
    rect = actor.mapFromScene(bounds).boundingRect()
    return rect.translated(actor.viewport().mapTo(actor.parentWidget(), rect.topLeft()) - rect.topLeft())


def touches_robot(actor, global_point, *, radius=0):
    """Sample the silhouette. The small header figure gets two pixels of leeway."""
    if not actor.isVisible():
        return False
    point = actor.robot.mapFromScene(actor.mapToScene(actor.viewport().mapFromGlobal(global_point)))
    if not actor.robot.paint_bounds(include_boost=False).contains(point):
        return False
    side = 2 * radius + 1
    sample = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
    sample.fill(Qt.GlobalColor.transparent)
    with QPainter(sample) as painter:
        painter.translate(side * .5, side * .5)
        if radius:
            painter.scale(actor.robot.scale(), actor.robot.scale())
        painter.translate(-point.x(), -point.y())
        actor.robot.paint(painter, None)
    return any(sample.pixelColor(x, y).alpha() >= 128 for x in range(side) for y in range(side))


class CompanionContact(QObject):
    def __init__(self, owner, state, menu):
        super().__init__(owner)
        self.owner, self.state = owner, state
        self.window = owner.window
        self.canvas = owner.workspace.primary_pane().canvas_view
        self.host = self.canvas.parentWidget()
        self.choices = TalkChoices(*state.load_companion_conversation())
        self.menu = menu
        self.menu.aboutToShow.connect(self._menu)
        self.speech = CompanionSpeech(self)
        self.speech.unavailable.connect(self._tell)
        self.talk = self.chat = None
        self._pressed = self._spoken = None
        self._holding = self._just_closed = False
        self._skip = False
        # With a small image the robot can stand on the free part of the scroll area.
        self.canvas.installEventFilter(self)
        self.host.installEventFilter(self)
        owner.perch.installEventFilter(self)

    @Slot(str)
    def _tell(self, text):
        self.window.update_status_bar(text)

    def _menu(self):
        self.menu.clear()
        settings = self.menu.addAction(self.tr("Настройки Скрепа…"), self.owner.show_settings)
        settings.setObjectName("companionSettings")
        self.menu.addSeparator()
        reason = "" if getattr(self.window, "ui_manager", None) is not None else self.tr("Диктовка недоступна.")
        fill_talk_menu(self.menu, replace(self.choices, voice_refusal=reason), self.choose)

    def choose(self, choices):
        self.choices = choices
        self.state.save_companion_conversation(choices.input, choices.speak, choices.memories)
        self.owner.refresh_settings()
        if not choices.speak:
            self.speech.stop()
            self._spoken = None
        self._update()

    def cancel(self, *, forget=False):
        self._pressed = None
        self._holding = False
        self.menu.close()
        if forget:
            self._spoken = None
        if self.talk is not None:
            if forget:
                self.talk.forget()
            else:
                self.talk.close()
        self.speech.stop()

    def _watch(self, actor):
        if not self._holding:
            self._holding = True
            self.owner.pause_for_person()
            actor.look_at(lambda: actor.mapToScene(actor.viewport().mapFromGlobal(QCursor.pos())),
                          identity="person")

    def hold(self):
        """Stop the flight before the person needs to aim at the silhouette."""
        actor = self.owner.actor
        if actor is None or not actor.isVisible():
            if self.talk and self.talk.is_open():
                self.talk.close()
            return False
        talking = self.talk is not None and self.talk.is_open()
        figure = figure_rect(actor)
        if talking:
            self._place(figure)
        near = (QApplication.mouseButtons() == Qt.MouseButton.NoButton
                and (self.owner.perch.underMouse() or self.host.underMouse())
                and figure.adjusted(-16, -16, 16, 16).contains(actor.parentWidget().mapFromGlobal(QCursor.pos())))
        if talking or self._pressed or self.menu.isVisible() or near:
            self._watch(actor)
            return True
        if self._holding:
            self._holding = False
            actor.clear_look()
        return False

    def eventFilter(self, watched, event):
        kind = event.type()
        actor = self.owner.actor
        if actor is None:
            return False
        radius = 2 if watched is self.owner.perch else (3 if actor.robot.scale() <= .13 else 0)
        if kind == QEvent.Type.Wheel and watched is not self.owner.perch:
            self.owner.manual_input()
            return False
        if kind == QEvent.Type.MouseMove and not self._pressed and not event.buttons():
            point = actor.parentWidget().mapFromGlobal(event.globalPosition().toPoint())
            if watched is self.owner.perch:
                hit = self._hits(watched, actor, event.globalPosition().toPoint(), radius)
                watched.setCursor(Qt.CursorShape.PointingHandCursor if hit else Qt.CursorShape.ArrowCursor)
            if figure_rect(actor).adjusted(-16, -16, 16, 16).contains(point):
                self._watch(actor)
            return False
        if kind == QEvent.Type.ContextMenu:
            return self.menu.isVisible() or (event.reason() == event.Reason.Mouse
                                             and self._hits(watched, actor, event.globalPos(), radius))
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            button, point = event.button(), event.globalPosition().toPoint()
            if (button not in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton)
                    or event.buttons() != button or not self._hits(watched, actor, point, radius)):
                if watched is not self.owner.perch:
                    self.owner.manual_input()
                return False
            self._pressed = button, point
            self._skip = self._just_closed or kind == QEvent.Type.MouseButtonDblClick
            self._watch(actor)
            return True
        if self._pressed and kind == QEvent.Type.MouseMove:
            if (event.globalPosition().toPoint() - self._pressed[1]).manhattanLength() > QApplication.startDragDistance():
                self._skip = True
            return True
        if self._pressed and kind == QEvent.Type.MouseButtonRelease and event.button() == self._pressed[0]:
            button, point = self._pressed
            self._pressed = None
            if self._skip or (event.globalPosition().toPoint() - point).manhattanLength() > QApplication.startDragDistance():
                return True
            if button == Qt.MouseButton.RightButton:
                self.menu.popup(point)
            else:
                self._open(actor)
            return True
        if kind in (QEvent.Type.Hide, QEvent.Type.UngrabMouse):
            self._pressed = None
        return False

    def _hits(self, watched, actor, point, radius):
        perch = self.owner.perch
        return (watched is perch and perch.sign_at(perch.mapFromGlobal(point))
                or touches_robot(actor, point, radius=radius))

    def _place(self, figure):
        host = self.host
        figure = figure.translated(host.mapFrom(self.owner.actor.parentWidget(), figure.topLeft()) - figure.topLeft())
        obstacles = (self.window.canvas_map_layer.minimap, getattr(self.window, "_navigator_overlay", None),
                     self.owner.monitor)
        avoid = tuple(QRect(host.mapFromGlobal(w.mapToGlobal(w.rect().topLeft())), w.size())
                      for w in obstacles if w is not None and w.isVisible())
        self.talk.place(figure, avoid)

    def _open(self, actor):
        if self.talk is None:
            self.chat = self.window.agent_places.companion_conversation()
            self.chat.changed.connect(self._update)
            self.chat.answered.connect(self._answered)
            self.chat.notice.connect(self._tell)
            recorder = getattr(self.window, "ui_manager", None)
            self._voice = recorder.voice_annotation_handler if recorder is not None else None
            self.talk = CompanionTalk(self.host, self, recorder=recorder)
            self.talk.submitted.connect(self._send)
            self.talk.dialogue_requested.connect(self._show)
            self.talk.stop_requested.connect(self.chat.stop)
            self.talk.connection_requested.connect(self._connect_agent)
            self.talk.closed.connect(self._closed)
            canvas = self.window.canvas_controller
            for signal in (canvas.selection_subject_changed, canvas.selection_set_changed,
                           canvas.elements_changed_signal, canvas.features_changed_signal, canvas.project_data_loaded):
                signal.connect(self._selection_changed)
            if self._voice is not None:
                # The same microphone can also serve a message in another window.
                self._voice.editor_activity_changed.connect(self._recording)
                self.talk.dictation.recording_changed.connect(self.owner.listening)
        self.chat.open(self.owner.agent.key)
        self._place(figure_rect(actor))
        self.talk.set_selection(self._selected_names())
        self.talk.open(self.chat.draft_key, self._facts(), voice=self.choices.input == "voice")
        self.owner.agent.look_again()
        self._read_reply()

    def _selected_names(self):
        canvas = self.window.canvas_controller
        return tuple(str(item.name or subject.id) for subject in set_to_extend(canvas)
                     if (item := object_item(canvas, subject.kind.value, subject.id)) is not None)

    @Slot()
    def _selection_changed(self):
        if self.talk.is_open():
            self.talk.set_selection(self._selected_names())

    def _facts(self):
        chat = self.chat
        answer = chat.last_answer if self.choices.memories else None
        state = self.tr("ждёт вашего ответа") if answer and chat.asks_last else chat.state
        return TalkFacts(chat.name, state, answer.text if answer else "", answer.at if answer else "", chat.note,
                         chat.refusal, bool(chat.question), chat.waits, chat.can_stop, chat.nobody)

    @Slot()
    def _update(self):
        if self.talk and self.talk.is_open():
            self.talk.update(self._facts())
            self._read_reply()

    @Slot(bool)
    def _recording(self, recording):
        if recording:
            self.speech.stop()

    def _read_reply(self):
        reply = self.chat.last_answer
        if self.choices.memories:
            self.chat.answer_seen()
        if self.chat.refusal or not reply:
            self.speech.stop()
        elif self.choices.speak and self._spoken != (self.chat.draft_key, reply.identity):
            self._spoken = self.chat.draft_key, reply.identity
            if self._voice is None or self._voice.current_request is None:
                self.speech.say(reply.text)

    @Slot(str)
    def _send(self, text):
        ok, reason = self.chat.send(text)
        if not ok:
            self.talk.sent(False, reason)

    @Slot(str, str, bool, str)
    def _answered(self, key, text, ok, reason):
        if self.talk.is_open() and self.chat.draft_key == key:
            self.owner.acknowledge(ok)
        if ok:
            self.talk.forget_sent(key, text)
        else:
            self.talk.refuse_sent(key, reason)
        self._tell(reason)  # the bubble may be closed or show another agent

    @Slot()
    def _show(self):
        ok, reason = self.chat.show()
        if ok:
            self.talk.close()
        else:
            self._tell(reason)

    @Slot()
    def _connect_agent(self):
        self.talk.close()
        self.chat.connect_agent()

    @Slot()
    def _closed(self):
        self.speech.stop()
        self.owner.listening(False)
        self.chat.close()
        # The bubble's application filter sees a click on the robot before the Canvas does.
        self._just_closed = True
        QTimer.singleShot(0, self, self._allow_click)

    def _allow_click(self):
        self._just_closed = False
