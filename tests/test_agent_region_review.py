"""A frame of an agent waits until a person has looked at it, and the mark lies in the project."""

import copy
from types import SimpleNamespace

from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter

from ai_agent.contracts import ActionStatus
from screen_selector.selector.application.agent_region_review import (
    CREATED, GEOMETRY, PROCESSING, TEXT, awaits_review, change_author, changed_parts, confirm_regions, note_changes,
    set_review_state, waiting_regions)
from screen_selector.selector.application.change_author import (
    PROGRAM, AuthorKind, ChangeAuthor, changing_as, screph_agent)
from screen_selector.selector.application.timeline_markup_snapshot import markup_boxes_by_frame_ref
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.persistence.serializers import screen_element_from_dict, screen_element_to_dict
from screen_selector.selector.ui.authoring.frames.geometry import nudge
from screen_selector.selector.ui.canvas.rendering.element_renderer_view import ElementRendererView
from screen_selector.cv.timeline.thumbnail_markup import paint_thumbnail_markup
from ui_common.agent_glow import agent_ink
from tests.test_ai_agent_canvas_geometry import geometry, preview_apply, ref, request  # noqa: F401
from tests.test_ai_agent_region_proposals import _prepare, commands, frame_owner  # noqa: F401


def created(commands):
    _frame, session, action = _prepare(commands)
    result = commands.runtime.apply_action(action)
    assert result.status == ActionStatus.APPLIED, result
    session.cancel()
    return result.output_payload["created_ids"]


def waits(commands):
    return {region.id for region in waiting_regions(
        commands.canvas.elements_cache, None, commands.canvas.features_cache)}


def test_new_frames_of_an_agent_wait_and_a_confirmation_is_one_step_back(commands, frame_owner):  # noqa: F811
    canvas, ids = commands.canvas, created(commands)
    assert waits(commands) == set(ids)  # and not the frames of the person
    first = canvas.elements_cache[ids[0]]
    assert changed_parts(first) == (CREATED,) and change_author(first) == screph_agent().name
    assert confirm_regions(canvas, [("element", key) for key in ids[:2]]) and waits(commands) == {ids[2]}
    saved = screen_element_from_dict(screen_element_to_dict(canvas.elements_cache[ids[0]]))
    assert saved.properties["agent_region"]["review_state"] == "approved" and not awaits_review(saved)
    assert not confirm_regions(canvas, [("element", key) for key in ids[:2]]) and commands.history.stack.count() == 2
    assert commands.history.undo().ok and waits(commands) == set(ids)
    assert commands.history.redo().ok and waits(commands) == {ids[2]}


def test_a_frame_corrected_by_hand_is_reviewed_in_the_same_step(commands, frame_owner):  # noqa: F811
    canvas, (first, *others) = commands.canvas, created(commands)
    left = canvas.elements_cache[first].x1
    nudge(canvas, (SelectionSubject.element(first),), 1, 0)
    assert canvas.elements_cache[first].x1 == left + 1 and waits(commands) == set(others)
    assert commands.history.stack.count() == 2
    assert commands.history.undo().ok
    assert canvas.elements_cache[first].x1 == left and waits(commands) == {first, *others}


def test_a_frame_changed_again_by_the_agent_waits_again(commands, geometry):  # noqa: F811
    item = commands.canvas.elements_cache["1"]
    item.properties["agent_region"] = {"review_state": "approved"}
    with changing_as(screph_agent()):
        preview_apply(geometry, request(commands, "canvas.move_objects", targets=[ref("element", "1")], dx=2, dy=3))
    assert waits(commands) == {"1"} and changed_parts(commands.canvas.elements_cache["1"]) == (GEOMETRY,)
    assert commands.history.undo().ok and waits(commands) == set()


