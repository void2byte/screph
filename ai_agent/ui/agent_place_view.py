"""Where the agents work with frames: marks on the timeline, a line above the Canvas and a look at the frame.

``AgentPlaces`` owns the facts. A mark click uses the timeline's regular activation path.
Only explicit inspection commands open the separate viewer. Publishing work never navigates.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import partial
from html import escape

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QActionGroup, QColor, QImage, QKeySequence, QPainterPath, QPen, QShortcut, QTransform
from PySide6.QtWidgets import (
    QGraphicsItem, QHBoxLayout, QLabel, QMenu, QSizePolicy, QStackedWidget, QStyle, QToolButton, QVBoxLayout, QWidget)
from shiboken6 import isValid

from ai_agent.adapters.canvas_geometry import OPERATIONS as EDITS
from ai_agent.chat.frame_read import AgentPlace, AgentRegion, AgentSpot
from ai_agent.ui.agent_edit_details import AgentEditDetails, region_shifts
from ai_agent.ui.agent_pixel_view import AgentPixelView
from ai_agent.ui.agent_run_details import AgentRunDetails
from ai_agent.ui.agent_spots import AgentSpotBar, SpotImageView
from screen_selector.cv.timeline.agent_marks import (
    COMPUTED, FACTS, FAILED, MARKED, MOVED, OUTDATED, PROPOSED, READ, RUNNING, TimelineAgentMark)

from .agent_places import AgentPlaces
from .agent_roster import AgentRoster, agent_roster
from .message_captions import clock

translate = QCoreApplication.translate
_NAME_CHARS = 24
_REFRESH_MS = 50  # recording and scrolling change the timeline many times a second
_WINDOW_SIZE = QSize(560, 400)
_GAP = 4
_STEP_MS = 1200  # a followed step stays at least so long; of a quick series the last one is shown
SEEK, REGIONS, RUN = "capture.seek_frame", "canvas.create_regions", "cv.run_current"
DRAFT = "image_edit.apply_operation"
_REGION_COLORS = ("#ffbf69", "#00b6a0", "#5cabff", "#ee85b5", "#b9db6b")  # as in the review of regions


@dataclass(frozen=True)
class PlaceLine:
    """One agent and its last work with a frame in words, for every surface of this view."""

    place: AgentPlace
    initials: str
    name: str
    frame: int | None  # zero-based, None when the timeline has no such frame
    hidden: bool       # by the filter of the timeline
    text: str
    missing: str       # why the frame cannot be shown
    back: str = ""     # the button that returns the frame of the person, empty without a way back
    back_refusal: str = ""

    @property
    def opens(self) -> bool:
        """The settings of a CV run and compared pixels can be read without a frame."""
        return (self.frame is not None or self.place.kind == RUN and bool(self.place.run_id)
                or bool(self.place.pixel_kind))

    @property
    def hint(self) -> str:
        return "\n".join(dict.fromkeys(filter(None, (
            f"{self.initials} · {self.name}", self.text, self.place.reason, self.missing))))


@dataclass(frozen=True)
class AgentAnchor:
    """Something of an agent on the screen at this moment, for a companion that looks or points at it.

    Both the target and what must stay uncovered are in the coordinates of ``widget``.
    """

    kind: str  # caption, mark or region
    agent_key: str
    operation_id: str
    widget: QWidget = field(compare=False, repr=False)
    rect: QRect
    avoid: tuple[QRect, ...] = ()
    region_id: str = ""


def agent_initials(names: Sequence[tuple[str, str]]) -> dict[str, str]:
    """``(key, name)`` to one or two letters; agents of one name get a number in the order of the list."""
    result, used = {}, {}
    for key, name in names:
        words = [word for word in name.split() if word[0].isalnum()]
        letters = "".join(word[0] for word in words[:2]) if len(words) > 1 else "".join(words)[:2]
        letters = letters.upper() or "?"
        used[letters] = used.get(letters, 0) + 1
        result[key] = letters if used[letters] == 1 else f"{letters}{used[letters]}"
    return result


def read_text(place: AgentPlace, frame: int | None, hidden: bool) -> str:
    """Finished work is told with its time: the agent does not look at the frame now."""
    if place.target is None and place.kind in EDITS:
        subject = translate("AgentPlaceView", "правка объектов")
    elif place.target is None:
        subject = {SEEK: translate("AgentPlaceView", "переход к кадру"),
                   REGIONS: translate("AgentPlaceView", "рамки"),
                   RUN: translate("AgentPlaceView", "запуск CV"),
                   DRAFT: translate("AgentPlaceView", "черновик изображения"),
                   }.get(place.kind) or translate("AgentPlaceView", "чтение кадра")
    elif frame is None:
        subject = translate("AgentPlaceView", "кадр не на таймлайне")
    elif hidden:
        subject = translate("AgentPlaceView", "кадр {number}, скрыт фильтром").format(number=frame + 1)
    else:
        subject = translate("AgentPlaceView", "кадр {number}").format(number=frame + 1)
    return f"{subject} · {_work_text(place)}"


def _work_text(place: AgentPlace) -> str:
    time = clock(place.finished_at) if place.finished_at is not None else ""
    if place.phase == "running":
        if place.kind == RUN:
            return translate("AgentPlaceView", "считает: {method}").format(method=place.method)
        if place.kind in EDITS:
            return translate("AgentPlaceView", "готовит правку объектов")
        return {SEEK: translate("AgentPlaceView", "переходит"),
                REGIONS: translate("AgentPlaceView", "готовит рамки"),
                DRAFT: translate("AgentPlaceView", "меняет черновик"),
                }.get(place.kind) or translate("AgentPlaceView", "читает")
    if place.phase == "done":
        if place.kind == RUN:
            return _run_text(place, time)
        if place.kind == DRAFT:
            return translate("AgentPlaceView", "{method}: готово в {time}").format(method=place.method, time=time)
        if place.kind == SEEK:
            text = translate("AgentPlaceView", "открыт агентом в {time}")
        elif place.image_delivered:
            text = translate("AgentPlaceView", "изображение передано в {time}")
        else:
            text = translate("AgentPlaceView", "только данные, без изображения, {time}")
        return text.format(time=time)
    counted = bool(place.regions)  # without outlines the reason says why, and their number is not known
    edits = {"proposed": translate("AgentPlaceView", "предлагает изменить объектов: {count}") if counted
             else translate("AgentPlaceView", "предлагает правку объектов"),
             "applied": translate("AgentPlaceView", "изменено объектов: {count}, {time}") if counted
             else translate("AgentPlaceView", "объекты изменены в {time}"),
             "rejected": translate("AgentPlaceView", "правка отклонена в {time}")} if place.kind in EDITS else {}
    text = {"proposed": translate("AgentPlaceView", "предлагает рамок: {count}"),
            "applied": translate("AgentPlaceView", "добавлено рамок: {count}, {time}"),
            "rejected": translate("AgentPlaceView", "рамки отклонены в {time}"),
            "refused": translate("AgentPlaceView", "отказ в {time}"),
            "cancelled": translate("AgentPlaceView", "отменено в {time}"),
            "failed": translate("AgentPlaceView", "ошибка в {time}"),
            **edits}.get(place.phase) or translate("AgentPlaceView", "результат неизвестен")
    return text.format(count=len(place.regions), time=time)


def _run_text(place: AgentPlace, time: str) -> str:
    """No count and a count of nothing are different: not every method looks for objects."""
    if place.stale:  # first, so that a narrow row does not cut it off
        text = translate("AgentPlaceView", "результат устарел · {method}, {time}")
    elif place.found is None:
        text = translate("AgentPlaceView", "{method}: готово в {time}")
    else:
        text = translate("AgentPlaceView", "{method}: найдено {count}, {time}")
    return text.format(method=place.method, count=place.found, time=time)


def mark_state(place: AgentPlace) -> str:
    if place.phase == "running":
        return RUNNING
    if place.phase in ("proposed", "applied"):
        return PROPOSED if place.phase == "proposed" else MARKED
    if place.phase == "rejected":
        return ""  # nothing of the agent is on the frame, so the timeline has no mark
    if place.phase != "done":
        return FAILED
    if place.kind == RUN:
        return OUTDATED if place.stale else COMPUTED
    if place.kind == DRAFT:
        return COMPUTED
    if place.kind == SEEK:
        return MOVED
    return READ if place.image_delivered else FACTS


class _StateLine(QLabel):
    """Takes the width of its text while there is room and is cut when there is not; the hint has all of it."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._line = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def set_line(self, line: str, hint: str) -> None:
        self._line = line
        self.setToolTip(hint)
        self.setAccessibleName(line)
        self.updateGeometry()
        self._cut()

    def _cut(self) -> None:
        self.setText(self.fontMetrics().elidedText(self._line, Qt.TextElideMode.ElideRight, self.width()))

    def sizeHint(self) -> QSize:
        return QSize(self.fontMetrics().horizontalAdvance(self._line) + 2, super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._cut()


class AgentPlaceCaption(QWidget):
    """The chosen agent, its last work, the way back and «Показать» in the row above the Canvas.

    It never asks the row for room. In a narrow one the name gives way first and the frame last.
    """

    agent_chosen = Signal(str)  # an empty key: the agent that worked last
    exchange_requested = Signal(object)
    details_requested = Signal(str)
    back_requested = Signal(str)
    dialogue_requested = Signal(str)
    run_requested = Signal(str)
    follow_requested = Signal(str)
    language_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("agentPlaceCaption")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._lines: tuple[PlaceLine, ...] = ()
        self._shown = ""
        self._chosen = ""
        self._exchange = self._pressed_exchange = None
        self._return_frame: int | None = None
        self._names = ("", "")  # of the agent, full and short
        self._widths = (0, 0, 0, 0, 0)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 0, 0, 0)
        layout.setSpacing(_GAP)
        self.agent_button = QToolButton(self)
        self.agent_button.setObjectName("agentPlaceAgent")
        self.agent_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.agent_menu = QMenu(self.agent_button)
        self.agent_menu.setObjectName("agentPlaceMenu")
        self.agent_menu.aboutToShow.connect(self._fill_menu)
        self.agent_button.setMenu(self.agent_menu)
        self.state_line = _StateLine(self)
        self.state_line.setObjectName("agentPlaceState")
        self.back_button = QToolButton(self)
        self.back_button.setObjectName("agentPlaceBack")
        self.back_button.clicked.connect(lambda: self.back_requested.emit(self._shown))
        self.show_button = QToolButton(self)
        self.show_button.setObjectName("agentPlaceShow")
        self.show_button.pressed.connect(self._remember_exchange)
        self.show_button.clicked.connect(lambda: self.exchange_requested.emit(self._pressed_exchange))
        for button in (self.agent_button, self.back_button, self.show_button):
            button.setAutoRaise(True)
            button.setFixedHeight(22)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)  # a click leaves the keyboard with the Canvas
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        layout.addWidget(self.agent_button)
        layout.addWidget(self.state_line, 1)
        layout.addWidget(self.back_button)
        layout.addWidget(self.show_button)
        self.hide()

    def present(self, lines: Sequence[PlaceLine], shown: PlaceLine | None, chosen: str) -> None:
        self._lines, self._chosen = tuple(lines), chosen
        self._shown = shown.place.agent_key if shown is not None else ""
        self.setVisible(shown is not None)
        if shown is None:
            return
        name = shown.name if len(shown.name) <= _NAME_CHARS else shown.name[:_NAME_CHARS - 1].rstrip() + "…"
        text = f"{shown.initials} · {name}"
        if len(lines) > 1:
            text += " " + translate("AgentPlaceView", "и ещё {count}").format(count=len(lines) - 1)
        self._names = (text.replace("&", "&&"), shown.initials)
        choose = translate("AgentPlaceView", "Выбрать агента, чья работа с кадрами показана здесь")
        self.agent_button.setToolTip(f"{shown.name} · {shown.text}\n{choose}")
        self.agent_button.setAccessibleName(shown.name)
        self.agent_button.setAccessibleDescription(choose)
        self.state_line.set_line(shown.text, shown.hint)
        self.back_button.setText(shown.back)
        self.back_button.setEnabled(not shown.back_refusal)
        self.back_button.setToolTip(shown.back_refusal or translate(
            "AgentPlaceView", "Снова открыть кадр, который был у вас до перехода агента"))
        self._describe_exchange()
        self._measure()

    def offer_exchange(self, address, *, return_frame: int | None = None) -> None:
        """Canvas owns the visit, including when its thumbnail is folded or disabled."""
        if self._exchange == address and self._return_frame == return_frame:
            return
        self._exchange, self._return_frame = address, return_frame
        if self._shown:
            self._describe_exchange()
            self._measure()

    def _remember_exchange(self) -> None:
        self._pressed_exchange = self._exchange

    def _describe_exchange(self) -> None:
        shown = next(line for line in self._lines if line.place.agent_key == self._shown)
        if self._return_frame is not None:
            text = translate("AgentPlaceView", "Вернуть")
            hint = translate("AgentPlaceView", "Вернуть свой кадр {number} на холст").format(
                number=self._return_frame + 1)
        else:
            text = translate("AgentPlaceView", "Показать")
            if self._exchange is not None:
                hint = translate("AgentPlaceView", "Поменять кадры местами и показать кадр агента на холсте")
            elif not shown.opens:
                hint = shown.missing or shown.place.reason or shown.text
            elif shown.frame is not None and shown.place.highlights_frame:
                hint = translate("AgentPlaceView", "Кадр агента уже на холсте")
            else:
                hint = shown.missing or shown.place.reason or translate(
                    "AgentPlaceView", "Нет кадра для обмена. Подробности шага доступны в меню агента")
        self.show_button.setText(text)
        self.show_button.setEnabled(self._exchange is not None)
        self.show_button.setToolTip(hint)

    def _measure(self) -> None:
        """The full and the short name, the least readable state, the way back and «Показать». Not in ``sizeHint``:
        a changed text asks for a new layout."""
        self.agent_button.setText(self._names[0])
        full = self.agent_button.sizeHint().width()
        self.agent_button.setText(self._names[1])
        short = self.agent_button.sizeHint().width()
        least = self.fontMetrics().horizontalAdvance(translate("AgentPlaceView", "кадр {number}").format(number=9999))
        back = self.back_button.sizeHint().width() + _GAP if self.back_button.text() else 0
        self._widths = (full, short, least + _GAP, back, self.show_button.sizeHint().width() + _GAP)
        self.updateGeometry()
        self._fit()

    def _fit(self) -> None:
        full, short, least, back, show = self._widths
        room = self.width() - self.layout().contentsMargins().left()
        line = self.state_line.sizeHint().width() + _GAP
        self.agent_button.setText(self._names[0 if room >= full + line + back + show else 1])
        self.state_line.setVisible(room >= short + least)
        self.back_button.setVisible(bool(back) and room >= short + least + back)
        self.show_button.setVisible(room >= short + least + back + show)

    def sizeHint(self) -> QSize:
        full, _short, _least, back, show = self._widths
        line = self.state_line.sizeHint().width() + _GAP
        return QSize(self.layout().contentsMargins().left() + full + line + back + show, 22)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 22)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fill_menu(self) -> None:
        self.agent_menu.clear()
        group = QActionGroup(self.agent_menu)
        entries = [("", translate("AgentPlaceView", "Работавший последним"))]
        entries += [(line.place.agent_key, f"{line.initials} · {line.name}: {line.text}") for line in self._lines]
        for key, text in entries:
            action = self.agent_menu.addAction(text.replace("&", "&&"))
            action.setCheckable(True)
            action.setChecked(key == self._chosen)
            action.triggered.connect(lambda _checked=False, key=key: self.agent_chosen.emit(key))
            group.addAction(action)
            if not key:
                self.agent_menu.addSeparator()
        self.agent_menu.addSeparator()
        # A narrow row has no room for its buttons, so the menu always has their commands.
        if self.back_button.text():
            back = self.agent_menu.addAction(self.back_button.text(), self.back_button.click)
            back.setEnabled(self.back_button.isEnabled())
            back.setToolTip(self.back_button.toolTip())
        # A menu may stay open while the agent moves. Keep the address of the displayed command.
        exchange = self.agent_menu.addAction(self.show_button.text())
        exchange.setEnabled(self.show_button.isEnabled())
        exchange.setToolTip(self.show_button.toolTip())
        exchange.triggered.connect(lambda _checked=False, address=self._exchange: self.exchange_requested.emit(address))
        line = next((line for line in self._lines if line.place.agent_key == self._shown), None)
        details = self.agent_menu.addAction(translate("AgentPlaceView", "Подробности шага…"))
        details.setObjectName("agentPlaceDetails")
        details.setEnabled(line is not None and line.opens)
        details.triggered.connect(lambda _checked=False, key=self._shown: self.details_requested.emit(key))
        follow = self.agent_menu.addAction(translate("AgentPlaceView", "Следить за агентом в отдельном окне"))
        follow.setEnabled(line is not None and line.opens)
        follow.triggered.connect(lambda _checked=False, key=self._shown: self.follow_requested.emit(key))
        if line is not None and line.place.kind == RUN:
            run = self.agent_menu.addAction(translate("AgentPlaceView", "Открыть запуск в панели CV"))
            run.triggered.connect(lambda _checked=False, key=self._shown: self.run_requested.emit(key))
        dialogue = self.agent_menu.addAction(translate("AgentPlaceView", "Открыть диалог с агентом"))
        dialogue.triggered.connect(lambda _checked=False, key=self._shown: self.dialogue_requested.emit(key))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.language_changed.emit()
        elif event.type() == QEvent.Type.FontChange and self._shown:
            self._measure()


