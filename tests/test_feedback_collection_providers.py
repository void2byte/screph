"""Native group/lane identity and local route invalidation on real Qt owners."""

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QMainWindow, QVBoxLayout, QWidget

from feedback.domain_policy import validate_domain_metadata
from feedback.draft import FeedbackDraft
from feedback.submission import Submission
from screen_selector.selector.domain.markup_groups import MarkupGroup, MarkupGroupMember
from screen_selector.selector.domain.selection_subject import SelectionSubject, SelectionSubjectKind
from test_selector_feedback_provider import surface
from test_feedback_backend_contract import backend_contract
from test_feedback_runtime_identity import SUPPORT


def test_group_capture_is_native_and_private_member_labels_never_escape(surface, monkeypatch):
    provider, controller, view, element, feature, _ = surface
    group = MarkupGroup("group-one", "Secret customer group", members=(
        MarkupGroupMember(SelectionSubjectKind.ELEMENT, element.id),
        MarkupGroupMember(SelectionSubjectKind.FEATURE, feature.id)))
    controller.markup_groups_map[group.id] = group
    original = controller.selection_subject, controller.selection_set
    candidates = provider.targets_at(view.mapToGlobal(QPoint(20, 20)), "selector", view)
    candidate = next(item for item in candidates if json.loads(item.target.key)[1] == "group")
    frozen = candidate.snapshot()
    properties = json.loads(frozen.properties_json)
    assert json.loads(frozen.target.key) == ["project-fixture", "group", "group-one", ""]
    assert properties["member_count"] == 2
    assert properties["element_count"] == properties["feature_count"] == 1
    assert "Secret" not in frozen.properties_json and "customer" not in frozen.label
    validate_domain_metadata(frozen.to_dict(), properties)
    wire = Submission.freeze(FeedbackDraft(observations=(frozen,)), SUPPORT, "https://example.invalid").wire
    assert backend_contract(monkeypatch)["validate_submission"](wire).payload["context"]["observations"][0] == frozen.to_dict()
    assert original == (controller.selection_subject, controller.selection_set)
    actions = provider.observation_actions(frozen)
    actions.reveal()
    assert set(controller.selection_set) == {SelectionSubject.element(element.id), SelectionSubject.feature(feature.id)}
    controller._project_generation = getattr(controller, "_project_generation", 0) + 1
    with pytest.raises(ValueError):
        actions.refresh()


def test_group_refresh_replaces_snapshot_and_rejects_reused_group(surface):
    from screen_selector.selector.integrations.context_feedback.groups import candidate

    provider, controller, _, element, feature, _ = surface
    group = MarkupGroup("group-two", "Private", members=(MarkupGroupMember("element", element.id),))
    controller.markup_groups_map[group.id] = group
    frozen = candidate(provider, group.id, "selector", "selection").snapshot()
    actions = provider.observation_actions(frozen)
    group.members += (MarkupGroupMember("feature", feature.id),)
    updated = actions.refresh()
    assert updated.target == frozen.target and updated.id != frozen.id
    assert json.loads(updated.properties_json)["member_count"] == 2
    assert json.loads(frozen.properties_json)["member_count"] == 1
    controller.markup_groups_map[group.id] = MarkupGroup(group.id, "Recreated", members=group.members)
    with pytest.raises(ValueError):
        actions.refresh()


def test_selector_refresh_reads_new_geometry_but_reused_native_object_is_rejected(surface):
    provider, controller, _, element, _, _ = surface
    controller.set_selection_subject(SelectionSubject.element(element.id))
    frozen = provider.current_targets("selector")[0].snapshot()
    actions = provider.observation_actions(frozen)
    element.x2 += 5
    updated = actions.refresh()
    assert updated.target == frozen.target
    assert json.loads(updated.properties_json)["geometry"] != json.loads(frozen.properties_json)["geometry"]
    controller._source_revision += 1
    with pytest.raises(ValueError):
        actions.reveal()


