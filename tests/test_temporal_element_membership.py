from dataclasses import replace
import json

import pytest

from screen_selector.capture.domain.temporal_identity import SourceFrameRef
from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref
from screen_selector.selector.application.temporal_markup_service import (
    TemporalMarkupProjectOwner,
    TemporalMarkupRevisionConflict,
    TemporalMarkupService,
    build_temporal_markup_project_ref,
    read_temporal_markup_project_payload,
)
from screen_selector.selector.application.temporal_track_batch_apply import (
    TemporalTrackBatchApplyService,
    TemporalTrackBatchProposal,
    TemporalTrackBatchProposalItem,
)
from screen_selector.selector.application.undo.project_undo_service import ProjectUndoService
from screen_selector.selector.domain.models import ScreenElement
from screen_selector.selector.domain.temporal_markup import (
    TemporalElementMembership,
    TemporalTrack,
    TemporalTrackObservation,
)


def _observation(frame):
    return TemporalTrackObservation(SourceFrameRef("asset", "rev", frame, pts_ns=100 * frame), (1, 2, 20, 20))


def _element(element_id, frame, *, uuid=None):
    # All rectangles coincide, including the two different identities at a crossing.
    return ScreenElement(1, 2, 21, 22, id=element_id, uuid_val=uuid or f"uuid-{element_id}",
                         properties={"geometry_source_frame_ref": f"asset@rev:{frame}"})


def _confirm(service, track, observation, element, revision=None):
    return service.confirm_element_membership(
        track, observation.source_frame_ref, element_id=element.id, element_uuid=element.uuid_val,
        expected_revision=service.snapshot().revision if revision is None else revision,
    )


def _remove(service, track, observation, element, revision=None):
    return service.remove_element_membership(
        track, observation.source_frame_ref, element_id=element.id, element_uuid=element.uuid_val,
        expected_revision=service.snapshot().revision if revision is None else revision,
    )


def _members(snapshot):
    return {
        (track.track_id, observation.source_frame_ref.source_frame_ordinal): observation.element_membership.element_id
        for track in snapshot.tracks for observation in track.observations if observation.element_membership is not None
    }


def test_confirm_two_crossing_tracks_split_merge_undo_reopen(tmp_path):
    path = tmp_path / "project.json"
    path.write_text("{}", encoding="utf-8")
    observations = (_observation(0), _observation(1))
    a0, a1, b0, b1 = (_element(name, frame) for name, frame in (("a0", 0), ("a1", 1), ("b0", 0), ("b1", 1)))
    elements = {item.id: item for item in (a0, a1, b0, b1)}
    history = ProjectUndoService(project_generation=1)
    owner = TemporalMarkupProjectOwner()
    changes = []
    unsubscribe = owner.subscribe(changes.append)
    service = owner.resolve(path, project_generation=1, project_history=history, element_lookup=elements.get)
    service.apply_tracks((TemporalTrack("a", "A", observations), TemporalTrack("b", "B", observations)), expected_revision=0)
    for track, element, observation in (("a", a0, observations[0]), ("a", a1, observations[1]),
                                        ("b", b0, observations[0]), ("b", b1, observations[1])):
        _confirm(service, track, observation, element)
    original = service.snapshot()
    assert _members(original) == {("a", 0): "a0", ("a", 1): "a1", ("b", 0): "b0", ("b", 1): "b1"}
    assert original.tracks[0].observations[1].source == "cv_candidate"
    assert original.tracks[0].observations[1].matches_element(a1.id, a1.uuid_val, parse_source_frame_ref("asset@rev:1"))
    assert _confirm(service, "a", observations[0], a0) == original
    assert history.stack.count() == 5

    with pytest.raises(ValueError, match="confirmed element"):
        service.merge_tracks("a", "b", expected_revision=original.revision, overlap_policy="prefer_primary")
    split = service.split_track("a", 1, "right", expected_revision=original.revision)
    assert _members(split) == {("a", 0): "a0", ("right", 1): "a1", ("b", 0): "b0", ("b", 1): "b1"}
    assert history.undo().ok
    assert _members(service.snapshot()) == _members(original)
    assert history.redo().ok
    assert _members(service.snapshot()) == _members(split)
    merged = service.merge_tracks("a", "right", expected_revision=service.snapshot().revision)
    assert _members(merged) == _members(original)
    renamed = service.reassign_track_id("a", "renamed", expected_revision=merged.revision)
    assert _members(renamed)[("renamed", 0)] == "a0"

    removed = _remove(service, "renamed", observations[0], a0)
    assert ("renamed", 0) not in _members(removed)
    assert history.undo().ok
    assert _members(service.snapshot()) == _members(renamed)
    assert history.redo().ok
    assert changes[-1].revision == removed.revision + 2
    reopened = TemporalMarkupService(path).snapshot()
    assert reopened == changes[-1]
    assert _members(reopened) == _members(removed)
    data = service.path.read_bytes()
    project_payload = {"temporal_markup": build_temporal_markup_project_ref(path, data)}
    assert read_temporal_markup_project_payload(project_payload, path) == data
    owner.clear()
    size = len(changes)
    _confirm(service, "renamed", observations[0], a0)
    assert len(changes) == size
    unsubscribe()


