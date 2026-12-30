"""An addressed message about pixels. The picture never leaves the frame viewer."""

from __future__ import annotations

from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QListWidget, QPlainTextEdit, QPushButton, QVBoxLayout

from ai_agent.chat.frame_read import AgentSpot
from screen_selector.selector.integrations.context_feedback.objects import frame_spot
from ui_common.context_picker.objects import message_object
from ui_common.voice_input import MessageDictation

from .agent_messages import agent_messages


def _step(place):
    return place.agent_key, place.session_id, place.operation_id, place.target


def _box(spot, bounds):
    if (spot.kind not in ("point", "rect") or len(spot.points) != (1 if spot.kind == "point" else 2)
            or any(len(p) != 2 or any(type(v) is not int for v in p) for p in spot.points)):
        return None
    x, y = spot.points[0]
    right, bottom = (x + 1, y + 1) if spot.kind == "point" else spot.points[1]
    left, top, end_x, end_y = bounds
    if left <= x < right <= end_x and top <= y < bottom <= end_y:
        return x, y, right - x, bottom - y
    return None


class FrameRemarks(QObject):
    """The last decoded size and one independent draft, both local to this Selector."""

    def __init__(self, places, window, pixels):
        super().__init__(places)
        self.places, self.window, self.pixels = places, window, pixels
        self._sizes = {}
        self.dialog = None
        self._messages = self._pending = None

    def preview(self, steps, size):
        self._sizes = {_step(place): size for place in steps}

    def clear(self):
        self._sizes.clear()
        self._pending = None
        if self.dialog is not None:
            self.dialog.reject()

    def _index(self, place):
        if not place.session_id or not self.places.present(place.agent_key):
            return None, self.tr("Диалог агента больше недоступен.")
        if place.target is None:
            return None, self.tr("Для этого шага нет исходного кадра на таймлайне.")
        return self.places.locate(place.target)

    def available(self, place):
        index, reason = self._index(place)
        return index is not None, reason

    def objects(self, place, spots, size):
        index, reason = self._index(place)
        if index is None:
            return (), reason
        if not size or (place.source_size and place.source_size != size):
            return (), self.tr("Размер исходного кадра не подтверждён. Откройте кадр ещё раз.")
        if not 1 <= len(spots) <= 16:
            return (), self.tr("Укажите от 1 до 16 мест.")
        manager = self.window.screen_capture_widget.controller.model.frame_manager
        placement = manager.timeline_mapping_service().resolve_placement(index)
        objects = []
        for number, spot in enumerate(spots, 1):
            if (not isinstance(spot, AgentSpot) or spot.material not in ("frame", "mask", "draft")
                    or spot.intent not in ("", "keep", "exclude") or spot.intent and spot.material != "mask"):
                return (), self.tr("Проверьте вид отметки и её назначение.")
            bounds = (0, 0, *size)
            if spot.material != "frame":
                bounds = self.pixels.source_bounds(place) if spot.material == place.pixel_kind else None
                if bounds is None:
                    return (), self.tr("Снимок результата изменился. Укажите место заново.")
            box = _box(spot, bounds)
            if box is None:
                return (), self.tr("Место №{number} за пределами изображения.").format(number=number)
            try:
                target, facts = frame_spot(self.window.canvas_controller, placement, box)
            except ValueError:
                return (), self.tr("Не удалось определить проект кадра.")
            annotation = {"operation_id": place.operation_id, "run_id": place.run_id,
                          "placement": placement.to_dict(), "source_size": list(size),
                          "kind": spot.kind, "material": spot.material, "intent": spot.intent}
            objects.append({"number": number, **message_object(target, facts), "annotation": annotation})
        return tuple(objects), ""

    def compose(self, place, spots):
        if self._pending is not None:
            return False, self.tr("Предыдущее замечание ещё сохраняется.")
        if self.dialog is not None:
            self.dialog.raise_()
            self.dialog.activateWindow()
            return False, self.tr("Сначала завершите открытое сообщение. Его места не изменились.")
        size = self._sizes.get(_step(place))
        if not size and self.places.current(place.agent_key) == place:
            size = place.source_size
        objects, reason = self.objects(place, spots, size)
        if not objects:
            return False, reason
        if self._messages is None:
            self._messages = agent_messages()
            self._messages.done.connect(self._sent)
            self._messages.refused.connect(self._refused)
        recipient = self._messages.recipient(place.agent_key, place.session_id)
        if recipient is None:
            return False, self.tr("В этот диалог сейчас нельзя написать.")
        self.dialog = _Remark(self, recipient, place, spots, size, objects)
        self.dialog.finished.connect(self._closed)
        self.dialog.show()
        self.dialog.field.setFocus()
        return True, ""

    @Slot()
    def _closed(self):
        self.dialog = None

    def submit(self, dialog, text, objects):
        # A committed submission can outlive the editor. The owner still removes
        # precisely the submitted marks, without touching a later selection.
        ticket = self._messages.send(dialog.recipient, text, objects=objects, expected_session=dialog.place.session_id)
        self._pending = ticket, dialog.place, dialog.spots
        return ticket

    @Slot(int, object)
    def _sent(self, ticket, sent):
        if not self._pending or ticket != self._pending[0]:
            return
        _, place, spots = self._pending
        self._pending = None
        if self.dialog is not None:
            self.dialog.accept()
        self.places.remark_sent.emit(place, spots)
        self.window.update_status_bar(self.tr("Сообщение №{n} сохранено. {agent} {hint}.").format(
            n=sent.number, agent=sent.recipient.name, hint=sent.recipient.hint))

    @Slot(int, str)
    def _refused(self, ticket, reason):
        if not self._pending or ticket != self._pending[0]:
            return
        self._pending = None
        if self.dialog is not None:
            self.dialog.refused(reason)
        else:
            self.window.update_status_bar(reason)


