"""Processing settings shown and edited on Canvas beside the region they belong to."""

import os
from contextlib import contextmanager
from copy import copy
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect, QSize
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QMenu, QMessageBox

from ai_agent.action_registry import build_default_action_registry
from ai_agent.action_router import AgentActionRouter
from ai_agent.adapters.cv import CVAgentAdapter
from ai_agent.contracts import ActionStatus
from screen_selector.cv.panel.constants import (
    UI_MODE_PIPELINE_GRAPH,
    UI_MODE_PIPELINE_LINEAR,
    UI_MODE_SINGLE_METHOD,
    get_current_algo_mode_key,
    restore_algo_mode_selection,
)
from screen_selector.cv.panel.processing_settings import AGENT, PERSON
from screen_selector.cv.pipeline.models import PipelineSpec, new_step
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.canvas.cv_settings_card import choose_place
from screen_selector.selector.ui.canvas.widgets.cv_compute_prompt import element_region
from screen_selector.selector.ui.canvas.widgets.cv_settings_overlay import SHOWN_SETTING_KEY
from screen_selector.selector.ui.cv_compute_actions import add_open_cv_binding_action
from tests.test_image_edit_agent import _call, _window

PICTURE = "application_test_lab/fixtures/agent_annotation/bicycle-1.jpg"


def add_region(window, name, bounds):
    canvas = window.canvas_controller
    element = ScreenElement(*bounds, name=name, properties={
        **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token()})
    canvas.create_element(element)
    return element.id


def set_up(window, qtbot, element_id, mode, method="Edges", steps=()):
    """Author a processing in the panel for the object and run it, which binds it."""
    window.canvas_controller.select_element_on_canvas(element_id)
    panel = window.cv_panel_widget
    qtbot.waitUntil(lambda: panel.active_cv_roi_element_id() == element_id, timeout=5000)
    if mode != UI_MODE_SINGLE_METHOD:
        spec = PipelineSpec(steps=[new_step(step) for step in steps])
        panel.pipeline_editor.start_method_chain(spec)
    assert restore_algo_mode_selection(panel, {"ui_mode": mode, "single_method": method})
    if mode != UI_MODE_SINGLE_METHOD:
        panel.pipeline_editor.select_runtime_mode(mode)
    panel.apply(force_save=True)
    qtbot.waitUntil(lambda: window.deferred_cv_binding.has_binding(element_id), timeout=20000)


@contextmanager
def selector_with_picture(qtbot, monkeypatch, tmp_path, size=(1500, 950)):
    window = _window(qtbot, monkeypatch, tmp_path)
    try:
        window.resize(*size)
        window.show()
        canvas = window.canvas_controller
        assert window.screen_capture_widget.add_captured_frame(QPixmap(PICTURE))
        qtbot.waitUntil(lambda: canvas.image_source is not None
                        and bool(canvas.image_source.context.source_image_sha256), timeout=10000)
        yield window
    finally:
        # Edited settings that were not run make the panel ask how to save them.
        window.cv_panel_widget._params_dirty = False
        window.close()


def test_card_stands_on_the_side_that_has_room():
    area, size = QRect(0, 0, 1000, 800), QSize(260, 300)
    region = QRect(100, 200, 200, 150)
    side, rect = choose_place(region, area, size, 120)
    assert side == "right" and rect.height() == 300 and not rect.intersects(region)
    side, rect = choose_place(QRect(700, 200, 280, 150), area, size, 120)
    assert side == "left" and area.contains(rect)
    side, rect = choose_place(QRect(0, 0, 1000, 420), area, size, 120)
    assert side == "below" and area.contains(rect)
    assert choose_place(QRect(20, 20, 960, 760), area, size, 120) is None
    # The minimap leaves only the lower part of the strip above the region.
    side, rect = choose_place(QRect(120, 480, 130, 140), QRect(0, 0, 400, 626), QSize(260, 400), 120,
                              QRect(200, 8, 180, 120))
    assert side == "above" and rect.top() == 128 and rect.bottom() == 479


