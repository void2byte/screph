"""An open line never becomes a selection area, and a refused request changes nothing."""

import json
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QWidget

from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.ui.authoring.menu.presenter import SubjectMenuPresenter
from screen_selector.selector.ui.info_panel.controllers.inspector_actions import (
    area_membership,
    element_annotations,
    semantic_commands,
)
from ui_common import notifications


def _line(element_id: str) -> ScreenElement:
    element = ScreenElement(0, 0, 20, 20, id=element_id)
    element.geometry_v1 = GeometryV1(
        GeometryKind.POLYLINE, points=((0, 0), (20, 20), (20, 0)), closed=False,
        source_revision="revision", source_size=(100, 100))
    return element


@pytest.fixture
def panel(qtbot, monkeypatch):
    """One rectangle and one line; the frames of an element are released by request."""
    view = QWidget()
    qtbot.addWidget(view)
    elements = {"box": ScreenElement(0, 0, 10, 10, id="box"), "line": _line("line")}
    told, released = [], []
    monkeypatch.setattr(notifications, "warning", lambda _parent, title, text: told.append((title, text)))

    def release(element_id, *, reason):
        released.append((element_id, reason))
        return True

    controller = SimpleNamespace(
        view=view, canvas=None, current_selected_element_id="line",
        main_window=SimpleNamespace(
            frame_bound_series_capture_controller=SimpleNamespace(release_element=release)),
        selection_manager=SimpleNamespace(elements=elements, get_element_by_id=elements.get),
        _current_element_for_selection_area_action=lambda: elements["line"],
        _release_frame_capture_element=release,
        _require_object_unlocked=lambda *_args: True,
        _selection_area_service=lambda: None,
        _update_view_for_selected_element=lambda _element_id: None)
    controller.apply_element_type_from_semantic_command = (
        lambda *args, **kwargs: semantic_commands.apply_element_type_from_semantic_command(
            controller, *args, **kwargs))
    return SimpleNamespace(controller=controller, elements=elements, told=told, released=released)


def _by_button(panel):
    area_membership.on_selection_area_convert_from_element_requested(panel.controller)


def _by_menu(panel):
    menu = SubjectMenuPresenter(panel.controller)
    menu.policy._ensure_unlocked = lambda *_args: True
    menu.mutations._convert_to_selection_areas(["box", "line"])


def _by_type(panel):
    element_annotations.on_element_markup_type_changed(panel.controller, "gui_automation", "SELECTION_AREA")


def _by_command(panel):
    assert not panel.controller.apply_element_type_from_semantic_command(
        "line", "selection_area", type_catalog_id="gui_automation")
    panel.told.append(("", "the caller gets False"))


@pytest.mark.parametrize("request_area", [_by_button, _by_menu, _by_type, _by_command])
def test_a_line_is_refused_before_anything_is_released(panel, request_area):
    def state():
        return {
            key: (element.element_type, element.type_id, element.geometry_v1,
                  json.dumps(element.properties, sort_keys=True, default=str))
            for key, element in panel.elements.items()
        }

    before = state()

    request_area(panel)

    assert state() == before
    assert panel.released == []
    assert len(panel.told) == 1