class _Remark(QDialog):
    """Separate from the persistent support draft. No recipient picker or implicit attachment."""

    def __init__(self, remarks, recipient, place, spots, size, objects):
        super().__init__(remarks.window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(self.tr("Сообщить агенту"))
        self.remarks, self.recipient = remarks, recipient
        self.place, self.spots, self.size_px = place, spots, size
        self.ticket = None
        self._targets = [obj["address"] for obj in objects]
        root = QVBoxLayout(self)
        heading = QLabel(self)
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setText(self.tr("Кому • {name} · {title}").format(name=recipient.agent, title=recipient.title))
        heading.setWordWrap(True)
        root.addWidget(heading)
        self.listing = QListWidget(self)
        self.listing.setAccessibleName(self.tr("Места в исходных пикселях"))
        materials = {"frame": self.tr("кадр"), "mask": self.tr("маска"), "draft": self.tr("черновик")}
        intents = {"keep": self.tr("оставить"), "exclude": self.tr("исключить")}
        for obj, spot in zip(objects, spots):
            parts = [f"№{obj['number']}", obj["label"], materials[spot.material]]
            if spot.intent:
                parts.append(intents[spot.intent])
            self.listing.addItem(" · ".join(parts))
        root.addWidget(self.listing)
        self.field = QPlainTextEdit(self)
        # A mask-only request still has words in the transcript. Attached objects
        # are data for the model and cannot give it instructions by themselves.
        self._request = " ".join(
            self.tr("На маске {intent} место №{n}.").format(intent=intents[spot.intent], n=n)
            for n, spot in enumerate(spots, 1) if spot.intent)
        self.field.setPlaceholderText(self._request or self.tr("Что нужно проверить в этих местах?"))
        self.field.setAccessibleName(self.tr("Сообщение агенту"))
        root.addWidget(self.field)
        self.status = QLabel(self)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setText(self.tr("Агент получит координаты и ссылку на кадр. Снимок не прикреплён."))
        root.addWidget(self.status)
        buttons = QHBoxLayout()
        root.addLayout(buttons)
        self.dictation = None
        recorder = getattr(remarks.window, "ui_manager", None)
        if recorder is not None:
            self.dictation = MessageDictation(self.field, recorder, self)
            self.dictation.refused.connect(self.status.setText)
            self.dictation.recording_changed.connect(self._update)
            buttons.addWidget(self.dictation.button)
        buttons.addStretch()
        self.cancel = QPushButton(self.tr("Отмена"), self)
        self.cancel.clicked.connect(self.reject)
        self.submit = QPushButton(self.tr("Отправить"), self)
        self.submit.clicked.connect(self._send)
        for button in (self.cancel, self.submit):
            button.setAutoDefault(False)
            buttons.addWidget(button)
        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self.submit.click)
        self.field.textChanged.connect(self._update)
        self._update()
        self.resize(455, 315)

    def _update(self):
        ready = bool(self.field.toPlainText().strip() or self._request)
        self.submit.setEnabled(ready and not self.ticket and not (self.dictation and self.dictation.recording))

    @Slot()
    def _send(self):
        if not self.submit.isEnabled():
            return
        objects, reason = self.remarks.objects(self.place, self.spots, self.size_px)
        if not objects or self._targets != [obj["address"] for obj in objects]:
            self.status.setText(reason or self.tr("Проект изменился. Укажите места заново."))
            return
        self.ticket = self.remarks.submit(self, self.field.toPlainText().strip() or self._request, objects)
        self.cancel.setText(self.tr("Закрыть"))
        self.field.setReadOnly(True)
        self.status.setText(self.tr("Сохраняем сообщение в диалоге…"))
        self._update()

    def refused(self, reason):
        self.ticket = None
        self.cancel.setText(self.tr("Отмена"))
        self.status.setText(reason)
        self.field.setReadOnly(False)
        self._update()
