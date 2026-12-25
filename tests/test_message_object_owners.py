"""What the Selector tells an agent of the objects a person shows, on a real window."""

from collections import Counter
from dataclasses import fields, replace
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from jsonschema import Draft202012Validator
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QContextMenuEvent, QImage, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QPushButton, QScrollArea, QToolButton
import pytest

from ai_agent.action_registry import build_default_action_registry
from feedback.authoring_policy import authoring_identity
from feedback.domain_policy import validate_domain_metadata
from runtime.qt_jobs import JobStatus
from screen_selector.cv.context_feedback.objects import run_target
from screen_selector.cv.panel.constants import MODE_KEY_ROLE, UI_MODE_PIPELINE_GRAPH, UI_MODE_PIPELINE_LINEAR
from screen_selector.cv.pipeline.models import PipelineSpec, StepSpec
from screen_selector.cv.pipeline.result_identity import ResultPublication, project_binding
from screen_selector.cv.pipeline.ui import editor_auto_tune
from screen_selector.cv.pipeline.ui.editor_auto_tune import open_steps_context_menu
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.application.canvas_object_inventory import capture_manager, frame_places
from screen_selector.selector.application.element_commands import ElementCommandService
from screen_selector.selector.domain.canvas_image_history import DEFAULT_DWELL_SECONDS, image_display_key
from screen_selector.selector.domain.features import (
    FeatureGeometry, FeatureKind, FeatureMatch, FeaturePoint, ImagePrimitiveFeature)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.markup_groups import MarkupGroup, MarkupGroupMember
from screen_selector.selector.domain.models import EdgeEndpoint, EdgeType, ImageAnnotationEntry, ScreenElement
from screen_selector.selector.domain.selection_area import mark_as_selection_area
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.integrations.context_feedback import objects as selector_objects
from screen_selector.selector.ui.authoring.frames.contour import edit_vertex
from screen_selector.selector.ui.canvas.adapters.source_navigation import ObjectSourceNavigation
from screen_selector.selector.ui.canvas.interaction.events import _show_canvas_tool_palette
from screen_selector.selector.ui.info_panel.views.image_series_widget import _OutputTile, _RunCard
from tests.test_cv_apply_recipe_transport import _capture_graph_request
from ui_common import agent_ui_hooks
from ui_common.context_picker.composite import CompositeProvider
from ui_common.context_picker.contracts import TargetRef
from ui_common.context_picker.objects import message_object, object_address, object_owners

_APP = QApplication.instance() or QApplication([])
SCHEMAS = {spec.kind: spec.input_schema for spec in build_default_action_registry().specs()}


def until(condition, seconds=120):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "timed out"
        _APP.processEvents()
        time.sleep(0.005)


def without_agents(name):
    """The window without the agent's interface, which needs the whole ``ai_agent`` package."""
    if name == "install_agents_button":
        return QPushButton
    return lambda *_args, **_values: None


def new_window(folder, patch):
    from screen_selector.selector.main_window import MainWindow
    from settings_modules.settings_manager import SettingsManager

    patch.setattr(agent_ui_hooks, "_hooks", agent_ui_hooks.AgentUiHooks(
        **{field.name: without_agents(field.name) for field in fields(agent_ui_hooks.AgentUiHooks)}))
    patch.setitem(sys.modules, "learning_workspace.model_training_agent",
                  SimpleNamespace(ModelTrainingAgentLauncher=QToolButton))
    patch.setenv("SCREPH_CONFIG_DIR", str(folder / "config"))
    patch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    settings = SettingsManager(str(folder / "settings.json"))
    patch.setattr(SettingsManager, "_instance", settings)
    window = MainWindow(settings_manager=settings, auto_save_base_dir=str(folder / "autosave"),
                        default_save_dir=str(folder / "projects"),
                        voice_session_runtime=SimpleNamespace(is_enabled=lambda: True),
                        learning_workspace_root=folder / "learning")
    if window.frame_service.startup_pending:
        window.frame_service.complete_startup(restore_ok=True)
    return window