def test_settings_are_shown_and_edited_at_their_region(qtbot, monkeypatch, tmp_path):
    chain = ("preprocess_grayscale", "canny")
    with selector_with_picture(qtbot, monkeypatch, tmp_path) as window:
        canvas, panel = window.canvas_controller, window.cv_panel_widget
        on_canvas = window.canvas_cv_settings
        pane = window.canvas_workspace.active_pane()
        pane.canvas_view.set_scale_factor(0.5)  # the whole picture fits the test window
        router = AgentActionRouter(
            registry=build_default_action_registry(), adapters={"cv": CVAgentAdapter(panel)})
        linear = panel.pipeline_editor.linear_editor
        graph = panel.pipeline_editor.graph_host
        reported = []
        on_canvas.field_edited.connect(reported.append)

        regions = {}
        for mode, bounds in ((UI_MODE_SINGLE_METHOD, (60, 60, 200, 200)),
                             (UI_MODE_PIPELINE_LINEAR, (330, 180, 470, 330)),
                             (UI_MODE_PIPELINE_GRAPH, (430, 480, 560, 620))):
            regions[mode] = add_region(window, mode, bounds)
            set_up(window, qtbot, regions[mode], mode, steps=chain)
        assert on_canvas.card is None

        def menu_action(name):
            menu = QMenu()
            add_open_cv_binding_action(menu, window, regions[UI_MODE_SINGLE_METHOD])
            return menu, next((a for a in menu.actions() if a.objectName() == name), None)

        menu, toggle = menu_action("cvSettingsOnCanvas")
        assert menu_action("openDeferredCVInPanel")[1] is not None and not toggle.isChecked()
        toggle.trigger()
        assert window.settings_manager.get_setting(SHOWN_SETTING_KEY, False) is True
        assert menu_action("showDeferredCVOnCanvas")[1] is not None

        def value(mode, step_id):
            if mode == UI_MODE_SINGLE_METHOD:
                return panel.method_params_editor.get_params()["threshold1"]
            steps = linear.get_spec().steps if mode == UI_MODE_PIPELINE_LINEAR else graph.get_graph_spec().nodes
            return next(step for step in steps if step.id == step_id).params["threshold1"]

        def agent_request(mode, step_id, threshold):
            if mode == UI_MODE_SINGLE_METHOD:
                return "cv.apply_param_patch", {"patch": {"threshold1": threshold}}
            if mode == UI_MODE_PIPELINE_LINEAR:
                return "cv.patch_pipeline_spec", {"operations": [
                    {"op": "update_step", "step_id": step_id, "params": {"threshold1": threshold}}]}
            return "cv.patch_graph_spec", {"operations": [
                {"op": "update_node", "node_id": step_id, "params": {"threshold1": threshold}}]}

        for mode, element_id in regions.items():
            canvas.select_element_on_canvas(element_id)
            for bar in (pane.scroll_area.horizontalScrollBar(), pane.scroll_area.verticalScrollBar()):
                bar.setValue(0)
            qtbot.waitUntil(lambda: on_canvas.card is not None and on_canvas.card.isVisible()
                            and on_canvas._element_id == element_id, timeout=10000)
            region = element_region(window, pane, element_id)
            assert not on_canvas.card.geometry().intersects(region), mode
            step_id = next(step.id for step in on_canvas.settings.steps()
                           if any(param.name == "threshold1" for param in step.params))
            reported.clear()

            on_canvas.card.value_edited.emit(step_id, "threshold1", 33, False)
            qtbot.waitUntil(lambda: bool(reported), timeout=5000)
            assert value(mode, step_id) == 33
            assert (reported[-1].edit.after, reported[-1].edit.author) == (33, PERSON)
            reported.clear()

            kind, payload = agent_request(mode, step_id, 61)
            _preview, result = _call(router, kind, payload, confirmed=True)
            assert result.status is ActionStatus.APPLIED, result.message
            qtbot.waitUntil(lambda: bool(reported), timeout=5000)
            edit = reported[-1]
            assert value(mode, step_id) == 61
            assert (edit.edit.before, edit.edit.after, edit.edit.author) == (33, 61, AGENT)
            assert on_canvas.card.geometry().contains(edit.rect.center())

        # The card goes with its region.
        pane.canvas_view.set_scale_factor(0.4)
        qtbot.waitUntil(lambda: element_region(window, pane, element_id).size() != region.size()
                        and not on_canvas.card.geometry().intersects(
                            element_region(window, pane, element_id)), timeout=5000)
        menu, toggle = menu_action("cvSettingsOnCanvas")
        toggle.trigger()
        assert not on_canvas.card.isVisible()


