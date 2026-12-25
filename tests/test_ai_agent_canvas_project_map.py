"""Review, command routing and view lifetime on a real Canvas and Agent runtime."""

from dataclasses import replace
import json
from types import SimpleNamespace
from threading import Event, get_ident

import pytest
from PySide6.QtGui import QImage

from ai_agent.contracts import ActionRequest, ActionStatus
from ai_agent.ui.workspace import AgentWorkspaceWindow
from screen_selector.capture.domain.external_sources import MediaSourceSpec, SOURCE_KIND_IMAGE_FOLDER
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.selector.application.temporal_markup_service import TemporalMarkupProjectOwner, TemporalMarkupService
from screen_selector.selector.application.canvas.project_map.model import Ref
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.temporal_markup import TemporalTrack, TemporalTrackObservation
from screen_selector.selector.ui.canvas.project_map import indexing
from screen_selector.selector.ui.canvas.project_map.controller import CanvasProjectMap
from tests.test_ai_agent_element_commands import commands


@pytest.fixture
def mapped(commands, qtbot):
    canvas = commands.canvas
    frames = FrameManager()
    capture = SimpleNamespace(controller=SimpleNamespace(model=SimpleNamespace(frame_manager=frames)))
    canvas.project_map = CanvasProjectMap(canvas, capture)
    image = QImage(100, 100, QImage.Format.Format_RGBA8888)
    image.fill(0xff8899aa)
    canvas.set_image_source(CanvasImageSource.from_qimage(image, source_ref="private-map.png"))
    for item in canvas.elements_cache.values():
        item.properties.update(source_properties(canvas))
        item.name = "private-label"
    commands.runtime.attach("selector_canvas", canvas)
    commands.context = replace(commands.context, metadata={"agent_workspace_origin": "desk"})
    qtbot.waitUntil(lambda: bool(canvas.project_map.scene().nodes))
    return commands


def _accept(runtime, context, proposal):
    return runtime.apply_action(ActionRequest(
        proposal["kind"], proposal["input_payload"], context=context, request_id=proposal["action_id"],
        confirmed=True, preview_token=proposal["preview_token"]))


def test_review_changes_only_map_until_workspace_release(mapped):
    owner = mapped.canvas.project_map
    original = owner.view
    before = owner.current, mapped.canvas.selection_subject, mapped.history.stack.count()
    session = mapped.runtime.create_tool_session(mapped.request, mapped.context)
    patch = {"expected_revision": owner.revision, "display": "show", "depth": "distance", "hops": 1,
             "hidden_links": ["on_frame"]}
    blocked = session.invoke("canvas.present_project_map", patch)
    assert blocked.payload["error_code"] == "agent.canvas.map_read_required"
    read = session.invoke("canvas.inspect_project_map", {}).payload["output"]
    assert read["following"] and read["viewport"] is None
    assert "private" not in json.dumps(read)
    patch["focus"] = next(i for i, node in enumerate(read["nodes"]) if node.get("id") == "1")
    proposal = session.invoke("canvas.present_project_map", patch).proposed_actions[0]
    assert owner.view == original
    mapped.runtime.attach("selector_canvas", mapped.canvas)
    result = _accept(mapped.runtime, session.context, proposal)
    assert result.status == ActionStatus.APPLIED, result
    assert owner.view.focus == Ref("element", "1") and owner.view.display == "show"
    assert owner.view.hops == 1 and owner.view.depth == "distance"
    assert result.output_payload["hidden_links"] == ["on_frame"]
    assert len(result.output_payload["nodes"]) == 1 and not result.output_payload["links"]
    assert before == (owner.current, mapped.canvas.selection_subject, mapped.history.stack.count())
    assert _accept(mapped.runtime, session.context, proposal).status == ActionStatus.BLOCKED
    owner.release("unrelated")
    assert owner.view != original
    workspace = SimpleNamespace(runtime=mapped.runtime, _presentation_origin="desk")
    AgentWorkspaceWindow._release_project_map(workspace)
    assert owner.view == original