@pytest.fixture(scope="module")
def window(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        window = new_window(tmp_path_factory.mktemp("window"), patch)
        prepare(window)
        yield window


def prepare(window):
    """Two recorded frames, the second on Canvas."""
    window.resize(1200, 800)
    window.show()  # off-screen platform
    for shade in (40, 200):
        shot = QImage(640, 360, QImage.Format.Format_RGB32)
        shot.fill(QColor(shade, 90, 90))
        assert window.screen_capture_widget.add_captured_frame(QPixmap.fromImage(shot))
    canvas = window.canvas_controller
    canvas._object_source_navigation = ObjectSourceNavigation(canvas)
    canvas._object_source_navigation.timer.setInterval(120_000)  # a busy machine loads a frame slowly
    until(lambda: shown_index(window) == 1)


def shown_index(window):
    """The timeline frame Canvas shows, once its pixels are identified."""
    source = window.canvas_controller.image_source
    if source is None or not source.frame_ref or not source.context.source_image_sha256:
        return None
    return frame_places(window.canvas_controller, [source.frame_ref])[source.frame_ref]["frame_index"]


def show_frame(window, index):
    capture = window.screen_capture_widget
    if capture.get_current_frame_number() == index:
        capture.show_current_frame()  # another image may cover it
    else:
        capture.go_to_frame(index)
    until(lambda: shown_index(window) == index)


def frame(canvas, bounds, name="", **values):
    item = ScreenElement(*bounds, name=name, properties={
        **source_properties(canvas), "geometry_source_revision": canvas.geometry_source_revision_token()}, **values)
    canvas.create_element(item)
    return item


@pytest.fixture
def stage(window):
    """An area with two frames, a feature, a relation and a group on the second recorded frame."""
    canvas = window.canvas_controller
    show_frame(window, 1)
    area = frame(canvas, (50, 40, 250, 200), "Меню")
    mark_as_selection_area(area)
    entry = frame(canvas, (60, 50, 100, 80), "Вход", description_human="Открывает вход")
    leave = frame(canvas, (120, 60, 180, 90), "Выход")
    relations = canvas._relation_service()
    for child in (entry, leave):
        assert relations.establish_hierarchy(area.id, child.id) is not None
    link = relations.create_edge(EdgeEndpoint("element", entry.id), EdgeEndpoint("element", leave.id),
                                 edge_type=EdgeType.ASSOCIATION)
    token = canvas.geometry_source_revision_token()
    mark = ImagePrimitiveFeature(
        kind=FeatureKind.REGION, name="Значок", owner_element_id=entry.id, target_point=FeaturePoint(75, 60),
        geometry=FeatureGeometry(type="rect", bbox={"x": 70, "y": 55, "w": 20, "h": 10}, source_revision=token),
        summary={"area_px": 200, "dominant_hex": "#285a5a", "crop_path": "C:/private/crop.png"},
        properties={**source_properties(canvas), "geometry_source_revision": token})
    canvas.features_map[mark.id] = mark
    group = MarkupGroup(id=uuid4().hex, name="Кнопки", members=tuple(
        MarkupGroupMember("element", item.id) for item in (entry, leave)))
    canvas.add_group(group)
    yield SimpleNamespace(window=window, canvas=canvas, area=area, entry=entry, leave=leave, link=link,
                          mark=mark, group=group)
    canvas.clear_selection_set()
    canvas.set_selection_subject(SelectionSubject.none())


def named(kind, identity):
    target = object_owners().find({"object_kind": kind, "id": identity})
    assert target is not None, (kind, identity)
    return target


def facts_of(*targets):
    rows = object_owners().read(targets)
    assert [state for state, _facts in rows] == ["same"] * len(targets)
    return [facts for _state, facts in rows]


def sent(*targets):
    return [{"number": number, **message_object(target, facts)}
            for number, (target, facts) in enumerate(zip(targets, facts_of(*targets)), 1)]


def picker(window):
    return window.findChild(CompositeProvider)


def chosen(window, reference):
    """The address which a message gets for an object named by a menu. Support does not know these kinds."""
    observation = picker(window).named_target(reference, "selector:test").snapshot()
    with pytest.raises(ValueError):
        validate_domain_metadata(observation.to_dict(), json.loads(observation.properties_json))
    return observation.target


def pick(window, x, y):
    view = window.canvas_controller.view
    place, area = view.coordinate_mapper().canvas_to_widget(QPointF(x, y)).toPoint(), view
    while not isinstance(area, QScrollArea):
        area = area.parentWidget()
    area.ensureVisible(place.x(), place.y())  # a person points only at what is seen
    point = view.mapToGlobal(place)
    return picker(window).targets_at(point, "selector:test", view)


def test_each_kind_brings_a_name_facts_and_a_call_of_the_catalog(stage):
    canvas = stage.canvas
    targets = [named("element", stage.entry.id), named("element", stage.area.uuid_val), named("feature", stage.mark.id),
               named("edge", stage.link.id), named("group", stage.group.id)]
    entry, area, mark, link, group = answers = facts_of(*targets)
    assert [(item.kind, item.label) for item in answers] == [
        ("frame", "Рамка «Вход»"), ("area", "Область «Меню»"), ("feature", "Признак «Значок»"),
        ("relation", "Связь «Вход» → «Выход»"), ("group", "Группа «Кнопки»")]

    # The same words and the same coordinates as in canvas.inspect_objects.
    service = ElementCommandService(canvas)
    rows = {row["id"]: row for kind in ("element", "feature", "edge")
            for row in service.inspect_objects({"object_kind": kind})["objects"]}
    for item, row in ((entry, rows[stage.entry.id]), (area, rows[stage.area.id]), (mark, rows[stage.mark.id])):
        assert item.facts["geometry"] == {name: row["geometry"][name] for name in ("type", "bbox", "coordinate_space")}
        assert {name: item.facts[name] for name in ("id", "key", "name", "description", "placed_frame")} == {
            name: row[name] for name in ("id", "key", "name", "description", "placed_frame")}
    assert entry.facts["description"] == "Открывает вход" and entry.facts["parent_id"] == stage.area.id
    assert entry.facts["placed_frame"]["frame_index"] == 1
    assert area.facts["nested_count"] == 2 and set(area.facts["nested_ids"]) == {stage.entry.id, stage.leave.id}
    assert "nested_ids" not in entry.facts
    assert mark.facts["summary"] == {"area_px": 200, "dominant_hex": "#285a5a"}
    assert (mark.facts["feature_kind"], mark.facts["owner_element_id"]) == ("region", stage.entry.id)
    assert (link.facts["edge_type"], link.facts["source"]) == ("association", {"kind": "element", "id": stage.entry.id})
    assert group.facts["members"] == [{"object_kind": "element", "id": stage.entry.id},
                                      {"object_kind": "element", "id": stage.leave.id}]
    for item in answers:
        assert not {"visible", "locked"} & set(item.facts) and "private" not in json.dumps(item.facts)
        Draft202012Validator(SCHEMAS[item.call["action"]]).validate(item.call["arguments"])
    assert entry.call == {"action": "canvas.query_elements", "arguments": {"element_ids": [stage.entry.id]}}
    # Of these the catalog has only a list: the agent is told not to take its first row.
    assert all("note" in item.call for item in (mark, link)) and "note" not in entry.call
    found = service.query(group.call["arguments"])["elements"]
    assert {row["id"] for row in found} == {stage.entry.id, stage.leave.id}


def test_a_name_never_breaks_the_reference_in_the_text(stage):
    odd = frame(stage.canvas, (5, 5, 25, 25), "Поле [1]\nимени " + "д" * 400)
    (row,) = facts_of(named("element", odd.id))
    assert row.label.startswith("Рамка «Поле (1) имени дд") and len(row.label) < 100
    assert not set("[]\n") & set(row.label) and row.facts["name"] == odd.name
    odd.name = ""
    assert facts_of(named("element", odd.id))[0].label == f"Рамка {odd.id}"


def test_the_agent_learns_what_the_person_has_changed_since(stage):
    canvas = stage.canvas
    again = frame(canvas, (300, 40, 340, 60), "Поиск")
    objects = sent(named("element", stage.entry.id), named("element", again.id), named("element", stage.area.id))
    # Selecting, hiding and looking elsewhere are not changes of an object.
    canvas.set_selection_subject(SelectionSubject.element(stage.entry.id))
    canvas.hidden_element_ids.add(stage.entry.id)
    show_frame(stage.window, 0)
    try:
        assert [row["state"] for row in object_owners().resolve(objects)] == ["same"] * 3
    finally:
        canvas.hidden_element_ids.discard(stage.entry.id)
        show_frame(stage.window, 1)
    stage.entry.x2 += 7
    canvas.remove_element(again.id)
    same_name = frame(canvas, (300, 40, 340, 60), "Поиск")
    first, second, _area = object_owners().resolve(objects)
    assert (first["state"], first["changed"]) == ("changed", ["geometry"])
    assert first["facts"]["geometry"]["bbox"]["w"] == 47
    assert second["state"] == "deleted"  # not the new frame of that name
    assert named("element", same_name.id) != TargetRef.from_dict(second["target"])
    canvas.remove_group(stage.group.id)  # it holds its members
    canvas.remove_element(stage.leave.id)
    area = object_owners().resolve(objects)[2]
    assert (area["state"], area["changed"]) == ("changed", ["nested_count", "nested_ids"])


def test_an_outline_changes_even_inside_the_same_box(stage):
    canvas = stage.canvas
    corners = ((300, 200), (400, 200), (350, 250), (400, 300), (300, 300))
    item = frame(canvas, (300, 200, 400, 300), "Контур")
    item.geometry_v1 = replace(item.geometry_v1, kind="polygon", box=None, points=corners)
    stage.mark.geometry = FeatureGeometry(type="path", points=list(corners[:4]),
                                          source_revision=canvas.geometry_source_revision_token())
    objects = sent(named("element", item.id), named("feature", stage.mark.id))
    assert [row["facts"]["geometry"]["point_count"] for row in objects] == [5, 4]
    assert [row["state"] for row in object_owners().resolve(objects)] == ["same"] * 2
    for subject, controller in ((SelectionSubject.element(item.id), canvas.element_controller),
                                (SelectionSubject.feature(stage.mark.id), canvas.feature_controller)):
        canvas.set_selection_subject(subject)
        geometry = (item if subject.id == item.id else canvas.features_cache[subject.id].geometry).geometry_v1
        controller.active_vertex_index = geometry.points.index((350.0, 250.0))
        assert edit_vertex(canvas, subject, "move", dx=-20, dy=10)
    rows = object_owners().resolve(objects)
    assert [(row["state"], row["changed"][0]) for row in rows] == [("changed", "geometry")] * 2
    assert [row["facts"]["geometry"]["bbox"] for row in rows] == [row["facts"]["geometry"]["bbox"] for row in objects]


def test_an_object_of_another_project_is_not_looked_for_in_this_one(stage, monkeypatch):
    objects = sent(named("element", stage.entry.id))
    monkeypatch.setattr(stage.canvas.data_manager, "current_project_id", "another-project")
    assert object_owners().resolve(objects)[0]["state"] == "other_project"


def test_an_agents_reference_is_a_number_a_key_or_an_address(stage):
    owners = object_owners()
    target = named("element", stage.entry.id)
    assert owners.find({"object_kind": "element", "id": stage.entry.uuid_val}) == target
    assert owners.find({"address": object_address(target)}) == target
    for reference in ({"object_kind": "element", "id": "Вход"}, {"object_kind": "element"}, {"object_kind": "none", "id": "1"},
                      {"address": object_address(target)[:-4] + "zz//"}, {"address": 5}, {}):
        assert owners.find(reference) is None
    # The same object as the one picked with the mouse.
    assert target in [candidate.target for candidate in pick(stage.window, 90, 70)]


def test_a_hundred_frames_cost_one_pass_over_the_project(stage, monkeypatch):
    canvas = stage.canvas
    ids = [frame(canvas, (index, 210, index + 20, 230), f"Ячейка {index}").id for index in range(100)]
    targets = [named("element", identity) for identity in ids]
    passes = Counter()
    for name in ("object_numbers", "object_rows"):
        def counted(*args, _name=name, _call=getattr(selector_objects, name)):
            passes[_name] += 1
            return _call(*args)
        monkeypatch.setattr(selector_objects, name, counted)
    assert [item.facts["id"] for item in facts_of(*targets)] == ids
    assert passes == {"object_numbers": 1, "object_rows": 1}
    passes.clear()
    assert len({id(picture.image) for picture in object_owners().pictures(targets)}) == 1
    assert passes == {"object_numbers": 1}


def test_a_picture_is_the_image_the_person_looks_at(stage, monkeypatch):
    canvas = stage.canvas
    owners = object_owners()
    targets = [named("element", stage.entry.id), named("feature", stage.mark.id), named("edge", stage.link.id),
               named("group", stage.group.id)]
    entry, mark, link, group = owners.pictures(targets)
    assert entry.image.cacheKey() == canvas.image_source.image.cacheKey()  # the same pixels, not a copy
    assert (entry.bounds, mark.bounds) == ((60, 50, 40, 30), (70, 55, 20, 10))
    assert link.bounds == group.bounds == (60, 50, 120, 40)
    assert entry.frame == mark.frame == link.frame == group.frame == {"frame_ref": canvas.image_source.frame_ref}
    address = canvas.image_source.frame_ref
    show_frame(stage.window, 0)
    # Another frame is on Canvas now; the object keeps its own, while Capture has it in memory.
    kept = {1: QImage(entry.image)}
    monkeypatch.setattr(capture_manager(canvas), "get_timeline_preview_source", kept.get)
    (picture,) = owners.pictures(targets[:1])
    assert (picture.frame, picture.bounds) == ({"frame_ref": address}, (60, 50, 40, 30))
    assert picture.image.cacheKey() == entry.image.cacheKey()
    kept[1] = Path("frame.png")  # written to the disk: this thread does not read it
    assert owners.pictures(targets[:1]) == [None]
    nowhere = ScreenElement(1, 1, 9, 9, properties={
        "geometry_source_frame_ref": "gone@rev:0", "geometry_source_revision": "a" * 64})
    canvas.create_element(nowhere)
    assert owners.pictures([named("element", nowhere.id)]) == [None]


def test_an_empty_place_of_a_recorded_frame_is_the_frame_of_the_timeline(stage):
    window, canvas = stage.window, stage.canvas
    (candidate,) = pick(window, 500, 300)
    observation = candidate.snapshot()
    validate_domain_metadata(observation.to_dict(), json.loads(observation.properties_json))
    assert "Меню" not in json.dumps(observation.to_dict(), ensure_ascii=False)
    # Nothing is selected: the frame is what the person has in front of them.
    provider = next(item for item in picker(window)._providers if type(item).__name__ == "SelectorContextProvider")
    (current,) = provider.current_targets("selector:test")
    assert current.target == candidate.target
    capture = next(item for item in picker(window)._providers if type(item).__name__ == "CaptureContextProvider")
    (on_timeline,) = capture.current_targets("selector:test")
    assert object_address(on_timeline.target) == object_address(candidate.target)
    assert candidate.target.owner == "capture" and candidate.rect != on_timeline.rect
    (facts,) = facts_of(candidate.target)
    assert (facts.kind, facts.label, facts.facts["frame_index"]) == ("image", "Кадр 2", 1)
    assert facts.facts["frame_ref"] == canvas.image_source.frame_ref
    assert facts.call == {"action": "capture.read_frame", "arguments": {"frame_ref": canvas.image_source.frame_ref}}
    Draft202012Validator(SCHEMAS[facts.call["action"]]).validate(facts.call["arguments"])
    (picture,) = object_owners().pictures([candidate.target])
    assert picture.bounds is None and picture.image.cacheKey() == canvas.image_source.image.cacheKey()
    # An object under the cursor or a selection leaves no place for the frame.
    assert all(json.loads(item.target.key)[1] in ("element", "feature", "edge", "group")
               for item in pick(window, 90, 70))
    canvas.set_selection_subject(SelectionSubject.element(stage.entry.id))
    assert [json.loads(item.target.key)[1] for item in provider.current_targets("selector:test")] == ["element"]
    view = canvas.view
    outside = view.coordinate_mapper().canvas_to_widget(QPointF(2000, 2000)).toPoint()
    assert picker(window).targets_at(view.mapToGlobal(outside), "selector:test", view) == ()


def test_an_image_outside_the_timeline_is_for_the_agent_only(stage):
    window, canvas = stage.window, stage.canvas
    image = QImage(300, 200, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.darkGreen)
    source = CanvasImageSource.from_qimage(image, source_ref="C:/shots/menu.png")
    canvas.set_image_source(source)
    _APP.processEvents()
    try:
        (candidate,) = pick(window, 280, 180)
        observation = candidate.snapshot()
        assert observation.target.owner == "selector" and "shots" not in json.dumps(observation.to_dict())
        with pytest.raises(ValueError):
            validate_domain_metadata(observation.to_dict(), json.loads(observation.properties_json))
        (facts,) = facts_of(candidate.target)
        assert (facts.kind, facts.label) == ("image", "Изображение «menu.png»")
        assert facts.facts == {"image_ref": "C:/shots/menu.png", "width": 300, "height": 200}
        Draft202012Validator(SCHEMAS[facts.call["action"]]).validate(facts.call["arguments"])
        (picture,) = object_owners().pictures([candidate.target])
        assert picture.frame == {"image_key": image_display_key(source)}
        place = {"object_kind": "place", "image_key": image_display_key(source), "x": 10, "y": 20}
        spot = chosen(window, place)
        (facts,) = facts_of(spot)
        assert facts.label == "Место 10, 20 · Изображение «menu.png»"
        assert facts.facts == {"x": 10, "y": 20, "image_ref": "C:/shots/menu.png"}
        (picture,) = object_owners().pictures([spot])
        assert (picture.bounds, picture.image.cacheKey()) == ((10, 20, 1, 1), source.image.cacheKey())
        time.sleep(DEFAULT_DWELL_SECONDS)  # an image that only flashed by does not stay in the history of the pane
    finally:
        show_frame(window, 1)
    # It is no longer on Canvas, but this window can still show it.
    assert object_owners().read([candidate.target])[0][0] == "same"
    assert object_owners().reveal(candidate.target) == "same"
    assert image_display_key(canvas.image_source) == image_display_key(source)
    show_frame(window, 1)
    window.canvas_image_history._standalone.clear()
    assert [state for state, _facts in object_owners().read([candidate.target, spot])] == ["unavailable"] * 2
    with pytest.raises(ValueError):  # forgotten is not deleted, but there is nothing to show
        chosen(window, place)


def test_showing_an_object_goes_to_its_frame_and_changes_nothing(stage):
    window, canvas = stage.window, stage.canvas
    undo = window.project_undo_service

    def project():
        return (ElementCommandService(canvas).capture_turn_revision().markup_digest, undo.navigation_revision,
                undo.stack.count(), undo.is_clean, sorted(canvas.hidden_element_ids))

    before = project()
    for target, subject in ((named("element", stage.entry.id), SelectionSubject.element(stage.entry.id)),
                            (named("feature", stage.mark.id), SelectionSubject.feature(stage.mark.id)),
                            (named("edge", stage.link.id), SelectionSubject.edge(stage.link.id)),
                            (named("group", stage.group.id), SelectionSubject.element(stage.entry.id))):
        show_frame(window, 0)
        assert object_owners().reveal(target) == "same"
        until(lambda: shown_index(window) == 1 and canvas.selection_subject == subject)
        canvas.set_selection_subject(SelectionSubject.none())
    assert {item.id for item in canvas.selection_set} == {stage.entry.id, stage.leave.id}
    canvas.clear_selection_set()
    (candidate,) = pick(window, 500, 300)
    show_frame(window, 0)
    assert object_owners().reveal(candidate.target) == "same"
    until(lambda: shown_index(window) == 1)
    assert project() == before


def test_an_object_that_cannot_be_shown_now_says_why(stage):
    canvas = stage.canvas
    target = named("element", stage.entry.id)
    canvas.hidden_element_ids.add(stage.entry.id)
    try:
        with pytest.raises(ValueError):
            object_owners().reveal(target)
        assert stage.entry.id in canvas.hidden_element_ids and canvas.selection_subject.is_none
    finally:
        canvas.hidden_element_ids.discard(stage.entry.id)
    canvas.remove_group(stage.group.id)  # it holds its members
    canvas.remove_element(stage.entry.id)
    assert object_owners().reveal(target) == "deleted"


def test_only_the_visible_part_of_a_group_is_shown(stage):
    canvas = stage.canvas
    canvas.hidden_element_ids.add(stage.entry.id)
    try:
        assert object_owners().reveal(named("group", stage.group.id)) == "same"
        assert canvas.selection_subject == SelectionSubject.element(stage.leave.id)
        assert [item.id for item in canvas.selection_set] == [stage.leave.id]
    finally:
        canvas.hidden_element_ids.discard(stage.entry.id)


def test_nothing_is_selected_when_the_person_got_busy_while_the_frame_loaded(stage, monkeypatch):
    window, canvas, capture = stage.window, stage.canvas, stage.window.screen_capture_widget
    monkeypatch.setattr(window.selection_coordinator, "draft_activation_block_reason",
                        lambda: "" if capture.get_current_frame_number() == 0 else "CV is running")
    for target in (named("edge", stage.link.id), named("group", stage.group.id)):
        show_frame(window, 0)
        assert object_owners().reveal(target) == "same"
        until(lambda: shown_index(window) == 1 and canvas._object_source_navigation.pending is None)
        assert canvas.selection_subject.is_none and not canvas.selection_set


def test_a_timeline_that_is_not_restored_neither_deletes_nor_changes_anything(stage, monkeypatch):
    window, capture = stage.window, stage.window.screen_capture_widget
    marks = [named("element", stage.entry.id), named("feature", stage.mark.id)]
    shot = pick(window, 500, 300)[0].target
    objects = sent(*marks, shot)

    def states(rows):
        return [(row["state"], row.get("changed")) for row in object_owners().resolve(rows)]

    capture.clear_project_timeline()
    capture.report_project_timeline_restore_failure("the recording is not found")
    try:
        assert states(objects) == [("same", None), ("same", None), ("unavailable", None)]
        meanwhile = sent(*marks)
        assert meanwhile[0]["facts"]["placed_frame"]["frame_ref"] == objects[0]["facts"]["placed_frame"]["frame_ref"]
        stage.entry.name = "Вход 2"
        assert states(objects)[0] == ("changed", ["name"])
        stage.entry.name = "Вход"
    finally:
        prepare(window)
    # The person has replaced the timeline: now the frame is gone.
    assert states(objects) == [("changed", ["placed_frame"])] * 2 + [("deleted", None)]
    assert states(meanwhile) == [("same", None)] * 2
    objects = sent(pick(window, 500, 300)[0].target)
    monkeypatch.setattr(window.frame_service, "_startup_pending", True)  # the saved project is still being opened
    assert states(objects) == [("unavailable", None)]


@pytest.fixture
def match(stage):
    """An occurrence of the feature elsewhere on its frame."""
    match = FeatureMatch(stage.mark.id, id=uuid4().hex, kind="template_match", score=.93,
                         bbox={"x": 110, "y": 75, "w": 20, "h": 10}, target_point=FeaturePoint(115, 80))
    stage.canvas.feature_matches_map[match.id] = match
    yield match
    stage.canvas.feature_matches_map.pop(match.id, None)


def test_a_match_goes_with_the_feature_it_was_found_by(stage, match):
    window, canvas, owners = stage.window, stage.canvas, object_owners()
    reference = {"object_kind": "match", "id": match.id}
    target = chosen(window, reference)
    assert target == owners.find(reference)
    (facts,) = facts_of(target)
    assert (facts.kind, facts.label) == ("match", "Совпадение признака «Значок»")
    assert (facts.facts["feature_id"], facts.facts["bbox"], facts.facts["score"]) == (stage.mark.id, match.bbox, .93)
    assert facts.facts["target_point"] == {"x": 115, "y": 80} and facts.facts["placed_frame"]["frame_index"] == 1
    Draft202012Validator(SCHEMAS[facts.call["action"]]).validate(facts.call["arguments"])
    (picture,) = owners.pictures([target])
    assert (picture.bounds, picture.sample.bounds) == ((110, 75, 20, 10), (70, 55, 20, 10))
    assert picture.frame == {"frame_ref": canvas.image_source.frame_ref} != picture.sample.frame
    assert picture.image.cacheKey() == picture.sample.image.cacheKey() == canvas.image_source.image.cacheKey()

    show_frame(window, 0)
    assert owners.reveal(target) == "same"
    until(lambda: shown_index(window) == 1 and canvas.selected_feature_match_id == match.id)
    assert canvas.selection_subject == SelectionSubject.feature(stage.mark.id)

    objects = sent(target)
    match.score = .5
    assert owners.resolve(objects)[0]["changed"] == ["score"]
    del canvas.feature_matches_map[match.id]
    assert owners.resolve(objects)[0]["state"] == "deleted" and owners.find(reference) is None
    with pytest.raises(ValueError):
        chosen(window, reference)


def test_an_entry_of_a_series_goes_with_the_frame_it_was_made_from(stage, tmp_path):
    window, canvas, owners = stage.window, stage.canvas, object_owners()
    entry = ImageAnnotationEntry(str(tmp_path / "mask.png"), "Кнопка нажата", output_kind="binary",
                                 cv_run_id="run-3", annotation_target_id=uuid4().hex)
    stage.entry.image_series.append(entry)
    reference = {"object_kind": "image_series_entry", "id": entry.annotation_target_id}
    target = chosen(window, reference)
    (facts,) = facts_of(target)
    assert (facts.kind, facts.label) == ("image_series_entry", "Запись серии рамки «Вход»")
    assert facts.facts == {"id": entry.annotation_target_id, "element_id": stage.entry.id, "timestamp": "",
                           "annotation": "Кнопка нажата", "output_kind": "binary", "cv_run_id": "run-3",
                           "image_ref": entry.image_path}
    assert facts.call == {"action": "canvas.query_elements", "arguments": {"element_ids": [stage.entry.id]}}
    (picture,) = owners.pictures([target])
    assert (picture.image, picture.bounds) == (Path(entry.image_path), None)
    assert picture.sample.bounds == (60, 50, 40, 30) and picture.sample.frame["shows"] == "element"

    show_frame(window, 0)
    assert owners.reveal(target) == "same"
    until(lambda: shown_index(window) == 1 and canvas.selection_subject == SelectionSubject.element(stage.entry.id))
    objects = sent(target)
    stage.entry.image_series.remove(entry)
    assert owners.resolve(objects)[0]["state"] == "deleted" and owners.find(reference) is None


def test_a_place_stays_on_the_frame_of_its_menu(stage, monkeypatch):
    window, canvas, owners = stage.window, stage.canvas, object_owners()
    source = canvas.image_source
    reference = {"object_kind": "place", "image_key": image_display_key(source), "x": 500, "y": 300}
    show_frame(window, 0)  # the timeline has gone on while the menu was open
    point = chosen(window, reference)
    area = chosen(window, {**reference, "width": 40, "height": 20})
    assert point != area and point == owners.find(reference)
    first, second = facts_of(point, area)
    assert (first.kind, first.label) == ("place", "Место 500, 300 · Кадр 2")
    assert (first.facts["x"], first.facts["y"], first.facts["placed_frame"]["frame_ref"]) == (500, 300, source.frame_ref)
    assert second.label == "Место 500, 300, 40×20 · Кадр 2" and second.facts["width"] == 40
    assert first.call == {"action": "capture.read_frame", "arguments": {"frame_ref": source.frame_ref}}

    scrolled = []
    monkeypatch.setattr(selector_objects, "scroll_to_point", lambda canvas, x, y: scrolled.append(
        (canvas.image_source.frame_ref, x, y)))
    assert owners.reveal(point) == "same"
    until(lambda: scrolled)
    show_frame(window, 1)
    pictures = owners.pictures([point, area])
    assert [picture.bounds for picture in pictures] == [(500, 300, 1, 1), (500, 300, 40, 20)]
    assert {picture.image.cacheKey() for picture in pictures} == {canvas.image_source.image.cacheKey()}
    show_frame(window, 0)
    show_frame(window, 1)
    assert scrolled == [(source.frame_ref, 500.5, 300.5)]  # once, not with every next frame
    assert owners.reveal(area) == "same"
    assert scrolled[1:] == [(source.frame_ref, 520, 310)]
    gone = json.dumps([point.project_id, "place", "gone@rev:0", [1, 1, 1, 1]])
    assert owners.read([replace(point, key=gone)]) == [("deleted", None)]


def test_a_range_of_the_timeline_is_one_object(stage, monkeypatch):
    window, canvas, owners = stage.window, stage.canvas, object_owners()
    capture = window.screen_capture_widget
    target = chosen(window, {"start_frame": 0, "end_frame": 1})
    monkeypatch.setattr(capture, "get_selected_timeline_frame_ranges", lambda: [(0, 1)])
    provider = next(item for item in picker(window)._providers if type(item).__name__ == "CaptureContextProvider")
    assert [candidate.target for candidate in provider.current_targets("selector:test")] == [target]
    (one,) = facts_of(picker(window).named_target({"start_frame": 1, "end_frame": 1}, "selector:test").target)
    assert one.label == "Кадр 2"

    (facts,) = facts_of(target)
    assert (facts.kind, facts.label, facts.facts["frame_count"]) == ("range", "Кадры 1–2", 2)
    ends = facts.facts["first_frame_ref"], facts.facts["last_frame_ref"]
    assert ends[1] == canvas.image_source.frame_ref
    assert facts.call == {"action": "capture.read_frame", "arguments": {"frame_ref": ends[0]}}
    assert owners.reveal(target) == "same"
    until(lambda: shown_index(window) == 0)
    (picture,) = owners.pictures([target])
    assert (picture.bounds, picture.frame) == (None, {"frame_ref": ends[0]})

    objects = sent(target)
    placed = dict(zip(ends, (0, 5)))
    monkeypatch.setattr(selector_objects, "frame_places", lambda _canvas, addresses: {
        address: {"frame_ref": address, "clip_id": "c", "frame_index": placed[address]} for address in addresses})
    (row,) = owners.resolve(objects)  # frames have been put between its ends
    assert (row["state"], row["changed"]) == ("changed", ["end_frame", "frame_count"])
    placed[ends[1]] = None
    assert owners.resolve(objects)[0]["state"] == "deleted"


@pytest.fixture
def menus(monkeypatch):
    """The objects which each opened menu names for a message. No menu stays open."""
    named = []
    monkeypatch.setattr(agent_ui_hooks, "_hooks", replace(
        agent_ui_hooks._hooks, add_message_action=lambda _menu, _widget, references: named.append(references)))
    for name in ("exec", "popup"):
        monkeypatch.setattr(QMenu, name, lambda *_args: None)
    # An instance of QMenu does not look for a replaced ``exec``: Shiboken finds the method itself.
    monkeypatch.setattr(editor_auto_tune, "_chosen", lambda *_args: None)
    return named


def test_the_menu_of_each_canvas_object_names_it_for_a_message(stage, match, menus):
    window, canvas = stage.window, stage.canvas
    entry, leave, mark = stage.entry.id, stage.leave.id, stage.mark.id
    menu = canvas.subject_menu
    canvas.set_selection_subject(SelectionSubject.element(stage.area.id))
    menu.show_menu(entry, [entry, leave, mark], QPoint())
    selection = [{"object_kind": "element", "id": entry}, {"object_kind": "element", "id": leave},
                 {"object_kind": "feature", "id": mark}]
    assert menus.pop() == selection
    menu.show_menu(mark, [entry, mark], QPoint())
    assert menus.pop() == [selection[0], selection[2]]
    menu.show_menu(leave, [], QPoint())
    assert menus.pop() == [selection[1]] and canvas.selection_subject == SelectionSubject.element(stage.area.id)
    canvas.edge_controller.show_edge_context_menu(stage.link.id, QPoint())
    relation = menus.pop()
    assert relation == [{"object_kind": "edge", "id": stage.link.id}]
    for reference in selection + relation:
        target = picker(window).named_target(reference, "selector:test").snapshot().target
        assert target == named(reference["object_kind"], reference["id"])

    event = SimpleNamespace(globalPosition=lambda: QPointF())
    assert _show_canvas_tool_palette(canvas, event, QPointF(500.6, 300.2))
    (place,) = menus.pop()
    assert (place["x"], place["y"]) == (500, 300)
    assert facts_of(chosen(window, place))[0].label == "Место 500, 300 · Кадр 2"

    canvas.set_selection_subject(SelectionSubject.feature(mark))
    properties = window.info_panel_widget.feature_properties
    properties.set_matches([match], None)
    properties._show_match_menu(properties.matches_tree.visualItemRect(properties._match_item_map[match.id]).center())
    assert menus.pop() == [{"object_kind": "match", "id": match.id}]
    entry_ref = {"annotation_target_id": "series-1"}
    for widget in (_RunCard({"entry_ref": entry_ref}, window), _OutputTile({"kind": "text", "text": "42"}, entry_ref, window)):
        widget.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(1, 1), QPoint(1, 1)))
        widget.deleteLater()
        assert menus.pop() == [{"object_kind": "image_series_entry", "id": "series-1"}]


