"""Places of the project inside a chat: small live Canvases under the messages."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from PySide6.QtCore import QObject, QSize, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid

from screen_selector.selector.integrations.context_feedback.objects import canvas_places
from screen_selector.selector.ui.canvas.embedded.canvases import embedded_canvases
from screen_selector.selector.ui.canvas.embedded.place import CanvasPlace
from screen_selector.selector.ui.canvas.embedded.widget import EmbeddedCanvas, size_for
from ui_common.agent_chat.rendering import TranscriptMessage
from ui_common.agent_chat.transcript_view import ChatTranscriptView
from ui_common.application_surfaces import live_window
from ui_common.context_picker.contracts import TargetRef
from ui_common.context_picker.objects import object_target

from .changed_objects import CHANGED

MOST_FRAMES = 50  # which one message leafs through

Objects = Callable[[str], Iterable[Mapping[str, Any]]]
Offered = Mapping[str, tuple[Any, CanvasPlace]]


def _selectors() -> list:
    """Those which have their Canvas already: the chat may come to the window first."""
    from .screph_dialogues import agents_places

    return [window for kind, window in agents_places() if kind == "selector" and live_window(window) is not None
            and getattr(window, "canvas_controller", None) is not None]


class ChatCanvases(QObject):
    """Of one transcript. The dialogue asks for the places of its messages and stays the owner of its text."""

    def __init__(self, transcript: ChatTranscriptView) -> None:
        super().__init__(transcript)
        self._transcript = transcript
        self._known: dict[tuple, tuple] = {}  # an answer keeps its room when its object is deleted later
        self._missed: set[tuple] = set()
        self._windows: dict[str, Any] = {}    # the Selector of a message
        self._seen: list = []
        self._asked: tuple[list[TranscriptMessage], Objects, Offered] | None = None
        self._again = QTimer(self, singleShot=True, interval=0, timeout=self._resolve_again)
        transcript.places.set_owner(self)

    # -- for the dialogue

    def with_places(self, messages: Sequence[TranscriptMessage], objects: Objects,
                    offered: Offered) -> list[TranscriptMessage]:
        """``objects``: those of a message by its id, as they lie in its ``metadata``.

        ``offered``: what the person has to decide about, see ``DecisionPanel.offered``.
        """
        self._asked = (list(messages), objects, offered)
        windows = _selectors()
        for window in windows:
            self._watch(window)
        kept = {message.id for message in messages}
        self._windows = {key: window for key, window in self._windows.items() if key in kept}
        self._find(messages, objects, windows)
        self._windows.update({key: window for key, (window, _place) in offered.items() if key in kept})
        return [replace(message, place=(offered[message.id][1],) if message.id in offered
                        else self._known.get(_key(message)) or None) for message in messages]

    def _find(self, messages: Sequence[TranscriptMessage], objects: Objects, windows: list) -> None:
        """What was not found is looked for again with another project or timeline."""
        for window in windows:
            project = window.canvas_controller.data_manager.current_project_id
            asked = [message for message in messages if message.objects and not self._known.get(_key(message))
                     and (_key(message), project) not in self._missed]
            if not project or not asked:
                continue
            targets = [[target for target in part if target.project_id == project]
                       for message in asked for part in _targets(message, objects)]
            found = iter(canvas_places(window, targets))
            for message, changed, named in zip(asked, found, found):
                if places := _together(changed, named):
                    self._known[_key(message)] = places[:MOST_FRAMES]
                    self._windows[message.id] = window
                else:
                    self._missed.add((_key(message), project))

    def _watch(self, window) -> None:
        if any(seen is window for seen in self._seen):
            return
        self._seen = [seen for seen in self._seen if isValid(seen)] + [window]
        canvases = embedded_canvases(window)
        canvases.document_replaced.connect(self._replaced)
        canvases.timeline_changed.connect(self._again.start)
        canvases.closing.connect(self._replaced)

    def _replaced(self) -> None:
        self._known.clear()
        self._windows.clear()
        if self._asked is not None:
            self._asked = (*self._asked[:2], {})
        self._transcript.places.close_all()
        self._resolve_again()  # at once: no view may be asked for with an object of the former project

    def _resolve_again(self) -> None:
        self._missed.clear()
        if self._asked is not None:
            self._transcript.set_messages(self.with_places(*self._asked))

    # -- for the transcript

    def size(self, place, width: int) -> QSize:
        return size_for(width, EmbeddedCanvas.strip_thickness(self._transcript))

    def open(self, message_id: str, place, parent: QWidget, state, picture: QPixmap | None) -> EmbeddedCanvas:
        return EmbeddedCanvas(self._windows[message_id], place, parent, state=state, picture=picture)


def _key(message: TranscriptMessage) -> tuple:
    return message.id, message.objects


def _together(changed: Sequence[CanvasPlace], named: Sequence[CanvasPlace]) -> tuple[CanvasPlace, ...]:
    """A frame shows what the message has changed there; without changes, what the message names."""
    known = {place.key for place in changed}
    return (*changed, *(place for place in named if place.key not in known))


def _targets(message: TranscriptMessage, objects: Objects) -> tuple[list[TargetRef], list[TargetRef]]:
    """What the message has changed and what else it names."""
    items = {str(item["number"]): item for item in objects(message.id)}
    changed, named = [], []
    for _label, name in message.objects:
        kind, _, what = name.partition(":")
        try:
            if kind == "address":
                named.append(object_target(what))
            elif kind == "object" and (item := items.get(what)):
                (changed if what == CHANGED else named).extend(
                    TargetRef.from_dict(row["target"]) for row in item.get("members") or (item,) if "target" in row)
        except (KeyError, ValueError):  # an agent has made up the address
            continue
    return list(dict.fromkeys(changed)), list(dict.fromkeys(named))


__all__ = ["ChatCanvases", "Offered"]