def test_stale_review_and_unowned_presentation_are_blocked(mapped):
    owner = mapped.canvas.project_map
    patch = {"expected_revision": owner.revision, "hidden_nodes": ["clip", "group"]}
    unowned = ActionRequest("canvas.present_project_map", patch, context=replace(mapped.context, metadata={}))
    assert mapped.runtime.preview_action(unowned).status == ActionStatus.BLOCKED
    session = mapped.runtime.create_tool_session(mapped.request, mapped.context)
    session.invoke("canvas.inspect_project_map", {})
    assert not session.invoke("canvas.present_project_map", {**patch, "focus": 235}).proposed_actions
    proposal = session.invoke("canvas.present_project_map", patch).proposed_actions[0]
    owner.present(replace(owner.view, display="hide"), owner.revision)
    assert _accept(mapped.runtime, session.context, proposal).status == ActionStatus.BLOCKED
    owner.release("desk")
    assert owner.view.display == "hide" and not owner.view.hidden_nodes
    assert not mapped.history.stack.count()


def test_agent_pages_repeated_frame_within_current_revision_only(mapped, tmp_path, qtbot):
    canvas = mapped.canvas
    owner = canvas.project_map
    image = QImage(16, 16, QImage.Format.Format_RGB32)
    image.fill(0xff8899aa)
    path = tmp_path / "frame.png"
    assert image.save(str(path))
    sources = [MediaSourceSpec(kind=SOURCE_KIND_IMAGE_FOLDER, path=str(tmp_path), asset_id="movie",
                               asset_revision_id="r", resolved_frame_paths=(str(path),)) for _ in range(5)]
    assert owner.frames.set_external_media_sources(sources, 32, True, 0.8)
    canvas.set_image_source(replace(canvas.image_source, frame_ref="movie@r:0"))
    qtbot.waitUntil(lambda: bool(owner.scene().nodes))
    session = mapped.runtime.create_tool_session(mapped.request, mapped.context)
    action = "canvas.inspect_frame_placements"
    payload = {"expected_revision": owner.revision, "frame": 0, "limit": 2, "start": 1, "stop": 4}
    assert session.invoke(action, payload).payload["error_code"] == "agent.canvas.map_read_required"
    read = session.invoke("canvas.inspect_project_map", {}).payload["output"]
    assert read["current"] == 0
    first = session.invoke(action, payload).payload["output"]
    assert first["indices"] == [1, 2] and first["next_start"] == 3
    last = session.invoke(action, {**payload, "start": first["next_start"]}).payload["output"]
    assert last["indices"] == [3] and last["next_start"] is None
    assert session.invoke(action, {**payload, "stop": 0}).payload["status"] == "blocked"
    owner.present(replace(owner.view, limit=2, offset=2), owner.revision)
    assert session.invoke(action, payload).payload["status"] == "blocked"
    canvas.set_image_source(replace(canvas.image_source, frame_ref="movie@r:1"))
    assert owner.view.offset == 0
    owner.cleanup()
    owner.frames.clear_external_source()


def test_standalone_images_support_first_link_and_exact_navigation(mapped, tmp_path, qtbot):
    canvas = mapped.canvas
    owner = canvas.project_map
    subjects = [Ref("element", "1"), Ref("element", "2")]
    images = []
    for ref, color in zip(subjects, (0xffdd8855, 0xff228866)):
        path = tmp_path / (ref.id + ".png")
        image = QImage(100, 100, QImage.Format.Format_RGBA8888)
        image.fill(color)
        assert image.save(str(path))
        canvas.set_image_source(CanvasImageSource.from_qimage(image, source_ref=str(path)))
        images.append(owner.current)
        item = canvas.elements_cache[ref.id]
        item.properties.update(source_properties(canvas), geometry_source_revision=canvas.geometry_source_revision_token())
    owner.invalidate()
    qtbot.waitUntil(lambda: bool(owner.scene().nodes))
    initial = owner.scene()
    assert set(subjects) <= {row.node.ref for row in initial.nodes}
    assert not any(link.kind == "cross_frame" for link in initial.links)
    owner.start_connection(subjects[0], owner.revision)
    previous_view = owner.view
    owner.present(replace(owner.view, focus=subjects[1], hops=0), owner.revision)
    assert len(owner.scene().nodes) == 1
    owner.connect_elements(*subjects, owner.revision)
    assert owner.pending_source is None
    owner.present(previous_view, owner.revision)
    qtbot.waitUntil(lambda: bool(owner.scene().nodes))
    assert any(link.kind == "cross_frame" for link in owner.scene().links)
    base = owner._base
    assert owner.navigate(images[0], owner.revision) == "frame_requested"
    assert owner.current == images[0]
    assert owner.navigate(subjects[1], owner.revision) == "selection_requested"
    assert canvas.selection_subject.id == "2" and owner.current == images[1]
    owner.scene()
    assert owner._base is base
    (tmp_path / "1.png").unlink()
    with pytest.raises(ValueError, match="source_unavailable"):
        owner.navigate(subjects[0], owner.revision)
    assert owner.current == images[1]