class AgentFrameView(SpotImageView):
    """The frame and the regions an agent proposes or finds on it. The Canvas of the project is not touched."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._regions: tuple[tuple[AgentRegion, ...], tuple[int, int] | None] = ((), None)
        self._before: dict[str, AgentRegion] = {}
        self._chosen = ""
        self._shapes: dict[str, tuple[QGraphicsItem, ...]] = {}  # the outline comes first, the old one last

    def set_image(self, image, **options) -> None:
        self._remove_shapes()
        super().set_image(image, **options)
        self._draw_regions()
        self._fit_grid()

    def _fit_grid(self) -> None:
        size = self._regions[1]
        if self._image is not None:
            self.set_source_grid((size[0] / self._image.width(), size[1] / self._image.height())
                                 if size and min(size) > 0 else (1.0, 1.0), (0, 0))

    def set_regions(self, regions: Sequence[AgentRegion], source_size: tuple[int, int] | None,
                    before: Sequence[AgentRegion] = ()) -> None:
        """``before``: the same objects by their ids as they were, under the new outlines."""
        old = {region.id: region for region in before}
        if (tuple(regions), source_size) != self._regions or old != self._before:
            self._regions, self._before = (tuple(regions), source_size), old
            self._draw_regions()
            self._fit_grid()

    @Slot(str)
    def choose_region(self, region_id: str) -> None:
        """The others fade; an empty id returns them."""
        self._chosen = region_id
        for key, items in self._shapes.items():
            for item in items:
                item.setOpacity(1.0 if self._chosen not in self._shapes or key == self._chosen else 0.25)

    def region_rects(self) -> dict[str, QRect]:
        """Of the regions in sight, in the coordinates of the viewport."""
        visible = self.viewport().rect()
        rects = {key: self.mapFromScene(items[0].path().boundingRect()).boundingRect().intersected(visible)
                 for key, items in self._shapes.items()}
        return {key: rect for key, rect in rects.items() if not rect.isEmpty()}

    def _remove_shapes(self) -> None:
        for items in self._shapes.values():
            for item in items:
                self.scene().removeItem(item)
        self._shapes.clear()

    def _draw_regions(self) -> None:
        self._remove_shapes()
        regions, size = self._regions
        if self._image is None or not size or min(size) <= 0:
            return
        scale = (self._image.width() / size[0], self._image.height() / size[1])
        for index, region in enumerate(regions):
            if region.state not in ("proposed", "applied", "found"):
                continue
            path = region_outline(region, scale)
            items, old = [], self._before.get(region.id)
            # A dark edge under the colour keeps the line legible over any picture.
            for color, width in ((QColor(0, 0, 0, 170), 4), (QColor(_REGION_COLORS[index % len(_REGION_COLORS)]), 2)):
                pen = QPen(color, width, Qt.PenStyle.DashLine if region.state == "proposed" else Qt.PenStyle.SolidLine)
                pen.setCosmetic(True)
                items.append(self.scene().addPath(path, pen))
            label = self.scene().addText("")
            label.setDefaultTextColor(QColor("white"))
            label.document().setDocumentMargin(0)
            text = escape(f"{index + 1} {region.name}".rstrip())
            label.setHtml(f'<span style="background-color:#202020">&nbsp;{text}&nbsp;</span>')
            label.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            box, height = path.boundingRect(), self._image.height()
            # Outside the region while the picture has room there: its content stays in sight.
            if box.bottom() < 0.92 * height or box.top() < 0.08 * height:
                label.setPos(box.bottomLeft() if box.bottom() < 0.92 * height else box.topLeft())
            else:
                label.setPos(box.topLeft())
                label.setTransform(QTransform.fromTranslate(0, -label.boundingRect().height()))
            if old is not None:
                for color, width in ((QColor(0, 0, 0, 170), 3), (QColor("#d8d8d8"), 1)):
                    pen = QPen(color, width)
                    pen.setCosmetic(True)
                    line = self.scene().addPath(region_outline(old, scale), pen)
                    line.stackBefore(items[0])
                    items.append(line)
            self._shapes[region.id] = (*items, label)
        self.choose_region(self._chosen)


def region_outline(region: AgentRegion, scale: tuple[float, float]) -> QPainterPath:
    points = [QPointF(x * scale[0], y * scale[1]) for x, y in region.points]
    path = QPainterPath()
    if region.shape in ("polygon", "polyline"):
        path.addPolygon(points)
        if region.shape == "polygon":
            path.closeSubpath()
    elif region.shape == "ellipse":
        path.addEllipse(QRectF(points[0], points[1]).normalized())
    else:
        path.addRect(QRectF(points[0], points[1]).normalized())
    return path


class AgentFrameWindow(QWidget):
    """The frame of an agent. It opens without the focus and stays on its frame while the agent goes on."""

    closed = Signal()
    dialogue_requested = Signal()
    run_requested = Signal()
    pixels_requested = Signal(bool)
    spots_changed = Signal()  # or the picture on which they stand

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Tool)
        self.setObjectName("agentFrameWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.line: PlaceLine | None = None
        self._pixel_kind = ""  # of the step on the screen, also when its line is gone
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        self.caption = QLabel(self)
        self.caption.setObjectName("agentFrameCaption")
        self.caption.setTextFormat(Qt.TextFormat.PlainText)
        self.caption.setWordWrap(True)
        self.run_button = QToolButton(self)
        self.run_button.setObjectName("agentFrameRun")
        self.run_button.clicked.connect(self.run_requested)
        self.dialogue_button = QToolButton(self)
        self.dialogue_button.setObjectName("agentFrameDialogue")
        self.dialogue_button.clicked.connect(self.dialogue_requested)
        self.image_view = AgentFrameView(self)
        self.image_view.setObjectName("agentFrameImage")
        self.pixels = AgentPixelView(self)
        self.pictures = QStackedWidget(self)
        self.pictures.addWidget(self.image_view)
        self.pictures.addWidget(self.pixels)
        self.pixels_button = QToolButton(self)
        self.pixels_button.setObjectName("agentFramePixels")
        self.pixels_button.setCheckable(True)
        self.pixels_button.toggled.connect(self._show_pixels)
        self.follow_button = QToolButton(self)
        self.follow_button.setObjectName("agentFrameFollow")
        self.follow_button.setCheckable(True)
        self.spots: tuple[AgentSpot, ...] = ()
        self.spot_bar = AgentSpotBar(self)
        self.spot_bar.clear_requested.connect(lambda: self.set_spots(()))
        for view in (self.image_view, self.pixels.view):
            self.spot_bar.mode_changed.connect(view.set_spot_mode)
            view.spot_drawn.connect(self._add_spot)
            view.touched.connect(self.stay)
        self.pixels.picture_changed.connect(self.spots_changed)
        self.edit_details = AgentEditDetails(self)
        self.edit_details.region_chosen.connect(lambda region: self.stay() if region else None)
        self.edit_details.region_chosen.connect(self.image_view.choose_region)
        self.run_details = AgentRunDetails(self)
        for button in (self.pixels_button, self.run_details.toggle, *self.spot_bar.buttons.values()):
            button.clicked.connect(self.stay)
        head = QHBoxLayout()
        head.addWidget(self.caption, 1)
        head.addWidget(self.follow_button, 0, Qt.AlignmentFlag.AlignTop)
        head.addWidget(self.pixels_button, 0, Qt.AlignmentFlag.AlignTop)
        head.addWidget(self.run_button, 0, Qt.AlignmentFlag.AlignTop)
        head.addWidget(self.dialogue_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)
        layout.addWidget(self.pictures, 1)
        layout.addWidget(self.spot_bar)
        layout.addWidget(self.edit_details)
        layout.addWidget(self.run_details)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, self.close,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

    def begin(self, line: PlaceLine, beside: QWidget) -> None:
        if line.frame is None:
            title = (translate("AgentPlaceView", "{agent}: черновик изображения") if line.place.kind == DRAFT
                     else translate("AgentPlaceView", "{agent}: запуск CV")).format(agent=line.name)
        else:
            title = translate("AgentPlaceView", "{agent}: кадр {number}").format(
                agent=line.name, number=line.frame + 1)
        self.setWindowTitle(title)
        self.dialogue_button.setText(translate("AgentPlaceView", "Открыть диалог"))
        self.follow_button.setText(translate("AgentPlaceView", "Следить"))
        self.follow_button.setToolTip(translate(
            "AgentPlaceView", "Показывать здесь новые шаги этого агента. Ваш кадр не меняется, "
            "а любое действие с картинкой в этом окне останавливает слежение"))
        self.spot_bar.retranslate_ui()
        self.spot_bar.set_mode("")
        self.set_spots(())
        self.run_button.setText(translate("AgentPlaceView", "Открыть в CV"))
        self.run_button.setVisible(line.place.kind == RUN)
        self.pixels_button.setText(translate("AgentPlaceView", "Пиксели"))
        self.pixels_button.setChecked(False)
        self.pixels_button.hide()
        self.image_view.setAccessibleName(title)
        self.line = None  # other work: its end is not the end of the one shown before
        self.follow(line)
        self.image_view.set_image(None, empty_text=translate("AgentPlaceView", "Загрузка изображения…"))
        if not self.testAttribute(Qt.WidgetAttribute.WA_Resized):
            self._stand_beside(beside)
        self.show()

    def follow(self, line: PlaceLine | None) -> None:
        """The same work goes on: a proposal is accepted or rejected. ``None``: the agent has other work now."""
        if line is None:
            if self.line is None or self.line.place.phase != "proposed":
                return
            # Its outcome is not known here, so the preliminary regions must not stay as if still proposed.
            edit, self.line = self.line.place.kind in EDITS, None
            self.image_view.set_regions((), None)
            self.edit_details.set_shifts([])
            self.caption.setText(translate("AgentPlaceView", "Решение по этой правке смотрите в диалоге.") if edit
                                 else translate("AgentPlaceView", "Решение по этим рамкам смотрите в диалоге."))
            return
        ended = self.line is not None and self.line.place.phase != line.place.phase
        self.line, self._pixel_kind = line, line.place.pixel_kind
        self.caption.setText(f"{line.name} · {line.text}")
        if ended and line.place.kind == RUN:
            self.run_details.read_again()
        drawn = line.place.regions if line.place.phase in ("proposed", "applied", "done") else ()
        before = line.place.before_regions if drawn else ()
        self.image_view.set_regions(drawn, line.place.source_size, before)
        self.edit_details.set_shifts(region_shifts(before, drawn))

    @Slot()
    def stay(self) -> None:
        """The person works with this picture, so another step must not take its place."""
        self.follow_button.setChecked(False)

    @Slot(str, object)
    def _add_spot(self, kind: str, points: tuple[tuple[int, int], ...]) -> None:
        pixels = self.pictures.currentWidget() is self.pixels
        self.set_spots((*self.spots, self.spot_bar.spot(
            kind, points, self._pixel_kind if pixels and self._pixel_kind else "frame")))

    def set_spots(self, spots: Sequence[AgentSpot]) -> None:
        self.spots = tuple(spots)
        self.spot_bar.set_spots(self.spots)
        self.image_view.set_spots(self.spots)
        self.pixels.view.set_spots(self.spots)

    def address_refusal(self) -> str:
        if self.pictures.currentWidget() is self.pixels:
            return self.pixels.address_refusal()
        return "" if self.image_view.has_image() else translate("AgentPlaceView", "Снимка для указания пока нет.")

    @Slot(bool)
    def _show_pixels(self, shown: bool) -> None:
        self.pictures.setCurrentWidget(self.pixels if shown else self.image_view)
        self.spots_changed.emit()
        self.pixels_requested.emit(shown)

    def offer_pixels(self, available: bool, reason: str) -> None:
        """The program keeps only the last pictures. Those that are gone leave the reason in their place."""
        shown = self.pixels_button.isChecked()
        self.pixels_button.show()
        self.pixels_button.setEnabled(available or shown)
        self.pixels_button.setToolTip(reason or translate(
            "AgentPlaceView", "Сравнить пиксели до и после. Снимки остаются на этом компьютере"))
        if shown and not available:
            self.pixels.close_pixels(reason)

    def finish(self, image: QImage | None, reason: str) -> None:
        self.image_view.set_image(image, empty_text=reason)
        self.spots_changed.emit()

    def _stand_beside(self, widget: QWidget) -> None:
        """At first in the upper right corner of the Canvas; later where the person left it."""
        area = widget.rect().translated(widget.mapToGlobal(widget.rect().topLeft())).adjusted(24, 40, -24, -24)
        area = area.intersected(widget.screen().availableGeometry())
        self.setGeometry(QStyle.alignedRect(
            Qt.LayoutDirection.LeftToRight, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
            _WINDOW_SIZE.boundedTo(area.size()).expandedTo(QSize(240, 180)), area))

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        self.forget()
        self.closed.emit()

    def forget(self) -> None:
        """A closed window keeps no picture, regions or settings of a run."""
        self.line = None
        self.follow_button.setChecked(False)
        self.spot_bar.set_mode("")
        self.set_spots(())
        self.setWindowTitle("")
        self.caption.clear()
        self.image_view.set_regions((), None)
        self.edit_details.set_shifts([])
        self.pixels_button.setChecked(False)
        self.image_view.set_image(None)
        self.run_details.close_run()


class AgentPlaceView(QObject):
    """Joins the facts of ``AgentPlaces`` with the names of the roster and the timeline of one Selector."""

    anchors_changed = Signal()  # ask ``anchors`` again; a moved or scrolled widget does not tell
    timeline_frame_activated = Signal(int)  # before Capture moves, for the return thumbnail
    agent_chosen = Signal(str)  # by the person; an empty key: the agent that worked last

    def __init__(self, main_window, places: AgentPlaces, timeline=None, roster: AgentRoster | None = None) -> None:
        super().__init__(main_window)
        self._window, self._places = main_window, places
        self._timeline = None  # the advanced timeline; the simple one has no marks and no filter
        self._roster = roster or agent_roster()
        self._chosen = ""   # by the person; an empty key follows the last work
        self._shown = ""
        self._frame_window: AgentFrameWindow | None = None
        self._request: object | None = None
        self._window_line: PlaceLine | None = None  # its dialogue stays within reach after its work is over
        self.lines: tuple[PlaceLine, ...] = ()
        self.caption = AgentPlaceCaption()
        self.caption.agent_chosen.connect(self.choose)
        self.caption.details_requested.connect(self.open_details)
        self.caption.back_requested.connect(self.go_back)
        self.caption.dialogue_requested.connect(self.open_dialogue)
        self.caption.run_requested.connect(self.open_run)
        self.caption.follow_requested.connect(self.follow_agent)
        self.caption.language_changed.connect(self.refresh)
        main_window.canvas_workspace.primary_pane().set_status_widget(self.caption)
        places.remark_sent.connect(self._forget_sent_spots)
        self._next_step = QTimer(self, singleShot=True, interval=_STEP_MS, timeout=self._show_next_step)
        self._refresh = QTimer(self, singleShot=True, interval=_REFRESH_MS, timeout=self.refresh)
        places.changed.connect(self._schedule)
        places.comparison_changed.connect(self._compare_run)
        places.pixels_changed.connect(self._offer_pixels)
        places.reset.connect(self.close_frame)
        self._roster.changed.connect(self._schedule)
        self.bind_timeline(timeline)

    @Slot(object)
    def bind_timeline(self, host) -> None:
        """Capture replaces its timeline with the settings; ``None`` comes before the old one is destroyed."""
        old = self._live_timeline()
        if old is not None:
            old.viewport_changed.disconnect(self._schedule)
            old.current_frame_changed.disconnect(self._schedule)
            old.frame_activated.disconnect(self.timeline_frame_activated)
            old.timeline_canvas.agent_mark_activated.disconnect(self._activate_mark)
            old.timeline_canvas.set_agent_marks(())
        self._timeline = host if host is not None and isValid(host) and hasattr(host, "timeline_canvas") else None
        if self._timeline is not None:
            host.viewport_changed.connect(self._schedule)  # also after another filter of the frames
            host.current_frame_changed.connect(self._schedule)  # the way back depends on the frame of the person
            host.frame_activated.connect(self.timeline_frame_activated)
            host.timeline_canvas.agent_mark_activated.connect(self._activate_mark)
        self.refresh()

    @Slot(str)
    def _activate_mark(self, key: str) -> None:
        # A label may be offset from its frame, even pinned to the edge of the strip.
        # Never follow an agent to a different target during the refresh delay.
        displayed = next((line for line in self.lines if line.place.agent_key == key), None)
        self.refresh()
        timeline = self._live_timeline()
        line = next((line for line in self.lines if line.place.agent_key == key), None)
        if (timeline is None or displayed is None or line is None or line.hidden or line.frame is None
                or line.place.target != displayed.place.target or not mark_state(line.place)):
            return
        if key != self._shown:
            self.choose(key)
        timeline.activate_frame(line.frame)

    def _live_timeline(self):
        if self._timeline is not None and not (isValid(self._timeline) and isValid(self._timeline.timeline_canvas)):
            self._timeline = None
        return self._timeline

    # -- what is shown

    def shown_key(self) -> str:
        """The agent of the line above the Canvas, empty when no agent works with frames."""
        return self._shown

    def _schedule(self, *_timeline) -> None:
        if not self._refresh.isActive() and (self.lines or self._places.places()):
            self._refresh.start()

    @Slot()
    def refresh(self) -> None:
        self.lines = self._read_lines()
        by_key = {line.place.agent_key: line for line in self.lines}
        if self._chosen not in by_key:
            self._chosen = ""
        shown = by_key.get(self._chosen) or by_key.get(self._shown)
        if not self._chosen and (shown is None or shown.place.phase != "running"):
            shown = self.lines[0] if self.lines else None
        self._shown = shown.place.agent_key if shown is not None else ""
        self.caption.present(self.lines, shown, self._chosen)
        timeline = self._live_timeline()
        if timeline is not None:
            timeline.timeline_canvas.set_agent_marks(
                TimelineAgentMark(line.place.agent_key, line.frame, line.initials,
                                  f"{line.name}: {line.text}", mark_state(line.place),
                                  focused=line is shown and line.place.highlights_frame)
                for line in self.lines if line.frame is not None and mark_state(line.place))
        window = self._frame_window
        if window is not None and window.line is not None:
            operation = window.line.place.operation_id
            window.follow(next((line for line in self.lines if line.place.operation_id == operation), None))
            self._offer_pixels()
        if window is not None and window.isVisible():
            self._offer_spots()
            self._show_next_step()
        self.anchors_changed.emit()

    def anchors(self, agent_key: str = "") -> tuple[AgentAnchor, ...]:
        """Where the agent can be seen now; an empty key means the agent of the line above the Canvas."""
        key = agent_key or self._shown
        line = next((line for line in self.lines if line.place.agent_key == key), None)
        if line is None:
            return ()
        operation, found = line.place.operation_id, []
        caption = self.caption
        if key == self._shown and caption.isVisible():
            keep = tuple(child.geometry() for child in (
                caption.agent_button, caption.state_line, caption.back_button, caption.show_button)
                if child.isVisible())
            found.append(AgentAnchor("caption", key, operation, caption, caption.agent_button.geometry(), keep))
        timeline = self._live_timeline()
        if timeline is not None and timeline.timeline_canvas.isVisible():
            strip = timeline.timeline_canvas
            placed = {item.mark.key: item.rect.toAlignedRect() for item in strip.placed_agent_marks()}
            if key in placed:
                focus = strip.current_frame_rect().toAlignedRect()
                found.append(AgentAnchor("mark", key, operation, strip, placed[key], (*placed.values(), focus)))
        window = self._frame_window
        if window is not None and window.isVisible() and window.line is not None \
                and window.line.place.operation_id == operation:
            rects = window.image_view.region_rects() if window.image_view.isVisible() else {}
            found += [AgentAnchor("region", key, operation, window.image_view.viewport(), rect,
                                  tuple(rects.values()), region) for region, rect in rects.items()]
        return tuple(found)

    def _read_lines(self) -> tuple[PlaceLine, ...]:
        places = self._places.places()
        if not places:
            return ()
        rows = {row.key: row for row in self._roster.rows}
        fallback = translate("AgentPlaceView", "Агент")
        names = {place.agent_key: rows[place.agent_key].name if place.agent_key in rows else fallback
                 for place in places}
        # The order of the list keeps the number of an agent when another one reads.
        ordered = [key for key in rows if key in names] + [key for key in names if key not in rows]
        initials = agent_initials([(key, names[key]) for key in ordered])
        timeline = self._live_timeline()
        projection = timeline.frame_projection if timeline is not None else None
        lines = []
        for place in places:
            frame, missing = self._places.locate(place.target) if place.target is not None else (None, "")
            hidden = frame is not None and projection is not None and not projection.contains(frame)
            row = rows.get(place.agent_key)
            name = row.title if row is not None and row.parent else names[place.agent_key]
            lines.append(PlaceLine(place, initials[place.agent_key], name, frame, hidden,
                                   read_text(place, frame, hidden), missing, *self._way_back(place)))
        return tuple(lines)

    def _way_back(self, place: AgentPlace) -> tuple[str, str]:
        if place.kind != SEEK or place.phase != "done" or place.origin is None:
            return "", ""
        frame, _missing = self._places.locate(place.origin)
        text = translate("AgentPlaceView", "Вернуться") if frame is None else translate(
            "AgentPlaceView", "К кадру {number}").format(number=frame + 1)
        available, refusal = self._places.can_return(place)
        return text, "" if available else refusal or translate("AgentPlaceView", "Вернуться к прежнему кадру нельзя")

    @Slot(str)
    def go_back(self, key: str) -> None:
        """The owner moves the frame and answers in words; it also refuses when the person has gone on."""
        line = next((line for line in self.lines if line.place.agent_key == key and line.back), None)
        if line is not None:
            _returned, answer = self._places.return_to_origin(line.place)
            if answer:
                self._window.statusBar().showMessage(answer)
        self.refresh()

    @Slot(str)
    def choose(self, key: str) -> None:
        self._chosen = key
        self.refresh()
        self.agent_chosen.emit(key)

    @Slot(str)
    def open_dialogue(self, key: str) -> None:
        self._open_dialogue(next((line for line in self.lines if line.place.agent_key == key), None))

    @Slot()
    def _open_dialogue_of_window(self) -> None:
        """The owner knows the last work only, and the agent may have gone on in the same dialogue."""
        shown = self._window_line
        if shown is not None:
            work = (shown.place.agent_key, shown.place.session_id)
            self._open_dialogue(next(
                (line for line in self.lines if (line.place.agent_key, line.place.session_id) == work), shown))

    def _open_dialogue(self, line: PlaceLine | None) -> None:
        if line is not None:
            self._tell(*self._places.open_dialogue(line.place))

    @Slot(str)
    def open_run(self, key: str) -> None:
        self._open_run(next((line for line in self.lines if line.place.agent_key == key), None))

    @Slot()
    def _open_run_of_window(self) -> None:
        self._open_run(self._window_line)  # this very run, also after a newer one

    def _open_run(self, line: PlaceLine | None) -> None:
        if line is not None:
            self._tell(*self._places.open_run(line.place))

    def _run_details(self, line: PlaceLine) -> tuple[dict | None, str]:
        return self._places.run_details(self._shown_run(line))

    def _run_comparison(self, line: PlaceLine) -> tuple[dict | None, str]:
        return self._places.run_comparison(self._shown_run(line))

    def _shown_run(self, line: PlaceLine) -> AgentPlace:
        """The run in the window, whatever the agent does since."""
        return (self._frame_window.line or line).place

    @Slot()
    def _compare_run(self) -> None:
        if self._frame_window is not None:
            self._frame_window.run_details.compare_again()

    @Slot()
    def _offer_pixels(self) -> None:
        window = self._frame_window
        if window is not None and window.line is not None and window.line.place.pixel_kind:
            window.offer_pixels(*self._places.can_open_pixels(window.line.place))

    @Slot(bool)
    def _open_pixels(self, shown: bool) -> None:
        window = self._frame_window
        if shown and window.line is not None:
            window.pixels.open(partial(self._places.open_pixels, window.line.place), self._places.cancel_pixels)
        else:
            window.pixels.close_pixels()
        self.anchors_changed.emit()

    def _tell(self, done: bool, answer: str) -> None:
        if not done and answer:
            self._window.statusBar().showMessage(answer)

    # -- a look at the frame

    @Slot(str)
    def open_details(self, key: str) -> None:
        """Opens the frame of this read beside the work of the person, without a seek."""
        self.refresh()  # the line on the screen may be older than the access of the agent
        line = next((line for line in self.lines if line.place.agent_key == key), None)
        if line is None or not line.opens:
            return
        if self._frame_window is not None:
            self._frame_window.stay()  # the person asked for this very step
        self._show_line(line)

    @Slot(str)
    def follow_agent(self, key: str) -> None:
        self.open_details(key)
        if self._window_line is not None and self._window_line.place.agent_key == key:
            self._frame_window.follow_button.setChecked(True)

    @Slot()
    def _show_next_step(self) -> None:
        """Only in the window of the agent: the frame, the scale and the selection of the person stay."""
        window, shown = self._frame_window, self._window_line
        if self._next_step.isActive() or shown is None or not window.follow_button.isChecked():
            return
        line = next((line for line in self.lines if line.place.agent_key == shown.place.agent_key), None)
        if line is not None and line.opens and line.place.operation_id != shown.place.operation_id:
            self._show_line(line)

    @Slot()
    def _offer_spots(self) -> None:
        window, shown = self._frame_window, self._window_line
        if shown is None:
            return
        place = self._shown_run(shown)
        allowed, reason = self._places.can_remark(place)
        mask = place.pixel_kind == "mask" and window.pictures.currentWidget() is window.pixels
        window.spot_bar.offer(window.address_refusal() if allowed else reason, mask=mask)

    @Slot()
    def _send_spots(self) -> None:
        """Opens the ordinary message; nothing goes to the agent before the person sends it."""
        window, shown = self._frame_window, self._window_line
        if shown is not None and window.spots:
            self._tell(*self._places.compose_remark(self._shown_run(shown), window.spots))

    @Slot(object, object)
    def _forget_sent_spots(self, place: AgentPlace, spots: tuple[AgentSpot, ...]) -> None:
        """Only those that have gone: another step or places added since then stay."""
        shown = self._window_line
        if shown is not None and tuple(spots) == self._frame_window.spots and (
                (shown.place.agent_key, shown.place.operation_id) == (place.agent_key, place.operation_id)):
            self._frame_window.set_spots(())

    def _show_line(self, line: PlaceLine) -> None:
        if self._frame_window is None:
            self._frame_window = AgentFrameWindow(self._window)
            self._frame_window.closed.connect(self._cancel)
            self._frame_window.closed.connect(self.anchors_changed)
            self._frame_window.dialogue_requested.connect(self._open_dialogue_of_window)
            self._frame_window.run_requested.connect(self._open_run_of_window)
            self._frame_window.pixels_requested.connect(self._open_pixels)
            self._frame_window.spots_changed.connect(self._offer_spots)
            self._frame_window.spot_bar.send_requested.connect(self._send_spots)
            self._frame_window.follow_button.toggled.connect(self._show_next_step)
        self._cancel()
        self._next_step.start()
        window, self._window_line = self._frame_window, line
        window.begin(line, self._window.canvas_workspace)
        if line.place.kind == RUN:
            window.run_details.set_run(line.place.method, partial(self._run_details, line),
                                       partial(self._run_comparison, line))
        else:
            window.run_details.close_run()
        self._offer_pixels()
        if line.frame is None:
            window.finish(None, line.missing or line.place.reason
                          or translate("AgentPlaceView", "Кадра этого запуска на таймлайне нет."))
            if line.place.kind == RUN:
                window.run_details.toggle.setChecked(True)
            if window.pixels_button.isVisible() and window.pixels_button.isEnabled():
                window.pixels_button.setChecked(True)  # there is no frame to begin with
            return
        request = self._request = object()

        def receive(image: QImage | None, reason: str) -> None:
            if request is self._request:
                self._request = None
                window.finish(image, reason)
                self.anchors_changed.emit()

        self._places.open_snapshot(line.place.target, receive)

    @Slot()
    def _cancel(self) -> None:
        self._window_line = None
        if self._request is not None:
            self._request = None
            self._places.cancel_snapshot()

    @Slot()
    def close_frame(self) -> None:
        """Another project, a stop or closed access: the picture goes with the facts."""
        self._request = self._window_line = None
        if self._frame_window is not None:
            self._frame_window.forget()
            self._frame_window.hide()
        self.refresh()


__all__ = ["AgentAnchor", "AgentFrameWindow", "AgentPlaceCaption", "AgentPlaceView", "PlaceLine", "agent_initials",
           "mark_state", "read_text"]