def show_scheme(panel, key):
    mode = panel.mode_box
    mode.setCurrentIndex(next(index for index in range(mode.count()) if mode.itemData(index, MODE_KEY_ROLE) == key))


@pytest.fixture
def chain(window):
    """A chain of two steps on the processing tab."""
    panel = window.cv_panel_widget
    show_scheme(panel, UI_MODE_PIPELINE_LINEAR)
    editor = panel.pipeline_editor.linear_editor
    editor.import_spec(PipelineSpec(steps=[
        StepSpec("edges", "canny", params={"threshold1": 80, "threshold2": 150, "blur": 3}),
        StepSpec("code", "python_code", params={"source": "SECRET = 1"})]))
    return editor


def step_of(window, editor, identity):
    """The target which the provider makes of a picked step."""
    properties = editor.feedback_authoring_metadata("step", identity, "", "", "selection")
    key, revision = authoring_identity("cv", properties)
    return TargetRef("domain", "cv", key, revision, window.canvas_controller.data_manager.current_project_id)


def test_a_step_of_a_chain_brings_its_method_and_what_is_not_default(window, chain):
    target = step_of(window, chain, "edges")
    (step,) = facts_of(target)
    assert (step.kind, step.label.count("«")) == ("step", 1)
    assert step.facts == {"scheme": "chain", "id": "edges", "method": "canny", "enabled": True,
                          "params": {"threshold1": 80}}
    assert step.call == {"action": "cv.inspect_runs", "arguments": {"node_id": "edges"}}
    Draft202012Validator(SCHEMAS[step.call["action"]]).validate(step.call["arguments"])
    (code,) = facts_of(step_of(window, chain, "code"))
    assert "SECRET" not in json.dumps(code.facts) and "source" in code.facts["changed_text_params"]
    code = sent(step_of(window, chain, "code"))
    spec = chain.get_spec()
    spec.steps[1].params["source"] = "SECRET = 2"
    chain.import_spec(spec)
    (again,) = object_owners().resolve(code)
    assert (again["state"], again["changed"]) == ("changed", ["changed_text_params"])
    assert "SECRET" not in json.dumps(again)
    assert object_address(object_owners().find({"step_id": "edges"})) == object_address(target)
    assert object_owners().find({"step_id": "none"}) is None

    objects = sent(target, step_of(window, chain, "code"))
    spec = chain.get_spec()
    spec.steps[0].params["threshold1"], spec.steps[0].enabled = 90, False
    del spec.steps[1]
    chain.import_spec(spec)
    edges, code = object_owners().resolve(objects)
    assert (edges["state"], edges["changed"]) == ("changed", ["enabled", "params"])
    assert code["state"] == "deleted"
    chain.import_spec(PipelineSpec(steps=[StepSpec("edges", "canny")]))
    # Another scheme is open: its step of the same number is another step.
    assert object_owners().resolve(objects)[0]["state"] == "unavailable"