def test_worker_discards_outdated_project_and_copies_only_map_data(mapped, monkeypatch, qtbot):
    owner = mapped.canvas.project_map
    caller = get_ident()
    started, release = Event(), Event()
    thread_ids = []
    original = indexing.build_index

    def blocked(data, cache, check):
        thread_ids.append(get_ident())
        assert "ignored-property" not in repr(data)
        if len(thread_ids) == 1:
            result = original(data, cache, check)
            started.set()
            assert release.wait(10)
            return result  # Simulate completion after cancellation.
        return original(data, cache, check)

    monkeypatch.setattr(indexing, "build_index", blocked)
    item = mapped.canvas.elements_cache["1"]
    item.properties["ignored-property"] = mapped.canvas
    owner.invalidate()
    observed = []
    owner._jobs.ready.connect(lambda epoch, result: observed.append(result.cache["1"].item.name))
    try:
        assert owner.scene().issues == ("index_pending",)
        qtbot.waitUntil(started.is_set, timeout=10000)
        before = owner.revision
        mapped.canvas._project_generation += 1
        for i in range(10):
            item.name = f"project-{i}"
            owner.invalidate()
            assert not owner.scene().nodes
        assert owner.revision != before and not owner._cache
        assert owner.index_state == "building"
    finally:
        release.set()
        item.properties.pop("ignored-property")
    qtbot.waitUntil(lambda: owner.index_state == "ready")
    assert observed == ["project-9"]
    assert len(thread_ids) == 2 and caller not in thread_ids
    assert owner._cache["1"].item.name == "project-9"


def test_close_while_worker_returns_cannot_republish_or_restart(mapped, qtbot, monkeypatch):
    owner = mapped.canvas.project_map
    ready, finish = Event(), Event()
    original = indexing.build_index
    published = []
    owner._jobs.ready.connect(lambda epoch, result: published.append(epoch))

    def blocked(data, cache, check):
        result = original(data, cache, check)
        ready.set()
        assert finish.wait(10)
        return result

    monkeypatch.setattr(indexing, "build_index", blocked)
    owner.invalidate()
    assert owner.scene().issues == ("index_pending",)
    try:
        qtbot.waitUntil(ready.is_set, timeout=10000)
        owner.cleanup()
        mapped.canvas.elements_changed_signal.emit()
    finally:
        finish.set()
    qtbot.waitUntil(lambda: owner._jobs._running is None)
    assert owner.index_state == "closed" and not published
    with pytest.raises(ValueError, match="map_closed"):
        owner.scene()


def test_incremental_contributions_and_failed_snapshot_retry(mapped, qtbot, monkeypatch):
    owner = mapped.canvas.project_map
    calls = []
    original = indexing.assignment

    def read(item):
        calls.append(item.id)
        return original(item)

    monkeypatch.setattr(indexing, "assignment", read)
    item = mapped.canvas.elements_cache["1"]
    item.name = "rename"
    owner.invalidate()
    qtbot.waitUntil(lambda: bool(owner.scene().nodes))
    assert calls == ["1"]
    item.properties["cv_compute_binding"] = {"invalid": object()}
    owner.invalidate()
    assert not owner.scene().nodes
    qtbot.waitUntil(lambda: owner.index_state == "failed")
    assert owner.scene().issues == ("index_failed",) and not owner.scene().nodes
    item.properties.pop("cv_compute_binding")
    owner.invalidate()
    qtbot.waitUntil(lambda: bool(owner.scene().nodes))