def _two_regions(window, qtbot):
    """A is set up with Edges, B with Contours; no latest run is left to restore from."""
    first = add_region(window, "A", (60, 60, 200, 200))
    set_up(window, qtbot, first, UI_MODE_SINGLE_METHOD, method="Edges")
    second = add_region(window, "B", (330, 180, 470, 330))
    set_up(window, qtbot, second, UI_MODE_SINGLE_METHOD, method="Contours")
    return first, second


def _click(window, qtbot, element_id):
    panel = window.cv_panel_widget
    for identity in window.canvas_controller.elements_map:
        panel.discard_element_history(identity)
    window.canvas_controller.set_selection_subject(SelectionSubject.element(element_id))
    qtbot.waitUntil(lambda: panel.active_cv_roi_element_id() == element_id, timeout=5000)
    qtbot.wait(100)
    return get_current_algo_mode_key(panel)


def _saved_method(window, element_id):
    return window.canvas_controller.elements_map[element_id].properties["cv_compute_binding"]["mode"]


def test_region_with_an_outdated_image_digest_shows_and_keeps_its_own_processing(
    qtbot, monkeypatch, tmp_path
):
    with selector_with_picture(qtbot, monkeypatch, tmp_path) as window:
        window.canvas_cv_settings.set_shown(True)
        first, second = _two_regions(window, qtbot)
        canvas, owner = window.canvas_controller, window.deferred_cv_binding
        # What earlier saves left behind: the frame is right, the digest is of an old file.
        old = "0" * 63 + "1"
        element = copy(canvas.elements_map[first])
        element.properties = {**element.properties, "geometry_source_sha256": old,
                              "geometry_source_revision": old,
                              "geometry_source_ref": "context/base/base_screenshot.png"}
        element.geometry_v1 = replace(element.geometry_v1, source_revision=old)
        element.image_series = []
        canvas.update_element(element)

        assert _click(window, qtbot, second) == "Contours"
        assert _click(window, qtbot, first) == "Edges"
        assert window.canvas_cv_settings.settings.steps()[0].method_key == "Edges"
        assert owner.availability_for(first) == {"available": True, "reason": ""}
        window.cv_panel_widget.apply(force_save=True)
        assert _saved_method(window, first) == "Edges"
        assert _saved_method(window, second) == "Contours"


def test_processing_that_cannot_be_shown_is_replaced_only_by_the_person(qtbot, monkeypatch, tmp_path):
    with selector_with_picture(qtbot, monkeypatch, tmp_path) as window:
        window.canvas_cv_settings.set_shown(True)
        first, second = _two_regions(window, qtbot)
        canvas, panel = window.canvas_controller, window.cv_panel_widget
        element = copy(canvas.elements_map[first])
        element.properties = {**element.properties, "cv_compute_binding": {
            **element.properties["cv_compute_binding"], "cv_mode": "industrial"}}
        element.image_series = []
        canvas.update_element(element)
        said, answers = [], []
        monkeypatch.setattr(window, "update_status_bar", lambda text, *_args: said.append(text))
        monkeypatch.setattr(QMessageBox, "question", lambda *_args: answers.pop())

        assert _click(window, qtbot, second) == "Contours"
        _click(window, qtbot, first)
        assert said and not window.deferred_cv_binding.shows(first)
        card = window.canvas_cv_settings.card
        assert card is None or not card.isVisible()
        panel.apply(force_save=True, initiator="agent")  # nobody to ask
        assert _saved_method(window, first) == "Edges"
        qtbot.waitUntil(lambda: not panel.context_ports.jobs.is_running, timeout=20000)
        answers.append(QMessageBox.StandardButton.No)
        panel.apply(force_save=True)
        assert _saved_method(window, first) == "Edges" and not answers
        qtbot.waitUntil(lambda: not panel.context_ports.jobs.is_running, timeout=20000)
        answers.append(QMessageBox.StandardButton.Yes)
        panel.apply(force_save=True)
        assert _saved_method(window, first) == "Contours" and not answers
