from types import SimpleNamespace
import hashlib

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from screen_selector.capture.domain.temporal_identity import TimelineMappingService
from screen_selector.selector.domain.image_coordinates import CanvasImageContext
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screen_selector.selector.ui.info_panel.views.element_graph_widget import ElementGraphWidget
from tests.test_selector_canvas_selection_area_multi_selection import _make_controller


def _setup(qtbot, *, duplicate=False):
    canvas, view, element, feature = _make_controller()
    qtbot.addWidget(view)
    sources = []
    for name, color in (("a", Qt.GlobalColor.black), ("b", Qt.GlobalColor.white)):
        image = QImage(100, 100, QImage.Format.Format_RGBA8888)
        image.fill(color)
        digest = canvas.data_manager.build_capture_context(base_image=image)["source_image_hash"]
        sources.append(CanvasImageSource(image=image,
            context=CanvasImageContext(source_image_sha256=digest),
            source_ref=f"{name}@revision", frame_ref=f"{name}@revision:0"))
    canvas.set_image_source(sources[0])
    for item in (element, feature):
        item.properties.update(geometry_source_ref=sources[1].source_ref,
            geometry_source_frame_ref=sources[1].frame_ref,
            geometry_source_revision=sources[1].context.source_image_sha256,
            geometry_source_sha256=sources[1].context.source_image_sha256)
    mapping = TimelineMappingService(timeline_id="timeline", timeline_revision=3,
        clips=[dict(clip_id=f"clip-{i}", asset_id=name, asset_revision_id="revision",
                    start_frame=i, end_frame=i, source_start_frame=0, frame_count=1)
               for i, name in enumerate(("a", "b", "b") if duplicate else ("a", "b"))])
    manager = SimpleNamespace(current_frame=0, timeline_id="timeline", timeline_revision=3,
        external_source_generation=1, timeline_mapping_service=lambda: mapping)
    calls = []
    def go_to_frame(index):
        manager.current_frame = index
        calls.append(index)
    capture = SimpleNamespace(controller=SimpleNamespace(model=SimpleNamespace(frame_manager=manager),
        recording_state=lambda: "idle", get_clip_groups=lambda: [], active_clip_group_id=""), is_media_import_pending=lambda: False,
        go_to_frame=go_to_frame, show_current_frame=lambda: calls.append(manager.current_frame) or True)
    canvas.main_window_logic.screen_capture_widget = capture
    # Locator scrolling is unrelated to the source transition under test.
    canvas._navigate_selection_locator_into_view = lambda _identifier: True
    return canvas, element, feature, manager, sources, calls


@pytest.mark.parametrize("kind", ["element", "feature"])
def test_graph_selection_waits_for_exact_source_before_selecting(qtbot, monkeypatch, kind):
    monkeypatch.setenv("SCREPH_DISABLE_PROJECT_WEB_GRAPH", "1")
    canvas, element, feature, manager, sources, calls = _setup(qtbot)
    graph = ElementGraphWidget()
    qtbot.addWidget(graph)
    graph.update_graph({element.id: element}, None, features_data={feature.id: feature})
    graph.element_selected.connect(canvas.update_view_for_selection)
    graph.feature_clicked.connect(canvas.select_feature_on_canvas)
    item = element if kind == "element" else feature
    graph.graph_view._emit_node_selected(item.id)
    assert calls == [1]
    assert canvas.selection_subject.id != item.id
    assert canvas.image_source is sources[0]
    canvas.set_image_source(sources[1])
    assert canvas.selection_subject.id == item.id
    assert canvas.selection_subject.kind.value == kind
    assert canvas._object_source_navigation.pending is None
    assert calls == [1]


@pytest.mark.parametrize("change", ["project", "timeline", "binding", "digest", "other_frame", "selection"])
def test_pending_source_selection_does_not_survive_stale_context(qtbot, change):
    canvas, element, feature, manager, sources, calls = _setup(qtbot)
    canvas.update_view_for_selection(element.id)
    assert calls == [1]
    if change == "project":
        canvas._project_generation += 1
    elif change == "timeline":
        manager.timeline_revision += 1
    elif change == "binding":
        element.properties["geometry_source_frame_ref"] = "b@revision:1"
    elif change == "digest":
        sources[1] = CanvasImageSource(image=sources[1].image,
            context=CanvasImageContext(source_image_sha256="different-pixels"),
            source_ref=sources[1].source_ref, frame_ref=sources[1].frame_ref)
    elif change == "other_frame":
        manager.current_frame = 0
    else:
        canvas.selection_subject_changed.emit(SelectionSubject.none())
    canvas.set_image_source(sources[1])
    assert canvas.selection_subject.id != element.id
    assert canvas._object_source_navigation.pending is None


def test_ambiguous_source_requires_explicit_current_placement(qtbot):
    canvas, element, feature, manager, sources, calls = _setup(qtbot, duplicate=True)
    canvas.update_view_for_selection(element.id)
    assert calls == []
    assert canvas.selection_subject.id != element.id
    assert "несколько раз" in canvas.main_window_logic.status_messages[-1]
    manager.current_frame = 2
    canvas.update_view_for_selection(element.id)
    assert calls == [2]
    canvas.set_image_source(sources[1])
    assert canvas.selection_subject.id == element.id


@pytest.mark.parametrize("already_visible", [False, True])
def test_active_clip_group_resolves_repeated_source_placement(qtbot, already_visible):
    canvas, element, _feature, manager, sources, calls = _setup(qtbot, duplicate=True)
    owner = canvas.main_window_logic.screen_capture_widget.controller
    owner.get_clip_groups = lambda: [dict(group_id="group-b", member_clip_ids=["clip-2"])]
    owner.active_clip_group_id = "group-b"
    if already_visible:
        manager.current_frame = 1
        canvas.set_image_source(sources[1])
    canvas.update_view_for_selection(element.id)
    assert calls == [2]
    assert manager.current_frame == 2
    canvas.set_image_source(sources[1])
    assert canvas.selection_subject.id == element.id