@pytest.fixture
def track_review(mapped, tmp_path, qtbot):
    canvas = mapped.canvas
    capture = canvas.project_map.capture
    canvas.project_map.cleanup()
    project = tmp_path / "verified.json"
    project.write_text("{}", encoding="utf-8")
    canvas.current_project_file_path = str(project)
    tracks = TemporalMarkupProjectOwner()

    def provider():
        return tracks.resolve(project, project_generation=0, project_history=mapped.history,
                              element_lookup=canvas.elements_cache.get)

    canvas.project_map = owner = CanvasProjectMap(canvas, capture, temporal_owner=tracks, temporal_service=provider)
    mapped.runtime.attach("selector_canvas", canvas)
    canvas.set_image_source(replace(canvas.image_source, frame_ref="movie@r:1"))
    canvas.elements_cache["1"].properties.update(source_properties(canvas))
    canvas.elements_cache["2"].properties["geometry_source_frame_ref"] = "movie@r:2"
    observations = tuple(TemporalTrackObservation(SourceFrameRef("movie", "r", i, pts_ns=10 * i),
                                                  (1, 2, 20, 20)) for i in (1, 2))
    service = provider()
    service.apply_track(TemporalTrack("t", "Test", observations), expected_revision=0)
    session = mapped.runtime.create_tool_session(mapped.request, mapped.context)
    qtbot.waitUntil(lambda: bool(owner.scene().nodes))
    # These frames are on no timeline: the second box is five steps away, along the track.
    owner.present(replace(owner.view, hops=5), owner.revision)
    scene = owner.scene()
    assert not any(e.kind in {"confirmed_member", "same_track"} for e in scene.links)
    number = {row.node.ref: i for i, row in enumerate(scene.nodes)}
    by_ordinal = {row.node.observation.source.source_frame_ordinal: row.node.ref
                  for row in scene.nodes if row.node.observation}
    payload = {"operation": "confirm", "expected_revision": owner.revision,
               "observation": number[by_ordinal[1]], "element": number[Ref("element", "1")]}
    yield SimpleNamespace(owner=owner, service=service, session=session, project=project,
                          observations=observations, by_ordinal=by_ordinal, number=number, payload=payload)
    owner.cleanup()


def test_discarding_one_track_proposal_keeps_other_reviews_until_session_cancel(mapped, track_review):
    owner, session = track_review.owner, track_review.session
    revision, history = owner.revision, mapped.history.stack.count()
    session.invoke("canvas.inspect_project_map", {})
    # Identical requests still have separate review cards and one-use permissions.
    first, second = [session.invoke("canvas.set_track_membership", track_review.payload).proposed_actions[0]
                     for _ in range(2)]
    assert first["preview_token"] != second["preview_token"]
    assert len(owner.proposals) == 2
    remaining = owner.proposals[1]
    mapped.runtime.discard_tool_previews(token=first["preview_token"])
    assert len(owner.proposals) == 1 and owner.proposals[0] is remaining
    assert _accept(mapped.runtime, session.context, first).status == ActionStatus.BLOCKED
    session.cancel()
    assert not owner.proposals
    assert _accept(mapped.runtime, session.context, second).status == ActionStatus.BLOCKED
    assert owner.revision == revision and track_review.service.snapshot().revision == 1
    assert mapped.history.stack.count() == history


def test_expiring_a_review_removes_the_map_overlay_without_an_edit(mapped, track_review, monkeypatch):
    from ai_agent.chat import pending_previews

    owner, session = track_review.owner, track_review.session
    revision = owner.revision
    session.invoke("canvas.inspect_project_map", {})
    proposal = session.invoke("canvas.set_track_membership", track_review.payload).proposed_actions[0]
    assert owner.proposals
    future = pending_previews.monotonic() + pending_previews.PendingToolPreviews.TTL_SECONDS + 1
    monkeypatch.setattr(pending_previews, "monotonic", lambda: future)
    # Registering another review collects expired cards.
    session.invoke("canvas.present_project_map", {"expected_revision": revision, "display": "show"})
    assert not owner.proposals and owner.revision == revision
    assert _accept(mapped.runtime, session.context, proposal).status == ActionStatus.BLOCKED
    assert track_review.service.snapshot().revision == 1