def test_what_an_agent_changes_waits_and_an_old_project_does_not(commands, geometry):  # noqa: F811
    canvas, gateway = commands.canvas, commands.canvas._project_mutation_gateway()
    frame, feature = canvas.elements_cache["2"], canvas.features_cache["feat_1"]

    def edit_frame(**properties):
        gateway.run_element_mutation(["2"], lambda: frame.properties.update(properties), label="Processing")

    recipe = {"mode": "clahe", "ui_mode": "single_method", "params": {"clip": 2}}
    edit_frame(cv_compute_binding=recipe)
    nudge(canvas, (SelectionSubject.feature("feat_1"),), 1, 0)
    assert waits(commands) == set()  # the person has done it, and nothing has waited
    with changing_as(ChangeAuthor(AuthorKind.AGENT, "Claude Code")):
        edit_frame(cv_compute_binding={**recipe, "last_run": "r2"})  # a result is not the way to it
        assert waits(commands) == set()
        edit_frame(cv_compute_binding={**recipe, "params": {"clip": 3}})
        assert waits(commands) == {"2"} and changed_parts(frame) == (PROCESSING,)
        gateway.run_feature_mutation("feat_1", lambda: setattr(feature, "name", "Named"), label="Name")
        gateway.run_element_mutation(["2"], lambda: setattr(frame, "name", "Button"), label="Name")
    assert waits(commands) == {"2", "feat_1"} and changed_parts(feature) == (TEXT,)
    assert changed_parts(frame) == (PROCESSING, TEXT) and change_author(frame) == "Claude Code"
    nudge(canvas, (SelectionSubject.element("2"),), 1, 0)  # the person has seen the frame, not its processing
    assert changed_parts(frame) == (PROCESSING,)
    with changing_as(PROGRAM):
        edit_frame(cv_compute_binding={**recipe, "params": {"clip": 4}})
    assert changed_parts(frame) == (PROCESSING,)
    edit_frame(cv_compute_binding={**recipe, "params": {"clip": 5}})
    assert waits(commands) == {"feat_1"}
    assert confirm_regions(canvas, [("feature", "feat_1")]) and waits(commands) == set()
    assert "agent_change" not in feature.properties
    while commands.history.stack.canUndo():
        assert commands.history.undo().ok
    assert waits(commands) == set() and frame.name != "Button"


def test_a_feature_which_has_only_followed_its_frame_does_not_wait(commands, geometry):  # noqa: F811
    canvas = commands.canvas
    feature = canvas.features_cache["feat_1"]
    feature.owner_element_id = "1"
    before = {key: copy.deepcopy(item) for key, item in (("1", canvas.elements_cache["1"]), ("feat_1", feature))}
    canvas.elements_cache["1"].x1 += 1
    feature.geometry.bbox["x"] += 1
    agent = screph_agent()
    moved = note_changes(agent, "element", {"1": before["1"]}, {"1": canvas.elements_cache["1"]})
    assert moved == {"1"}
    note_changes(agent, "feature", {"feat_1": before["feat_1"]}, {"feat_1": feature}, moved_along=moved)
    assert waits(commands) == {"1"}


def test_a_change_of_the_whole_project_marks_only_what_differs(commands, geometry):  # noqa: F811
    canvas = commands.canvas
    with changing_as(screph_agent()) as work:
        canvas._project_mutation_gateway().run(
            lambda: setattr(canvas.elements_cache["1"], "description_human", "Entrance"), label="Describe")
    assert waits(commands) == {"1"}
    assert [(subject.kind, subject.subject_id) for subject in work.subjects] == [("element", "1")]
    assert commands.history.undo().ok and waits(commands) == set()
    assert commands.history.redo().ok and waits(commands) == {"1"}


def element(state, frame, x, score=None):
    key = "agent_region" if score is None else "cv_result_region"
    return SimpleNamespace(x1=x, y1=0, ocr_confidence=score or 0., properties={
        key: {"review_state": state}, "geometry_source_frame_ref": frame})


def test_the_queue_goes_by_pictures_and_begins_with_the_least_certain():
    mapping = SimpleNamespace(project_source_ref=lambda ref: (
        SimpleNamespace(timeline_frame_index=9 - ref.source_frame_ordinal),))
    elements = {"late": element("candidate", "a@1:1", 5), "sure": element("candidate", "a@1:4", 1, .9),
                "doubt": element("candidate", "a@1:4", 7, .3), "seen": element("approved", "a@1:4", 0),
                "loose": element("candidate", "", 0)}
    assert [region.id for region in waiting_regions(elements, mapping)] == ["doubt", "sure", "late", "loose"]


def test_the_mark_is_seen_on_the_canvas_and_in_the_strip(commands, frame_owner):  # noqa: F811
    canvas, ids = commands.canvas, created(commands)
    item = canvas.elements_cache[ids[1]]

    def marked(image):
        return any(image.pixelColor(x, y).name() == agent_ink().name()
                   for x in range(image.width()) for y in range(image.height()))

    def drawn():
        image = QImage(80, 80, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        painter = QPainter(image)
        painter.translate(20, 20)
        renderer.draw_elements(painter, {item.id: item}, exposed_rect=QRectF(-20, -20, 80, 80))
        painter.end()
        return image

    renderer = ElementRendererView()
    assert marked(drawn())
    token = "asset@rev:0"
    item.properties["geometry_source_frame_ref"] = token
    boxes = markup_boxes_by_frame_ref({item.id: item}, {})[token]
    assert [box[0] for box in boxes] == ["element", "unreviewed"]
    blank = QImage(60, 40, QImage.Format.Format_RGB32)
    blank.fill(0)
    assert marked(paint_thumbnail_markup(blank, boxes, blank.size()))
    set_review_state((item,), "approved")
    assert not marked(drawn())
    assert [box[0] for box in markup_boxes_by_frame_ref({item.id: item}, {})[token]] == ["element"]