def test_a_step_shows_its_result_while_the_scheme_is_the_one_that_ran(window, chain):
    target = step_of(window, chain, "edges")
    assert object_owners().pictures([target]) == [None]
    image = QImage(32, 16, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    trace = [{"id": "edges", "output_payloads": [{"port_key": "mask", "kind": "mask", "preview_qimg": image}]}]
    project, generation = project_binding(window)
    run = ResultPublication("run-7", "cv_apply", project, generation, "a" * 64, "b" * 64, "chain")
    chain.step_previews.set_trace(trace, publication=run)
    (picture,) = object_owners().pictures([target])
    assert (picture.bounds, picture.frame) == (None, {"run_id": "run-7", "step_id": "edges"})
    assert picture.image.cacheKey() == image.cacheKey()
    chain.step_previews.mark_stale()
    assert object_owners().pictures([target]) == [None]


def test_a_step_is_shown_on_its_tab_but_the_scheme_is_not_switched(window, chain):
    target = step_of(window, chain, "code")
    chain.steps_list.setCurrentRow(0)
    window.capture_tabs.setCurrentWidget(window.screen_capture_widget)
    before, workspace = chain.get_spec(), window.cv_panel_widget.pipeline_editor
    assert object_owners().reveal(target) == "same"
    assert window.capture_tabs.currentWidget() is window.cv_panel_scroll
    assert chain.steps_list.currentItem().data(Qt.ItemDataRole.UserRole) == "code"
    assert chain.get_spec() == before
    graph = workspace.graph_host.get_graph_spec()
    node = next(node for node in graph.nodes if node.node_type == "canny")
    hidden = step_of(window, workspace.graph_host, node.id)
    (facts,) = facts_of(hidden)
    assert (facts.facts["scheme"], facts.facts["name"]) == ("graph", node.title)
    Draft202012Validator(SCHEMAS[facts.call["action"]]).validate(facts.call["arguments"])
    mode = workspace.get_runtime_mode_key()
    with pytest.raises(ValueError):
        object_owners().reveal(hidden)
    assert workspace.get_runtime_mode_key() == mode


@pytest.fixture
def failed_run(window, chain):
    """A run of the chain which has stopped in its first step, as the journal keeps it."""
    panel = window.cv_panel_widget
    runs = panel.context_ports.jobs.runs
    request = _capture_graph_request(None, pipeline_spec=chain.get_spec())
    runs.begin(panel, request)
    trace = [{"id": "edges", "type": "canny", "title": "Границы [Canny]", "runtime_state": "error",
              "state_reason": "Нет входного изображения"}]
    runs.finish(request, SimpleNamespace(
        value=SimpleNamespace(frame=None, pipeline_trace=trace, duration_ms=4.0), status=JobStatus.FAILED, error=None,
        started_monotonic=1.0, finished_monotonic=1.004))
    yield request.run_id
    runs._entries.clear()
    panel._result_publication = None


def test_a_failed_run_is_found_by_its_number_and_shown_on_its_step(window, chain, failed_run):
    owners, runs = object_owners(), window.cv_panel_widget.context_ports.jobs.runs
    target = chosen(window, {"run_id": failed_run})
    assert target == owners.find({"run_id": failed_run})
    (facts,) = facts_of(target)
    assert (facts.kind, facts.label) == ("run", "Запуск с ошибкой в шаге «Границы (Canny)»")
    assert (facts.facts["outcome"], facts.facts["problem_step"]["id"]) == ("error", "edges")
    assert facts.call == {"action": "cv.inspect_runs", "arguments": {"run_id": failed_run}}
    Draft202012Validator(SCHEMAS["cv.inspect_runs"]).validate(facts.call["arguments"])
    (found,) = [step for step in runs.read(window, failed_run)["steps"] if step["failed"]]
    assert found["issues"] == [{"code": "", "message": "Нет входного изображения"}]
    assert owners.pictures([target]) == [None]

    chain.steps_list.setCurrentRow(1)
    window.capture_tabs.setCurrentWidget(window.screen_capture_widget)
    assert owners.reveal(target) == "same"
    assert window.capture_tabs.currentWidget() is window.cv_panel_scroll
    assert chain.steps_list.currentItem().data(Qt.ItemDataRole.UserRole) == "edges"
    chain.import_spec(PipelineSpec(steps=[StepSpec("other", "canny")]))
    with pytest.raises(ValueError):
        owners.reveal(target)
    # The journal keeps the last runs only: one that is not there has not been deleted by the person.
    assert owners.read([run_target("older", target.project_id)]) == [("unavailable", None)]
    assert owners.find({"run_id": "older"}) is None


def test_the_menu_of_a_step_with_an_error_names_the_run_that_has_failed(window, chain, failed_run, menus, monkeypatch):
    panel, host = window.cv_panel_widget, window.cv_panel_widget.pipeline_editor.graph_host
    rows = [chain.steps_list.visualItemRect(chain.steps_list.item(row)).center() for row in range(2)]
    open_steps_context_menu(chain, rows[0])
    assert menus.pop() == [{"step_id": "edges"}, {"run_id": failed_run}]
    open_steps_context_menu(chain, rows[1])
    assert menus.pop() == [{"step_id": "code"}]  # the error is not its own
    source = panel.context_ports.jobs.runs._entries[failed_run].row["source"]
    with monkeypatch.context() as patch:
        patch.setitem(source, "element_id", "another")  # its scheme has the same step
        open_steps_context_menu(chain, rows[0])
        assert menus.pop() == [{"step_id": "edges"}]
    project, generation = project_binding(window)
    panel._result_publication = ResultPublication("run-8", "cv_apply", project, generation, "a" * 64, "b" * 64, "chain")
    open_steps_context_menu(chain, rows[0])
    assert menus.pop() == [{"step_id": "edges"}]  # the person sees the result of another run
    show_scheme(panel, UI_MODE_PIPELINE_GRAPH)
    window.capture_tabs.setCurrentWidget(window.cv_panel_scroll)
    nodes = [node.id for node in host.get_graph_spec().nodes][:2]
    menus.clear()
    host.graph_view.select_node(nodes[0])
    host._refresh_selection_menu()
    assert menus == [[{"node_id": nodes[0]}]]
    assert object_owners().find({"node_id": nodes[0]}) is not None


def test_a_closed_window_answers_for_nothing_and_a_new_one_takes_over(stage, tmp_path, monkeypatch):
    window = stage.window
    target = named("element", stage.entry.id)
    monkeypatch.setattr(window, "_selector_close_accepted", True, raising=False)
    assert object_owners().read([target]) == [("unavailable", None)]
    assert object_owners().find({"object_kind": "element", "id": stage.entry.id}) is None
    monkeypatch.undo()
    second = new_window(tmp_path, monkeypatch)
    try:
        assert object_owners().read([target])[0][0] == "same"
        monkeypatch.setattr(window, "_selector_close_accepted", True, raising=False)
        assert object_owners().read([target]) == [("other_project", None)]
    finally:
        second.deleteLater()
