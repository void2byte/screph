"""What an agent reads about the open Selector: project, tab, frame and selection as objects."""

from dataclasses import replace
from time import perf_counter

import pytest
from PySide6.QtGui import QColor, QImage, QPixmap

from ai_agent import AgentContextSnapshot, AIAgentRuntime
from ai_agent.chat.contracts import AgentChatRequest
from ai_agent.history import AgentHistoryStore
from screen_selector.cv.timeline.selection.models import (
    TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot,
)
from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_PIPELINE_LINEAR
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.application.element_commands import ElementCommandService
from screen_selector.selector.application.workspace_view import workspace_view
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.selection_subject import SelectionSubject
from tests.test_ai_agent_chat_session_runtime import _FakeSettingsManager
from tests.test_ai_agent_element_commands import commands  # noqa: F401 - shared real owner fixture
from tests.test_image_edit_agent import _window


def _frame(canvas, index):
    return ScreenElement(index, 2 * index, index + 20, 2 * index + 10, name=f"Button {index}", properties={
        **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token()})


def _ids(rows):
    return [row["id"] for row in rows]


def test_the_agent_sees_what_the_person_has_open_and_selected(qtbot, monkeypatch, tmp_path):
    window = _window(qtbot, monkeypatch, tmp_path)
    canvas, capture, panel = window.canvas_controller, window.screen_capture_widget, window.cv_panel_widget
    try:
        assert workspace_view(window)["shown_frame"] is None
        for shade in (40, 120, 200):
            shot = QImage(640, 360, QImage.Format.Format_RGB32)
            shot.fill(QColor(shade, 0, 0))
            assert capture.add_captured_frame(QPixmap.fromImage(shot))
        qtbot.waitUntil(lambda: (workspace_view(window)["shown_frame"] or {}).get("frame_index") == 2, timeout=20000)
        ids = []
        for index in range(60):
            element = _frame(canvas, index)
            element.description_human = f"Purpose {index}"
            canvas.create_element(element)
            ids.append(element.id)

        runtime = AIAgentRuntime(settings_manager=_FakeSettingsManager({"ai_agent.enabled": True}), history_store=(
            AgentHistoryStore(history_path=tmp_path / "history.jsonl", mirror_project_history=False)))
        runtime.attach("selector_main_window", window)
        runtime.attach("selector_canvas", canvas)
        context = AgentContextSnapshot(source="selector", competence="canvas")
        session = runtime.create_tool_session(AgentChatRequest(
            "turn-1", "session-1", "Посмотри, что я выделил", invocation_context={"surface": "selector"}), context)
        rows = {row["id"]: row for row in ElementCommandService(canvas).inspect_objects({})["objects"]}

        def view():
            payload = session.invoke("workspace.view", {}).payload
            assert payload["status"] == "applied", payload
            assert payload["output"] == workspace_view(window)
            return payload["output"]

        for count in (1, 5, 30):
            canvas.set_selection_set(element_ids=ids[:count])
            seen = view()["selection"]
            assert seen["total_count"] == count and _ids(seen["objects"]) == ids[:count]
            assert "other_ids" not in seen
        assert seen["objects"][4] == rows[ids[4]]
        assert {name: seen["objects"][4][name] for name in ("key", "name", "description")} == {
            "key": canvas.elements_cache[ids[4]].uuid_val, "name": "Button 4", "description": "Purpose 4"}
        shown = view()["shown_frame"]
        assert (shown["width"], shown["height"], shown["frame_index"]) == (640, 360, 2)
        assert seen["objects"][4]["placed_frame"] == {
            name: shown[name] for name in ("frame_ref", "clip_id", "frame_index")}
        clip, = capture.controller.model.frame_manager.iter_placement_clips()
        assert shown["frame_count"] == clip["frame_count"] == 3 and shown["clip_id"] == clip["clip_id"]
        canvas.set_selection_set(element_ids=ids)
        seen = view()["selection"]
        assert seen["total_count"] == 60 and _ids(seen["objects"]) == ids[:50]
        assert seen["other_ids"] == {"element": ids[50:]}

        # The person goes on working: other reads of this turn stop, the view follows.
        drawn = _frame(canvas, 100)
        canvas.create_element(drawn)
        canvas.clear_selection_set()
        canvas.set_selection_subject(SelectionSubject.element(drawn.id))  # one click
        assert session.invoke("canvas.inspect_objects", {}).payload["error_code"] == "agent.canvas.turn_stale"
        seen = view()
        assert _ids(seen["selection"]["objects"]) == [drawn.id] and seen["selection"]["total_count"] == 1
        assert seen["active_object"] == seen["selection"]["objects"][0]
        assert seen["project"] == {"path": "", "id": canvas.data_manager.current_project_id, "name": "",
                                   "unsaved": True}

        # An unfinished edit stays unfinished.
        canvas.set_selection_set(element_ids=ids[:5])
        assert canvas.begin_geometry_edit(drawn.id)
        editing = canvas._geometry_edit_manager.session
        assert editing is not None
        assert _ids(view()["selection"]["objects"]) == ids[:5]
        assert canvas._geometry_edit_manager.session is editing
        assert canvas.selection_subject == SelectionSubject.element(drawn.id)
        assert canvas.finalize_pending_geometry_edit(trigger="test_cleanup")

        relation = canvas._relation_service().establish_hierarchy(ids[0], ids[1])
        canvas.clear_selection_set()
        canvas.set_selection_subject(SelectionSubject.edge(relation.id))
        seen = view()
        assert [(row["object_kind"], row["id"]) for row in seen["selection"]["objects"]] == [("edge", relation.id)]
        canvas.set_selection_subject(SelectionSubject.none())
        seen = view()
        assert seen["selection"] == {"total_count": 0, "objects": []} and seen["active_object"] is None

        chosen = TimelineIntervalSelection(TimelineInterval(0, 1), selection_id="chosen")
        capture.apply_timeline_selection_snapshot(TimelineSelectionSnapshot((chosen,), chosen))
        window.capture_dock.show()
        window.capture_tabs.setCurrentWidget(window.cv_panel_scroll)
        panel.mode_box.setCurrentIndex(panel.mode_box.findData(UI_MODE_PIPELINE_LINEAR, MODE_KEY_ROLE))
        editor = panel.pipeline_linear_editor
        editor.import_spec(PipelineSpec(steps=[
            StepSpec("blur", "preprocess_gaussian_blur", params={"kernel": 5}), StepSpec("edges", "canny"),
        ]))
        editor.steps_list.setCurrentRow(1)
        seen = view()
        assert seen["timeline_ranges"] == [{"start_frame": 0, "end_frame": 1}]
        assert seen["window"]["tab"] == {"key": "processing", "title": "Компьютерное зрение"}
        assert seen["window"]["side_panel"]["title"]
        assert seen["processing_node"]["id"] == "edges" and seen["processing_node"]["title"]
        for key, name in (("capture", "screen_capture_widget"), ("sequences", "sequence_workspace_tab_page"),
                          ("features", "feature_assets_review_widget"), ("image", "image_analysis_widget")):
            window.capture_tabs.setCurrentWidget(getattr(window, name))
            assert workspace_view(window)["window"]["tab"]["key"] == key
        window.capture_dock.hide()
        hidden = view()
        assert hidden["window"]["tab"] is None
        assert hidden["processing_node"] == seen["processing_node"]

        # Thousands of objects: nothing but the selection is restated.
        for index in range(5000):
            canvas.graph_manager.add_element(_frame(canvas, index % 100))
        canvas.set_selection_set(element_ids=ids[:30])
        monkeypatch.setattr(ElementCommandService, "_revision", lambda *_args, **_kwargs: pytest.fail("restated"))
        times = []
        for _ in range(5):
            started = perf_counter()
            assert view()["selection"]["total_count"] == 30
            times.append(perf_counter() - started)
        print(f"workspace.view with {len(canvas.elements_cache)} objects: {min(times) * 1000:.1f} ms")
        assert min(times) < 0.1

        window._closing_for_update = True
        window.close()
        assert view() == {"window": None}
    finally:
        window._closing_for_update = True
        window.close()


@pytest.mark.parametrize("competence", ["canvas", "cv", "capture", "agent"])
def test_the_view_is_at_hand_in_every_task(commands, competence):  # noqa: F811
    session = commands.runtime.create_tool_session(
        commands.request, replace(commands.context, competence=competence))

    def names():
        return {tool["name"] for tool in session.catalog}

    assert "workspace.view" in names()
    assert session.invoke("workspace.view", {}).payload["output"] == {"window": None}
    session.invoke("agent.use_competence", {"competence": "canvas"})
    assert {"workspace.view", "canvas.query_elements"} <= names() and "workspace.list" not in names()
