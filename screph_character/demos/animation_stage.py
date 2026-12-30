"""The reloadable half of the animation stand: a picture, the character and a looped performance."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import monotonic
import traceback

from PySide6.QtCore import QCoreApplication, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from screph_character import AgentEffectTarget, RobotActor
from screph_character.action_catalog import ACTION_CATALOG, TARGET_ACTIONS
from screph_character.demos.animation_eyes import look
from screph_character.demos.animation_pictures import BY_NAME, PICTURES, SAMPLES
from screph_character.expression import EMOTIONS
from screph_character.paths import PACKAGE_ROOT
from screph_character.skits import SKITS

PAUSE = .7  # seconds between two rounds of the loop


def error_text(error):
    """The place in the package where the code failed, short enough for one line."""
    if isinstance(error, SyntaxError):
        return f"{Path(error.filename or '?').name}:{error.lineno} — {error.msg}"
    frames = [frame for frame in traceback.extract_tb(error.__traceback__)
              if Path(frame.filename).is_relative_to(PACKAGE_ROOT)]
    place = f"{Path(frames[-1].filename).name}:{frames[-1].lineno} — " if frames else ""
    return f"{place}{type(error).__name__}: {error}"


@dataclass(frozen=True)
class Act:
    key: str
    group: str
    label: str


class AnimationStage(QWidget):
    """Runs one act again and again. An error stops the act and is reported, the window lives on."""

    failed = Signal(str)
    advanced = Signal(float, float)  # elapsed, duration (0 when the act has no fixed length)
    finished_round = Signal()
    picture_changed = Signal(str)

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.setMinimumSize(420, 320)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.state = state  # shared with the window, so that new code continues where the old one was
        self.pictures = PICTURES
        self._load_picture()
        self._sight = None
        self._round = 0
        self.actor = RobotActor(self, base_scale=state["size"], widget_surfaces=False)
        self.actor.timer.stop()  # the stand owns the clock: speed, pause and rewinding
        self.acts = self._list_acts()
        self.key = None
        self._elapsed = self._rest = 0.
        self._flip = False
        self._drag = None
        self._broken = False
        self._last = monotonic()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

    def _list_acts(self):
        def words(context, text):
            return QCoreApplication.translate(context, text)

        eyes = self.tr("Что внутри рамки")
        acts = [Act("look:inside", eyes, self.tr("Посмотреть и решить самому"))]
        acts += [Act("skit:" + name, eyes, words("CharacterSkit", skit.label)) for name, skit in SKITS.items() if skit.likes]
        acts += [Act("skit:" + name, self.tr("Сценки у предмета"), words("CharacterSkit", skit.label))
                 for name, skit in SKITS.items() if not skit.likes]
        light = self.tr("Работа агента")
        acts += [Act("light:scan", light, self.tr("Чтение кадра")), Act("light:laser", light, self.tr("Обводка контура")),
                 Act("light:analyze", light, self.tr("Анализ области")), Act("light:pulse", light, self.tr("Готовый результат"))]
        move = self.tr("Перемещение")
        acts += [Act("move:flight", move, self.tr("Перелёт")), Act("move:walk", move, self.tr("Прогулка")),
                 Act("move:jump", move, self.tr("Прыжок")), Act("move:crt", move, self.tr("Перенос через экран")),
                 Act("move:power", move, self.tr("Выключиться и включиться"))]
        acts += [Act("gesture:" + action.name, self.tr("Жесты"), words("CharacterActionCatalog", action.label))
                 for action in ACTION_CATALOG if action.name not in TARGET_ACTIONS]
        names = dict(friendly=self.tr("Спокойствие"), happy=self.tr("Радость"), curious=self.tr("Интерес"),
                     surprised=self.tr("Удивление"), focused=self.tr("Внимание"), sleepy=self.tr("Сон"))
        return acts + [Act("face:" + name, self.tr("Лицо"), names.get(name, name)) for name in EMOTIONS]

    # Geometry -------------------------------------------------------------------------------------

    def _picture_rect(self):
        size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding)
        return QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2, size.width(), size.height())

    def target(self):
        """The object of the performance: a part of the picture, so it moves with the window."""
        picture, part = self._picture_rect(), QRectF(*self.state["area"])
        return QRectF(picture.x() + part.x() * picture.width(), picture.y() + part.y() * picture.height(),
                      part.width() * picture.width(), part.height() * picture.height())

    def station(self):
        """The place beside the object, on its other side when the window ends."""
        area, scale = self.target(), self.actor.character_scale
        x = area.left() - 88 * scale
        if x < 90 * scale:
            x = area.right() + 88 * scale
        y = min(max(area.bottom() - 100 * scale, 150 * scale), self.height() - 115 * scale)
        return QPointF(min(max(x, 60 * scale), self.width() - 60 * scale), y)

    # Pictures -------------------------------------------------------------------------------------

    def _load_picture(self):
        name = self.state["picture"]
        self.image = BY_NAME[name].load() if name in BY_NAME else QPixmap(name)

    def show_picture(self, name, frame=0):
        """``frame`` is one of the prepared frames, the person may draw another one at any time."""
        if name != self.state["picture"]:
            self.state["picture"] = name
            self._load_picture()
        frames = BY_NAME[name].frames if name in BY_NAME else ((.3, .3, .35, .35),)
        self.state["area"], self.state["own"] = frames[frame % len(frames)], False
        self._sight = None
        self.update()
        self.picture_changed.emit(name)

    def sight(self):
        """Look into the frame again only after the picture, the frame or the words have changed."""
        words = self.state["words"].get(self.state["picture"], ())
        key = self.state["picture"], self.state["area"], len(words)
        if self._sight is None or self._sight[0] != key:
            self._sight = key, look(self.image, QRectF(*self.state["area"]), words)
        return self._sight[1]

    def _skit_for(self, kind):
        """The skits differ, so the next round may answer the same finding in another way."""
        names = [name for name, skit in SKITS.items() if skit.likes == kind] or [
            name for name, skit in SKITS.items() if not skit.likes]
        return names[self._round % len(names)]

    def _find_sample(self, key):
        """A skit about circles needs a circle. A frame drawn by the person is left alone."""
        kind, name = key.split(":")
        likes = SKITS[name].likes if kind == "skit" else ""
        if likes in SAMPLES and not self.state["own"]:
            self.show_picture(*SAMPLES[likes])

    # Performance ----------------------------------------------------------------------------------

    def play(self, key):
        self.key, self._broken = key, False
        self._guard(self._find_sample, key)
        self._flip = False
        self._guard(self._start)

    def _guard(self, call, *arguments):
        try:
            return call(*arguments)
        except Exception as error:  # noqa: BLE001 - unfinished animation code is the normal state of this stand
            traceback.print_exc()
            self._broken = True
            self.failed.emit(error_text(error))
            try:
                self.actor.cancel_skit()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _start(self):
        actor = self.actor
        kind, name = self.key.split(":")
        self._elapsed = self._rest = 0.
        actor.cancel_skit()
        actor.clear_agent_effect()
        actor.clear_emotion()
        self._flip = not self._flip
        if kind != "move" or self._flip:
            actor.place(self.station(), base_scale=self.state["size"])
        if kind == "skit":
            actor.play_skit(name, self.target, self.sight())
        elif kind == "look":
            if self._round and not self.state["own"] and self.state["picture"] in BY_NAME:
                self._next_frame()
                actor.place(self.station(), base_scale=self.state["size"])
            actor.play_skit(self._skit_for(self.sight().kind), self.target, self.sight())
            self._round += 1
        elif kind == "light":
            actor.look_at(lambda: actor.agent_effects.aim or self.target().center(), identity="stand")
            actor.show_agent_effect(object(), lambda: self._light(name))
        elif kind == "gesture":
            actor.play_editor_action(name)
        elif kind == "face":
            actor.emotion(name, seconds=2.4)
        elif name == "power":
            actor.set_power(False)
        else:
            home, scale = self.station(), actor.character_scale
            away = QPointF(self.width() - home.x(), max(150 * scale, home.y() - (90 if name == "flight" else 0)))
            goal = away if self._flip else home
            if name == "jump":
                actor.jump_to(home + QPointF(0, -80 * scale) if self._flip else home)
            elif name == "walk":
                actor.walk_to(QPointF(goal.x(), home.y()), speed=120)
            else:
                actor.relocate_to(goal, seconds=1.4, style="teleport" if name == "crt" else "boost")

    def _next_frame(self):
        """Every frame of a picture, then the next picture: each time something else is inside."""
        names = [picture.name for picture in PICTURES]
        name = self.state["picture"]
        frames = BY_NAME[name].frames
        index = frames.index(self.state["area"]) + 1 if self.state["area"] in frames else 0
        if index < len(frames):
            self.show_picture(name, index)
        else:
            self.show_picture(names[(names.index(name) + 1) % len(names)])

    def _light(self, kind):
        area = self.target()
        outline = QPainterPath()
        outline.addEllipse(area.adjusted(4, 4, -4, -4))
        return AgentEffectTarget(kind, area, (outline,) if kind == "laser" else ())

    @property
    def _playing(self):
        actor, (kind, name) = self.actor, self.key.split(":")
        if kind in {"skit", "look"}:
            return actor.skit.busy
        if kind == "light":
            return actor.agent_effects.busy
        if kind == "gesture":
            return actor.editor_action_busy
        if kind == "face":
            return self._elapsed < 2.8
        if name == "power" and actor.power.state == "off":
            actor.set_power(True)
        return actor.busy or self._elapsed < .3

    @property
    def clock(self):
        """Owner of a position in time that may be moved, for skits and gestures."""
        actor = self.actor
        if actor.skit.busy:
            return actor.skit.elapsed, actor.skit.skit.seconds
        if actor.editor_action_busy:
            return actor.editor_action._elapsed, actor.editor_action._seconds
        return self._elapsed, 0.

    def seek(self, fraction):
        actor = self.actor
        if not actor.skit.busy and not actor.editor_action_busy and self.key.split(":")[0] in {"skit", "gesture", "look"}:
            self._guard(self._start)
        if actor.skit.busy:
            actor.skit.seek(fraction * actor.skit.skit.seconds)
        elif actor.editor_action_busy:
            actor.editor_action._elapsed = fraction * actor.editor_action._seconds
        self._guard(actor.advance_frame, 0.)
        self.advanced.emit(*self.clock)

    def _tick(self):
        now = monotonic()
        step, self._last = min(.1, now - self._last) * self.state["speed"], now
        if self.key is None or self._broken or self.state["paused"]:
            return
        self._guard(self._advance, step)

    def _advance(self, step):
        self._elapsed += step
        self.actor.advance_frame(step)
        self.advanced.emit(*self.clock)
        if self._playing:
            return
        self._rest += step
        if self._rest >= PAUSE:
            self.finished_round.emit()
            if self._rest >= PAUSE:  # the window did not choose another act
                self._start()

    def rehearse(self, key):
        """Try every part of a skit once before the new code takes the place of the old one."""
        self.key = key
        if key.startswith("skit:"):
            self._find_sample(key)
        elif key != "look:inside":
            return
        self._start()
        self._round = 0
        skit = self.actor.skit
        for index in range(1, 30):
            if skit.busy:
                skit.seek(skit.skit.seconds * index / 30)
                self.actor.advance_frame(0.)
        self.actor.cancel_skit()

    def close_stage(self):
        self._timer.stop()
        self.actor.stop()
        self.hide()
        self.deleteLater()

    # Picture --------------------------------------------------------------------------------------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(self._picture_rect(), self.image, QRectF(self.image.rect()))
        if self._drag is not None or self.underMouse():
            painter.setPen(QPen(QColor(0, 0, 0, 120), 3))
            painter.drawRect(self.target())
            painter.setPen(QPen(QColor("white"), 1, Qt.PenStyle.DashLine))
            painter.drawRect(self.target())
        painter.end()

    def enterEvent(self, event):
        self.update()

    def leaveEvent(self, event):
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.key is not None and not self._broken:
            self._guard(self._start)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.position()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            rect, picture = QRectF(self._drag, event.position()).normalized(), self._picture_rect()
            if min(rect.width(), rect.height()) > 24:
                self.state["area"] = ((rect.x() - picture.x()) / picture.width(), (rect.y() - picture.y()) / picture.height(),
                                      rect.width() / picture.width(), rect.height() / picture.height())
                self.state["own"] = True
                self.update()

    def mouseReleaseEvent(self, event):
        if self._drag is not None:
            self._drag = None
            self.update()
            if self.key is not None:
                self.play(self.key)