def test_selector_route_rejects_pane_local_presentation_replacement(surface):
    from PySide6.QtGui import QImage, QPixmap
    from test_canvas_presentation_surface import _frame

    provider, controller, view, element, _, _ = surface
    base = QPixmap(320, 240)
    base.fill()
    view.set_base_pixmap(base)
    controller.set_selection_subject(SelectionSubject.element(element.id))
    frozen = provider.current_targets("selector")[0].snapshot()
    actions = provider.observation_actions(frozen)
    previous_revisions = controller._source_revision, controller._context_revision
    raster = view._raster_surface.snapshot()
    display = QImage(raster.width, raster.height, QImage.Format.Format_RGB32)
    display.fill(0)
    frame = _frame("another-presentation", display,
                   source_revision=view._projection_source_revision,
                   context_revision=view._projection_context_revision,
                   geometry=(raster.width, raster.height))
    assert view.apply_presentation_frame(frame)
    assert (controller._source_revision, controller._context_revision) == previous_revisions
    for action in (actions.refresh, actions.reveal):
        with pytest.raises(ValueError, match="presentation"):
            action()


def test_track_snapshot_uses_cached_lane_and_never_traverses_item_payloads(qtbot, monkeypatch):
    from screen_selector.capture.context_feedback.provider import CaptureContextProvider
    from screen_selector.cv.timeline.track_layer import TimelineTrackLayer
    from screen_selector.cv.timeline.tracks.models import TimelineTrackDescriptor, TimelineTrackItem, TimelineTrackSlice

    window = QMainWindow()
    qtbot.addWidget(window)
    capture, host = QWidget(), QWidget()
    layer = TimelineTrackLayer(host)
    QVBoxLayout(host).addWidget(layer)
    QVBoxLayout(capture).addWidget(host)
    window.setCentralWidget(capture)
    window.resize(900, 500)
    host.track_layer = layer
    host.set_hover_expanded = lambda _: layer.show()
    state = {"timeline_id": "timeline-native", "timeline_revision": 3, "source_generation": 2}
    capture.temporal_source_service = SimpleNamespace(revision_snapshot=lambda: dict(state))
    capture.get_timeline_presentation_host = lambda: host
    window.screen_capture_widget = capture
    window.canvas_controller = SimpleNamespace(_project_generation=1, data_manager=SimpleNamespace(current_project_id="project-native"))
    secret = {"path": "C:/secret", "text": "private customer", "pixels": object()}
    row = TimelineTrackSlice(TimelineTrackDescriptor("builtin.action_sequence", "Private row"),
                            (TimelineTrackItem(0, 2, "red", label="Secret label", metadata=secret),))
    layer.set_visible_range(0, 10)
    layer.set_track_slices([row])
    window.show()
    qtbot.waitUntil(layer.isVisible)
    provider = CaptureContextProvider(window)
    point = layer.mapToGlobal(layer.track_layouts()[0][1].center().toPoint())
    candidate = provider.targets_at(point, "selector", layer)[0]
    frozen = candidate.snapshot()
    properties = json.loads(frozen.properties_json)
    assert properties["item_count"] == 1 and properties["track_id"] == "builtin.action_sequence"
    assert "Private" not in frozen.label and "secret" not in frozen.properties_json
    assert frozen.target.revision == "" and properties["revision_status"] == "unknown"
    wire = Submission.freeze(FeedbackDraft(observations=(frozen,)), SUPPORT, "https://example.invalid").wire
    backend_contract(monkeypatch)["validate_submission"](wire)
    actions = provider.observation_actions(frozen)
    layer.set_visible_range(1, 9)
    updated = actions.refresh()
    assert json.loads(updated.properties_json)["visible_start_frame"] == 1
    assert updated.target == frozen.target
    layer.set_track_slices([replace(row, items=row.items * 2)])
    with pytest.raises(ValueError):
        candidate.snapshot()
    with pytest.raises(ValueError, match="publication"):
        actions.refresh()
    with pytest.raises(ValueError, match="publication"):
        actions.reveal()
    fresh = provider.targets_at(point, "selector", layer)[0].snapshot()
    assert json.loads(fresh.properties_json)["item_count"] == 2
    actions = provider.observation_actions(fresh)
    state["source_generation"] += 1
    with pytest.raises(ValueError):
        actions.refresh()
