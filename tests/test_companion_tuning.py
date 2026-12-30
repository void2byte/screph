"""The character acts out an agent's edit of a processing setting at the field on Canvas."""

from dataclasses import dataclass, replace
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QPointF, QRect, QRectF, Signal

from screen_selector.selector.ui.canvas.companion_target import visible_canvas
from screen_selector.selector.ui.canvas.companion_tuning import CompanionTuning
from tests.test_companion_camera import scene  # noqa: F401
from tests.test_companion_work import _finish, stage  # noqa: F401


@dataclass(frozen=True)
class _Change:
    field: str
    viewport: object
    before_text: str = "50"
    after_text: str = "35"
    by_agent: bool = True


class _Settings(QObject):
    """The card on Canvas without the CV panel behind it."""

    field_edited = Signal(object)

    def __init__(self, viewport):
        super().__init__(viewport)
        self.rects = {"low": QRect(300, 200, 86, 26), "high": QRect(300, 252, 86, 26)}
        self.opened = []

    def field_rect(self, change):
        return self.rects.get(change.field)

    def show_field(self, change):
        self.opened.append(change.field)


@pytest.fixture
def tuning(stage):  # noqa: F811
    owner, agent, view, place, clock = stage
    viewport = view.parentWidget()
    settings = _Settings(viewport)
    owner.tuning = CompanionTuning(owner, settings)
    low = _Change("low", viewport)

    def field(name):
        corner = owner.actor.viewport().mapFromGlobal(viewport.mapToGlobal(settings.rects[name].topLeft()))
        return QRectF(QPointF(corner), settings.rects[name].size())

    return SimpleNamespace(owner=owner, settings=settings, view=view, clock=clock, low=low, field=field,
                           agent=agent, place=place)


def _arrive(owner):
    owner._follow()  # the card opens the step first
    assert owner.flight.moving
    _finish(owner.flight)
    owner._follow()
    assert owner.actor.skit.busy


def _play(owner):
    for _ in range(200):
        if not owner.actor.skit.busy:
            return
        owner.actor.advance_frame(1 / 30)
    raise AssertionError("the skit does not end")


def test_every_edit_of_the_agent_is_pulled_out_at_its_field(tuning):
    owner, actor = tuning.owner, tuning.owner.actor
    scale = tuning.view.scale_factor
    tuning.settings.field_edited.emit(tuning.low)
    tuning.settings.field_edited.emit(replace(tuning.low, field="high", before_text="150", after_text="90"))
    for name, value in (("low", ("50", "35")), ("high", ("150", "90"))):
        _arrive(owner)
        assert tuning.settings.opened[-1] == name
        assert actor.skit.skit.name == "tune" and actor.skit._sight.change == value
        # Beside the field, not over it.
        field = tuning.field(name)
        assert actor.robot.pos().x() > field.right()
        assert actor.robot.pos().y() == pytest.approx(field.center().y())
        assert visible_canvas(actor, tuning.view).contains(actor.robot.pos())
        _play(owner)
        owner._follow()
    assert not owner.tuning.busy and owner.flight.moving
    _finish(owner.flight)
    owner._follow()
    assert not owner._away and (actor.robot.pos() - owner._home()).manhattanLength() < 1
    assert tuning.view.scale_factor == scale


def test_a_person_keeps_the_field_and_the_figure_gives_way(tuning):
    owner, actor = tuning.owner, tuning.owner.actor
    tuning.settings.field_edited.emit(replace(tuning.low, by_agent=False))
    assert not owner.tuning.busy and not owner.flight.moving
    owner.set_preferences(replace(owner.preferences, gestures=False))
    tuning.settings.field_edited.emit(tuning.low)
    assert not owner.tuning.busy
    owner.set_preferences(replace(owner.preferences, gestures=True))
    tuning.settings.field_edited.emit(tuning.low)
    _arrive(owner)
    owner.manual_input()
    assert not actor.skit.busy and not owner.tuning.busy
    # The card closes while the figure is at work.
    tuning.settings.field_edited.emit(tuning.low)
    owner._follow()
    tuning.settings.rects.clear()
    actor.advance_frame(1 / 30)
    owner._follow()
    assert not owner.tuning.busy and not actor.skit.busy
    for _ in range(15):  # it straightens up first
        actor.advance_frame(1 / 30)
    owner._follow()
    _finish(owner.flight)
    owner._follow()
    assert not owner._away and (actor.robot.pos() - owner._home()).manhattanLength() < 1


def test_an_edit_takes_over_the_work_on_the_image(tuning):
    owner, actor = tuning.owner, tuning.owner.actor
    tuning.agent.publish(replace(tuning.place, phase="applied"))
    assert owner._active
    tuning.settings.field_edited.emit(tuning.low)
    if owner.camera.moving:
        _finish(owner.camera._animation)
        owner._follow()
    assert not owner._active
    _arrive(owner)
    _play(owner)
    owner._follow()
    assert not owner._active and actor.agent_effects.frame is None