@pytest.mark.parametrize("grouped", [False, True])
def test_current_verified_object_remains_selectable_while_capture_is_busy(qtbot, grouped):
    canvas, element, _feature, manager, sources, calls = _setup(qtbot)
    owner = canvas.main_window_logic.screen_capture_widget.controller
    owner.recording_state = lambda: "recording"
    if grouped:
        owner.get_clip_groups = lambda: [dict(group_id="group-b", member_clip_ids=["clip-1"])]
        owner.active_clip_group_id = "group-b"
    manager.current_frame = 1
    canvas.set_image_source(sources[1])
    canvas.update_view_for_selection(element.id)
    assert calls == []
    assert canvas.selection_subject.id == element.id


def test_missing_source_and_busy_capture_never_guess_or_select(qtbot):
    canvas, element, feature, manager, sources, calls = _setup(qtbot)
    element.properties["geometry_source_ref"] = "missing@revision"
    element.properties["geometry_source_frame_ref"] = "missing@revision:0"
    canvas.update_view_for_selection(element.id)
    assert not calls
    assert "отсутствует" in canvas.main_window_logic.status_messages[-1]
    canvas.main_window_logic.screen_capture_widget.controller.recording_state = lambda: "recording"
    canvas.update_view_for_selection(element.id)
    assert not calls
    assert "записи" in canvas.main_window_logic.status_messages[-1]


@pytest.mark.parametrize("material", ["valid", "unnamed", "tampered", "wrong_pixels"])
def test_saved_material_binding_navigates_by_frame_identity(qtbot, tmp_path, material):
    from screen_selector.selector.persistence.project_cv_store import qimage_to_png_bytes
    from screen_selector.selector.persistence.source_publication import SourcePublication

    canvas, element, feature, manager, sources, calls = _setup(qtbot)
    canvas.set_image_source(sources[1])
    publication = SourcePublication.capture(canvas, sources[1].image,
        image_digest=sources[1].context.source_image_sha256)
    encoded = qimage_to_png_bytes(sources[1].image, png_quality=100)
    digest = hashlib.sha256(encoded).hexdigest()
    assert digest != sources[1].context.source_image_sha256
    path = tmp_path / "saved-source.png"
    path.write_bytes(encoded)
    publication = publication.with_artifact(
        store=SimpleNamespace(read_bytes=lambda _ref: path.read_bytes()),
        source={"artifact_ref": "source.png", "path": path.name, "sha256": digest},
        project_ref=str(tmp_path / "project.json"))
    element.properties = publication.project_properties(element.properties)
    if material == "tampered":
        path.write_bytes(qimage_to_png_bytes(sources[0].image))
    elif material == "wrong_pixels":
        path.write_bytes(qimage_to_png_bytes(sources[0].image))
        element.properties["geometry_source_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    original_properties = dict(element.properties)
    if material == "unnamed":   # only autosaved: the project has a directory, but no path
        canvas.data_manager.current_project_dir = str(tmp_path)
        material = "valid"
    else:
        canvas.main_window_logic.current_project_path = str(tmp_path / "project.json")
    canvas.set_image_source(sources[0])
    canvas.update_view_for_selection(element.id)
    assert calls == [1]
    canvas.set_image_source(sources[1])
    assert (canvas.selection_subject.id == element.id) == (material == "valid")
    assert canvas._object_source_navigation.pending is None
    assert element.properties == original_properties
    if material == "valid":
        from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import source_affinity

        assert source_affinity(canvas, element) == "current"
        assert canvas.geometry_source_revision_token() == element.properties["geometry_source_revision"]
        assert element.id in canvas.visible_elements_map()
        assert canvas.image_source.frame_ref == sources[1].frame_ref
        assert canvas.image_source.source_ref == path.name
        assert canvas.image_source.image == sources[1].image


def test_save_as_then_timeline_selection_restores_visible_authored_geometry(qtbot, tmp_path):
    from tests.test_selector_source_publication import _Canvas
    from screen_selector.selector.ui.canvas.interaction.frames.source_affinity import source_affinity

    canvas, element, feature, manager, sources, calls = _setup(qtbot)
    writer = _Canvas()
    writer.image_source = sources[1]
    writer.canvas_view.base_pixmap = sources[1].image
    writer.manager.set_current_capture_context(sources[1].context.to_capture_context())
    saved_element = writer.element(source=sources[1].source_ref, frame=sources[1].frame_ref)
    first = tmp_path / "first" / "project.json"
    second = tmp_path / "second" / "renamed.json"
    first.parent.mkdir()
    second.parent.mkdir()
    assert writer.manager.save_annotations(str(first))
    assert writer.manager.save_annotations(str(second))
    assert saved_element.properties["geometry_source_sha256"] != sources[1].context.source_image_sha256
    element.properties = dict(saved_element.properties)
    element.geometry_v1 = saved_element.geometry_v1
    canvas.main_window_logic.current_project_path = str(second)
    canvas.update_view_for_selection(element.id)
    assert calls == [1]
    canvas.set_image_source(sources[1])
    assert canvas.selection_subject.id == element.id
    assert source_affinity(canvas, element) == "current"
    assert element.id in canvas.visible_elements_map()
    assert canvas.geometry_source_revision_token() == element.geometry_v1.source_revision
    assert canvas.image_source.frame_ref == sources[1].frame_ref
