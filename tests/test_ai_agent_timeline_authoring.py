from dataclasses import replace

import pytest
from PySide6.QtGui import QPixmap

from ai_agent.action_registry import build_default_action_registry
from ai_agent.adapters.capture import CaptureAgentAdapter
from ai_agent.adapters.timeline_authoring import TimelineAuthoringAgentAdapter
from ai_agent.contracts import ActionRequest, ActionStatus
from screen_selector.capture.application.temporal_source_service import CaptureTemporalSourceService
from screen_selector.capture.domain.frame_manager import FrameManager
from tests.test_ai_agent_capture_timeline_mutations import _CaptureBinding


@pytest.fixture
def timeline(qtbot):
    binding = _CaptureBinding()
    original_apply = binding.apply_timeline_selection_snapshot
    def apply_snapshot(snapshot):
        original_apply(snapshot)
        for entry, payload in zip(binding.snapshot.selections, snapshot["selections"]):
            entry.source = payload["source"]
    binding.apply_timeline_selection_snapshot = apply_snapshot
    manager = FrameManager()
    binding.temporal_source_service = CaptureTemporalSourceService(manager)
    capture = CaptureAgentAdapter(binding)
    adapter = TimelineAuthoringAgentAdapter(capture)
    registry = build_default_action_registry()
    read = registry.get("capture.inspect_timeline")
    change = registry.get("capture.author_timeline_selection")
    return binding, manager, capture, adapter, read, change


def test_timeline_preview_is_bound_to_source_and_apply_token_is_one_use(timeline):
    binding, manager, capture, adapter, read, change = timeline
    snapshot = adapter.apply(ActionRequest(read.kind), read).output_payload
    request = ActionRequest(change.kind, input_payload={"operation": "create", "start_frame": 13,
                            "end_frame": 16, "label": "Verification", "expected_revision": snapshot["revision"]})
    preview = adapter.preview(request, change)
    assert preview.status == ActionStatus.PREVIEW
    assert len(capture._preview_targets) == 1
    assert preview.preview_token not in capture._preview_targets
    frame = QPixmap(12, 8)
    frame.fill()
    manager.add_frame(frame)
    stale = adapter.apply(replace(request, preview_token=preview.preview_token), change)
    assert stale.status == ActionStatus.BLOCKED and not binding.apply_calls
    assert not adapter._pending and not capture._preview_targets and not capture._previews._pending
    snapshot = adapter.apply(ActionRequest(read.kind), read).output_payload
    request = replace(request, input_payload={**request.input_payload, "expected_revision": snapshot["revision"]})
    preview = adapter.preview(request, change)
    approved = replace(request, confirmed=True, preview_token=preview.preview_token)
    applied = adapter.apply(approved, change)
    assert applied.status == ActionStatus.APPLIED and len(binding.apply_calls) == 1
    created = next(entry for entry in binding.snapshot.selections if entry.label == "Verification")
    assert (created.interval.start_frame, created.interval.end_frame) == (13, 16)
    assert applied.output_payload["verification"]["revision"] != snapshot["revision"]
    assert not adapter._pending and not capture._preview_targets and not capture._previews._pending
    assert adapter.apply(approved, change).status == ActionStatus.BLOCKED
    assert len(binding.apply_calls) == 1
    revert = capture.revert(applied.output_payload["revert_token"])
    assert revert.status == ActionStatus.APPLIED
    assert len(binding.snapshot.selections) == 2


@pytest.mark.parametrize("rejection", ["discard", "arguments", "revision", "owner_missing"])
def test_rejected_outer_timeline_preview_revokes_capture_token(timeline, rejection):
    binding, _, capture, adapter, read, change = timeline
    snapshot = adapter.apply(ActionRequest(read.kind), read).output_payload
    request = ActionRequest(change.kind, input_payload={
        "operation": "create", "start_frame": 13, "end_frame": 16,
        "label": "Rejected", "expected_revision": snapshot["revision"],
    })
    preview = adapter.preview(request, change)
    assert preview.status == ActionStatus.PREVIEW
    child_token, = capture._preview_targets
    assert child_token != preview.preview_token
    approved = replace(request, confirmed=True, preview_token=preview.preview_token)
    if rejection == "discard":
        adapter.discard_preview_token(preview.preview_token)
    elif rejection == "arguments":
        approved = replace(approved, input_payload={**request.input_payload, "label": "Changed"})
    elif rejection == "revision":
        approved = replace(approved, input_payload={**request.input_payload, "expected_revision": "0" * 64})
    else:
        capture.capture_widget = None
    rejected = adapter.apply(approved, change)
    assert rejected.status in {ActionStatus.BLOCKED, ActionStatus.FAILED}
    assert not binding.apply_calls
    assert not adapter._pending and not capture._preview_targets and not capture._previews._pending
    capture.capture_widget = binding
    # Revocation covers Capture's own one-use lease, not just the outer map.
    child = replace(request, kind="capture.create_timeline_selection", confirmed=True,
                    preview_token=child_token, input_payload={
                        key: value for key, value in request.input_payload.items()
                        if key not in {"operation", "expected_revision"}})
    child_spec = replace(change, kind=child.kind, adapter_key="capture")
    stale = capture.apply(child, child_spec)
    assert stale.status == ActionStatus.BLOCKED
    assert stale.error_code == "agent.capture.preview_stale"
    assert not binding.apply_calls
    # A rejected outer proposal is never revived after restoring the owner.
    assert adapter.apply(replace(request, confirmed=True, preview_token=preview.preview_token), change).status == ActionStatus.BLOCKED
