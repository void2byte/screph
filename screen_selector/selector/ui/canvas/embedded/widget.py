"""The small Canvas itself: a picture of the project with live frames, a few icons and nothing else."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QBoxLayout, QLabel, QScrollArea, QStyle, QToolTip, QWidget

from screen_selector.selector.domain.selection_subject import SelectionSubject, SelectionSubjectKind
from screen_selector.selector.ui.canvas.cursor_hints import read_cursor_hints_enabled
from screen_selector.selector.ui.canvas.interaction.quick_commands import (
    TOOLS, command_title, quick_command, tool_chosen)
from screen_selector.selector.ui.canvas.interaction.quick_tools import can_switch_tool
from screen_selector.selector.ui.canvas.widgets.canvas import CanvasWidgetView
from ui_common.agent_chat.controls import ChatIconButton

from .canvases import embedded_canvases
from .host import EmbeddedCanvasHost
from .place import CanvasPlace, look_at
from .proposal import install_proposal, show_proposal

SHOW_ALL = "show_all"
STRIP_COMMANDS = ("universal", "create", "create_feature_region", "navigate", "fit", SHOW_ALL, "undo")
WIDEST_PICTURE = 560
NARROWEST_WITH_SIDE = 420  # of the whole widget; a narrower one keeps its width for the picture
SHAPE = .6
APPEAR_MS = 180
_GAP = 4


def strip_at_side(width: int) -> bool:
    return width >= NARROWEST_WITH_SIDE


def size_for(width: int, strip: int) -> QSize:
    """The room of the whole widget in a column of this width, before anything is loaded.

    ``strip`` is the thickness of the row of icons.
    """
    if strip_at_side(width):
        picture = min(WIDEST_PICTURE, width - strip - _GAP)
        return QSize(picture + strip + _GAP, max(round(picture * SHAPE), len(STRIP_COMMANDS) * strip))
    return QSize(width, round(width * SHAPE) + strip + _GAP)


@dataclass(frozen=True)
class ViewState:
    """What returns with a view which has left the screen."""

    page: int = 0
    mode: str = "universal"
    camera: tuple[float, int, int] | None = None  # None while the view looks where its place asks
    selection: tuple = ()
    all_shown: bool = False
    made: frozenset[tuple[str, str]] = frozenset()  # by the person in this view


class _Area(QScrollArea):
    resized = Signal()  # the viewport has its size, also at the first show, where children follow their parent

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.resized.emit()


class _Cover(QWidget):
    """The last picture of the place over the live view; it fades away when the view is ready."""

    def __init__(self, parent: QWidget, picture: QPixmap | None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._picture, self._left = picture, 1.
        self._fade: QVariantAnimation | None = None
        self.problem = ""

    def say(self, text: str) -> None:
        self.problem = text
        self.update()

    def leave(self) -> None:
        if self._fade is not None:
            return
        duration = APPEAR_MS if self.isVisible() and self.style().styleHint(
            QStyle.StyleHint.SH_Widget_Animation_Duration, None, self) > 0 else 0
        if not duration:
            self.hide()
            self.deleteLater()
            return
        self._fade = QVariantAnimation(self, startValue=1., endValue=0., duration=duration)
        self._fade.valueChanged.connect(self._step)
        self._fade.finished.connect(self.hide)
        self._fade.finished.connect(self.deleteLater)
        self._fade.start()

    def _step(self, left: float) -> None:
        self._left = left
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setOpacity(self._left)
        if self._picture is not None and not self._picture.isNull():
            painter.drawPixmap(self.rect(), self._picture)
        else:
            painter.fillRect(self.rect(), self.palette().color(QPalette.ColorRole.AlternateBase))
        if self.problem:
            painter.setPen(self.palette().color(QPalette.ColorRole.Text))
            painter.drawText(self.rect().adjusted(12, 12, -12, -12),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.problem)
        painter.end()


class EmbeddedCanvas(QWidget):
    """Shows one frame at a time. The place it looks at and its tool are its own, the objects are the project's.

    Of the frame it shows what its place names; a switch shows everything else there.
    """

    looked_at = Signal()  # the picture is drawn for the first time

    def __init__(self, window, places: Sequence[CanvasPlace], parent: QWidget | None = None, *,
                 state: ViewState | None = None, picture: QPixmap | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("embeddedCanvas")
        self._owner = embedded_canvases(window)
        self._places, self._page = tuple(places), min((state or ViewState()).page, len(places) - 1)
        self._state = state
        self._moved = state is not None and state.camera is not None  # the person works here: the view stays
        self._own_camera = self._moved  # after their pan or zoom a new size keeps it too
        self._all = state is not None and state.all_shown
        self._whole = self._all  # they have asked for the whole picture
        self._made = state.made if state is not None else frozenset()
        self._known: frozenset[tuple[str, str]] = frozenset()  # what the project had at the last change
        self._bound = None
        self.view = CanvasWidgetView()
        self.view.set_cursor_hints_enabled(read_cursor_hints_enabled(window.settings_manager))
        self.view.set_selection_style(window.canvas_view.selection_style())
        self.view.setAccessibleName(self.tr("Кадр проекта"))
        self.area = _Area(self)
        self.area.setWidget(self.view)
        self.area.setWidgetResizable(False)
        self.area.setFrameShape(QScrollArea.Shape.NoFrame)
        self.view.pasteboard.bind()
        for policy in (self.area.setHorizontalScrollBarPolicy, self.area.setVerticalScrollBarPolicy):
            policy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)  # dragging moves the picture; the room is for it
        self.host = EmbeddedCanvasHost(window, self.view, self.area, tools=self._owner.tools, report=self._say)
        self.canvas = self._owner.attach(self)
        for signal in (self.canvas.elements_changed_signal, self.canvas.features_changed_signal,
                       self.canvas.element_controller.element_created, self.canvas.feature_controller.feature_created):
            signal.connect(self._changed_here)
        self.view.pan_delta_signal.connect(self._pan)
        self.view.interaction_started.connect(self._touched)
        install_proposal(self.view)
        self.strip, self.buttons = self._make_strip()
        self._layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(_GAP)
        self._layout.addWidget(self.area, 1)
        self._layout.addWidget(self.strip)
        for watched in (self.view, self.area, self.area.viewport()):
            watched.installEventFilter(self)  # after the pasteboard, so before it
        self.area.resized.connect(lambda: self._aim(resized=True))
        self._cover = _Cover(self, picture)
        self._owner.frames.changed.connect(self._frame_changed)
        self._owner.document_replaced.connect(self._replaced)
        window.project_undo_service.state_changed.connect(self.sync_strip)
        self.canvas.mode_changed.connect(self.sync_strip)
        self.canvas.set_mode((state or ViewState()).mode)
        self._load()

    # -- the icons

    def _make_strip(self) -> tuple[QWidget, dict[str, ChatIconButton]]:
        strip = QWidget(self)
        strip.setObjectName("embeddedCanvasStrip")
        row = QBoxLayout(QBoxLayout.Direction.TopToBottom, strip)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        buttons = {}
        for name in STRIP_COMMANDS:
            button = buttons[name] = ChatIconButton("eye" if name == SHOW_ALL else TOOLS.get(name, name), strip)
            button.setObjectName("embeddedCanvas_" + name)
            if name == SHOW_ALL:
                button.set_label(self.tr("Показать все элементы кадра"))
                button.setCheckable(True)
                button.setChecked(self._all)
                button.toggled.connect(self._show_all)
            else:
                button.set_label(command_title(name))
                button.setCheckable(name in TOOLS)
                button.clicked.connect(lambda _checked=False, name=name: self._run(name))
            row.addWidget(button)
        self.page_label = QLabel(strip)
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        for name, glyph, step in (("previous", "previous", -1), ("next", "next", 1)):
            button = buttons[name] = ChatIconButton(glyph, strip)
            button.setObjectName("embeddedCanvas_" + name)
            button.clicked.connect(lambda _checked=False, step=step: self.turn(step))
        buttons["previous"].set_label(self.tr("Предыдущий кадр"))
        buttons["next"].set_label(self.tr("Следующий кадр"))
        row.addStretch(1)
        for widget in (buttons["previous"], self.page_label, buttons["next"]):
            row.addWidget(widget)
            widget.setVisible(len(self._places) > 1)
        return strip, buttons

    def _run(self, name: str) -> None:
        if name == "fit":
            self._moved = self._whole = True
            self._own_camera = False
        command = quick_command(self.canvas, name)
        if command is not None and command.enabled:
            command.run()
        self.sync_strip()

    def _show_all(self, shown: bool) -> None:
        """All objects of the frame, and the whole frame, unless the person has moved the picture themselves."""
        self._all = self._whole = shown
        self._limit()
        self.canvas.update_view()
        moved, self._moved = self._moved, self._own_camera
        self._aim()
        self._moved = moved

    def _limit(self) -> None:
        self.canvas.show_only(None if self._all else self._made.union(self.place.objects))

    def _objects_of_project(self) -> frozenset[tuple[str, str]]:
        return frozenset((*(("element", key) for key in self.canvas.elements_cache),
                          *(("feature", key) for key in self.canvas.features_cache)))

    def _changed_here(self, *_args) -> None:
        """What the person makes in this view stays in sight."""
        present = self._objects_of_project()
        if made := present - self._known:
            self._known, self._made = present, self._made | made
            self._limit()

    def sync_strip(self, *_args) -> None:
        history = self.host.project_undo_service
        for name, button in self.buttons.items():
            if name in TOOLS:
                button.setChecked(tool_chosen(self.canvas, name))
        self.buttons["undo"].setEnabled(bool(history.can_undo))
        title = command_title("undo")
        self.buttons["undo"].setToolTip(f"{title}: {history.undo_text}" if history.undo_text else title)
        if len(self._places) > 1:
            self.page_label.setText(f"{self._page + 1}/{len(self._places)}")
            self.buttons["previous"].setEnabled(self._page > 0)
            self.buttons["next"].setEnabled(self._page < len(self._places) - 1)

    @staticmethod
    def strip_thickness(widget: QWidget) -> int:
        """Of the icons which a view inside ``widget`` would have."""
        side = max(widget.fontMetrics().height(),
                   widget.style().pixelMetric(QStyle.PixelMetric.PM_SmallIconSize))
        return side + 14

    # -- the frame

    @property
    def place(self) -> CanvasPlace:
        return self._places[self._page]

    def update_place(self, places: Sequence[CanvasPlace]) -> None:
        """The message has changed; an unchanged frame stays under the hands of the person."""
        places = tuple(places)
        if places == self._places:
            return
        shown = self.place.key
        same = next((number for number, place in enumerate(places) if place.key == shown), None)
        self._places = places
        for name in ("previous", "next"):
            self.buttons[name].setVisible(len(places) > 1)
        self.page_label.setVisible(len(places) > 1)
        self._page = same if same is not None else 0
        if same is None:
            self._look_anew()
        self._load()

    def _look_anew(self) -> None:
        self._bound = self._state = None
        self._moved = self._own_camera = False
        self._whole = self._all

    def turn(self, step: int) -> None:
        page = min(max(self._page + step, 0), len(self._places) - 1)
        if page != self._page:
            self._page = page
            self._look_anew()
            self._load()

    def rebind(self) -> None:
        """The timeline has changed: the same picture may have another number on it."""
        if self._bound is None:
            self._load()
        elif can_switch_tool(self.canvas, report=False):
            source = self._owner.frames.source(self.place.frame, self.place.digest)
            if source is not None and source.context != self.canvas.image_source.context:
                self.canvas.set_image_source(source)

    def _load(self) -> None:
        place, frames = self.place, self._owner.frames
        self.sync_strip()
        self._limit()
        if self._bound != place.key:
            source = frames.source(place.frame, place.digest)
            if source is None:
                self._say_problem(frames.problem(place.key if place.frame else ""))
                return
            self._bound = place.key
            self._known = self._objects_of_project()
            self.canvas.set_image_source(source)
            named = [SelectionSubject(SelectionSubjectKind(kind), identity) for kind, identity in place.objects]
            # Several chosen objects would all move with the one which the person drags.
            self._select(self._state.selection if self._state is not None else named if len(named) == 1 else ())
        show_proposal(self.view, place.before, place.after)
        self.canvas.update_view()
        self._say_problem("")
        self._aim()
        QTimer.singleShot(0, self, self._uncover)

    def _replaced(self) -> None:
        self._bound = self._state = None
        self._made = frozenset()
        self._load()

    def _select(self, subjects) -> None:
        kinds = {"element": self.canvas.elements_cache, "feature": self.canvas.features_cache}
        known = [subject for subject in subjects if subject.id in kinds.get(subject.kind.value, {})]
        self.canvas.set_selection_subject(known[0] if known else SelectionSubject.none())
        if len(known) > 1:
            self.canvas.set_selection_set(subjects=known, anchor=known[0], reason="embedded_canvas_returned")

    def _frame_changed(self, address: str) -> None:
        if address == self.place.key and self._bound != address:
            self._load()

    def _say_problem(self, text: str) -> None:
        if self._cover is None and text:
            self._cover = _Cover(self, None)
            self._cover.setGeometry(self.rect())
            self._cover.show()
        if self._cover is not None:
            self._cover.say(text)

    def _uncover(self) -> None:
        cover, self._cover = self._cover, None
        if cover is not None:
            cover.leave()
            self.looked_at.emit()

    def _pan(self, delta) -> None:
        self._own_camera = True
        self.host.view_transform.pan_by(delta)

    def _aim(self, *, resized: bool = False) -> None:
        """Look at the place; after the person has moved the picture, only as they left it."""
        if self._bound is None or not self.isVisible():
            return
        if self._moved and (self._own_camera or not resized):
            if self._state is not None and self._state.camera is not None:
                scale, left, top = self._state.camera
                self._state = None
                self.view.set_scale_factor(scale)
                self.area.horizontalScrollBar().setValue(left)
                self.area.verticalScrollBar().setValue(top)
            return
        source = self.canvas.image_source
        viewport = self.area.viewport()
        box = None if self._whole else look_at(
            self.canvas, self.place, source.width, source.height,
            max(1, viewport.width()) / max(1, viewport.height()))
        zoom = self.host.view_transform.zoom_manager
        if box is None:
            zoom.fit_to_viewport(self.view, self.area)
        else:
            zoom.fit_bounds_to_viewport(self.view, self.area, box, padding_px=0)

    def document_changed(self) -> None:
        self._known = self._objects_of_project()
        if self._bound is not None:
            self.canvas.update_view()

    # -- leaving the screen

    def picture(self) -> QPixmap | None:
        return self.grab() if self.ready else None

    def state(self) -> ViewState:
        camera = (self.view.scale_factor, self.area.horizontalScrollBar().value(),
                  self.area.verticalScrollBar().value()) if self._moved else None
        return ViewState(self._page, self.canvas.mode.name.lower(), camera, self._chosen(), self._all, self._made)

    def _chosen(self) -> tuple[SelectionSubject, ...]:
        selected = dict.fromkeys((self.canvas.selection_subject, *self.canvas.selection_set))
        return tuple(subject for subject in selected if subject.id)

    @property
    def ready(self) -> bool:
        return self._bound is not None and self._cover is None

    @property
    def in_use(self) -> bool:
        """The person works here: a gesture, an unfinished outline, the keyboard or an open menu."""
        return (self.view.hasFocus() or not can_switch_tool(self.canvas, report=False)
                or bool(getattr(self.view, "_active_context_menus", ())))

    def close_view(self) -> None:
        self._owner.detach(self)
        self._owner.frames.changed.disconnect(self._frame_changed)
        self._owner.document_replaced.disconnect(self._replaced)
        self.canvas.dispose()
        self.hide()
        self.deleteLater()

    # -- Qt

    def _touched(self) -> None:
        self._moved = True
        self._state = None
        self._owner.before_edit()

    def _say(self, message: str) -> None:
        """Refusals and hints of the Canvas are said where the person looks."""
        if message and self.isVisible():
            QToolTip.showText(self.area.mapToGlobal(QPoint(8, 8)), message, self.area)

    def eventFilter(self, _watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel:
            if not self.view.hasFocus():
                event.ignore()  # the chat scrolls; a click here gives the wheel to the picture
                return True
            self._moved = self._own_camera = True
        return False

    def wheelEvent(self, event) -> None:
        event.ignore()

    def keyPressEvent(self, event) -> None:
        """What this Canvas has left ends here: the window would give the key to the main one."""
        event.accept()
        if event.modifiers() != Qt.KeyboardModifier.NoModifier:
            return
        if event.key() == Qt.Key.Key_Delete:
            self._owner.before_edit()
            if (chosen := self._chosen()) and not self.canvas.delete_subjects(chosen):
                self._say(self.tr("Удалить нельзя: объект заблокирован."))
        elif event.key() == Qt.Key.Key_Escape:
            self.view.clearFocus()  # the wheel scrolls the chat again

    def mousePressEvent(self, event) -> None:
        event.accept()  # a gesture which the Canvas leaves does not select the text of the chat

    mouseMoveEvent = mouseReleaseEvent = mouseDoubleClickEvent = contextMenuEvent = mousePressEvent

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        side = strip_at_side(self.width()) and self.height() >= len(STRIP_COMMANDS) * self.buttons["fit"].sizeHint(
            ).height()
        across = QBoxLayout.Direction.LeftToRight if side else QBoxLayout.Direction.TopToBottom
        if self._layout.direction() != across:
            self._layout.setDirection(across)
        self.strip.layout().setDirection(
            QBoxLayout.Direction.TopToBottom if side else QBoxLayout.Direction.LeftToRight)
        self._layout.activate()
        if self._cover is not None:
            self._cover.setGeometry(self.rect())
            self._cover.raise_()


__all__ = ["EmbeddedCanvas", "STRIP_COMMANDS", "ViewState", "size_for", "strip_at_side"]