def test_membership_rejects_stale_duplication_rebinding_and_cv_forgery(tmp_path):
    service = TemporalMarkupService(tmp_path / "project.json")
    first, second = _observation(0), _observation(1)
    a, b = _element("a", 0), _element("b", 1)
    elements = {item.id: item for item in (a, b)}
    service.bind_element_lookup(elements.get)
    start = service.apply_tracks((TemporalTrack("a", "A", (first, second)), TemporalTrack("b", "B", (first, second))),
                                 expected_revision=0)
    with pytest.raises(ValueError, match="another source frame"):
        _confirm(service, "a", first, b)
    linked = _confirm(service, "a", first, a)
    with pytest.raises(TemporalMarkupRevisionConflict):
        _confirm(service, "b", second, b, start.revision)
    with pytest.raises(ValueError, match="only one temporal observation"):
        _confirm(service, "b", first, a)
    same_frame = _element("c", 0)
    elements[same_frame.id] = same_frame
    with pytest.raises(ValueError, match="before replacing"):
        _confirm(service, "a", first, same_frame)
    with pytest.raises(ValueError, match="explicit temporal command"):
        service.apply_track(start.tracks[0], expected_revision=linked.revision)
    forged = start.tracks[1].with_observation(replace(first, element_membership=TemporalElementMembership("c", "uuid-c")))
    with pytest.raises(ValueError, match="explicit temporal command"):
        service.apply_tracks((forged,), expected_revision=linked.revision)
    with pytest.raises(ValueError, match="CV candidate"):
        TemporalTrackBatchProposalItem("candidate", "decision", forged)
    assert service.snapshot() == linked

    # The same element id with a new UUID cannot inherit the old confirmation.
    elements[a.id] = _element(a.id, 0, uuid="replacement")
    membership_observation = linked.tracks[0].observations[0]
    assert not membership_observation.matches_element(a.id, "replacement", first.source_frame_ref)
    with pytest.raises(LookupError, match="identity changed"):
        _confirm(service, "a", first, a)
    with pytest.raises(ValueError, match="only one temporal observation"):
        _confirm(service, "b", first, elements[a.id])
    with pytest.raises(LookupError):
        _remove(service, "a", first, elements[a.id])
    _remove(service, "a", first, a)
    assert _members(_confirm(service, "b", first, elements[a.id])) == {("b", 0): "a"}


def test_cv_review_preserves_confirmed_observation_and_sidecar_rejects_duplicate(tmp_path):
    service = TemporalMarkupService(tmp_path / "project.json")
    first, second = _observation(0), _observation(1)
    element = _element("a", 0)
    service.bind_element_lookup({element.id: element}.get)
    service.apply_track(TemporalTrack("track", "Object", (first, second)), expected_revision=0)
    linked = _confirm(service, "track", first, element)
    # A new reviewed CV run only observed the second frame. The manually confirmed
    # observation must survive unchanged, independently of its candidate geometry.
    proposed = TemporalTrack("track", "Object", (second,), source_run_id="run")
    proposal = TemporalTrackBatchProposal("run", "sha256:" + "a" * 64,
                                         (TemporalTrackBatchProposalItem("candidate", "decision", proposed),))
    batch = TemporalTrackBatchApplyService(service)
    plan = batch.preview(proposal)
    assert plan.preview.protected_manual_count == 1
    updated = batch.commit(plan)
    assert updated.tracks[0].observations[0] == linked.tracks[0].observations[0]
    assert _members(updated) == {("track", 0): "a"}
    state = service.set_observation_state("track", first.source_frame_ref, "occluded", expected_revision=updated.revision)
    assert _members(state) == _members(updated)
    manual = service.upsert_keyframe("track", replace(first, bbox=(4, 5, 6, 7)), expected_revision=state.revision)
    assert _members(manual) == _members(state)

    payload = json.loads(service.path.read_text(encoding="utf-8"))
    duplicate = dict(payload["tracks"][0], track_id="duplicate")
    payload["tracks"].append(duplicate)
    service.path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="only one temporal observation"):
        service.snapshot()