def test_failed_second_scope_check_never_draws_the_proposal(mapped, track_review, monkeypatch):
    adapter = mapped.runtime.action_router.adapters["canvas_project_map"]
    original = adapter._preview_scope
    checks = iter((1, 2))
    monkeypatch.setattr(adapter, "_preview_scope", lambda request, spec: {
        **original(request, spec), "observed_scope": next(checks)})
    request = ActionRequest("canvas.set_track_membership", track_review.payload, context=mapped.context)
    result = mapped.runtime.preview_action(request)
    assert result.status == ActionStatus.BLOCKED and result.error_code == "agent.platform_preview_stale"
    assert not track_review.owner.proposals and track_review.service.snapshot().revision == 1


def test_agent_track_edit_requires_matching_frame_and_review_then_retracts_on_undo(mapped, track_review, qtbot):
    canvas, owner, session = mapped.canvas, track_review.owner, track_review.session
    service, project, observations = track_review.service, track_review.project, track_review.observations
    by_ordinal, number, payload = track_review.by_ordinal, track_review.number, track_review.payload
    action = "canvas.set_track_membership"
    assert session.invoke(action, payload).payload["error_code"] == "agent.canvas.map_read_required"
    read = session.invoke("canvas.inspect_project_map", {}).payload["output"]
    assert read["index_state"] == "ready" and "movie@" not in json.dumps(read)
    assert not session.invoke(action, {**payload, "observation": number[by_ordinal[2]]}).proposed_actions
    assert not owner.proposals
    proposal = session.invoke(action, payload).proposed_actions[0]
    # The map shows what the agent asks the user to confirm, until it is decided.
    assert [(row.kind, row.source, row.target) for row in owner.proposals] == [
        ("membership", by_ordinal[1], Ref("element", "1"))]
    assert service.snapshot().revision == 1
    applied = _accept(mapped.runtime, session.context, proposal)
    assert applied.status == ActionStatus.APPLIED, applied
    assert not owner.proposals
    assert applied.output_payload["track_revision"] == 2
    assert _accept(mapped.runtime, session.context, proposal).status == ActionStatus.BLOCKED
    qtbot.waitUntil(lambda: bool(owner.scene().nodes))
    assert owner.set_membership(by_ordinal[2], Ref("element", "2"), owner.revision) == 3
    qtbot.waitUntil(lambda: bool(owner.scene().nodes))
    assert any(e.kind == "same_track" for e in owner.scene().links)
    assert mapped.history.undo().ok
    qtbot.waitUntil(lambda: bool(owner.scene().nodes))
    assert not any(e.kind == "same_track" for e in owner.scene().links)
    assert mapped.history.redo().ok
    qtbot.waitUntil(lambda: bool(owner.scene().nodes))
    canvas.elements_cache["2"].uuid_val = "replacement"
    owner.invalidate()
    qtbot.waitUntil(lambda: bool(owner.scene().nodes))
    assert "orphaned_membership" in owner.scene().issues
    assert not any(e.kind == "same_track" for e in owner.scene().links)
    owner.set_membership(by_ordinal[2], None, owner.revision)
    assert service.snapshot().tracks[0].observations[1].element_membership is None
    qtbot.waitUntil(lambda: bool(owner.scene().nodes))
    session = mapped.runtime.create_tool_session(mapped.request, mapped.context)
    read = session.invoke("canvas.inspect_project_map", {}).payload["output"]
    number = next(i for i, row in enumerate(owner.scene().nodes) if row.node.ref == by_ordinal[1])
    proposal = session.invoke(action, {"operation": "remove", "observation": number,
                                       "expected_revision": read["revision"]}).proposed_actions[0]
    # A separate writer advances the file with no signal from this project's owner.
    external = TemporalMarkupService(project)
    external.remove_element_membership("t", observations[0].source_frame_ref, element_id="1",
                                       element_uuid=canvas.elements_cache["1"].uuid_val,
                                       expected_revision=service.snapshot().revision)
    assert _accept(mapped.runtime, session.context, proposal).status == ActionStatus.BLOCKED
    assert owner.revision != read["revision"]
    qtbot.waitUntil(lambda: bool(owner.scene().nodes))
    assert not any(e.kind == "confirmed_member" for e in owner.scene().links)
