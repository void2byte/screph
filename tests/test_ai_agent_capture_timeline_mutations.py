from types import SimpleNamespace

from ai_agent.adapters.capture import (
    CaptureAgentAdapter,
    _timeline_selection_summary,
)
from ai_agent.adapters.capture_timeline import (
    CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
    CAPTURE_EDIT_TIMELINE_SELECTION_ACTION,
    CAPTURE_FOCUS_TIMELINE_SELECTION_ACTION,
    CAPTURE_REMOVE_TIMELINE_SELECTION_ACTION,
)
from ai_agent.contracts import ActionRequest, ActionSpec, ActionStatus
from ai_agent import AIAgentRuntime, AgentContextSnapshot


from tests.settings_test_double import MutableSettingsTestDouble

class _Settings(MutableSettingsTestDouble):
    def get_setting(self, _key, default=None, **_kwargs):
        if _key in {"ai_agent.enabled", "ai_agent.workspace.enabled"}:
            return True
        return default


def _entry(selection_id, start, end, *, label="", tags=(), note=""):
    return SimpleNamespace(
        selection_id=selection_id,
        interval=SimpleNamespace(
            start_frame=start,
            end_frame=end,
            normalized_start_frame=start,
            normalized_end_frame=end,
        ),
        source="timeline",
        label=label,
        tags=tuple(tags),
        note=note,
        is_draft=False,
    )


class _CaptureBinding:
    def __init__(self):
        self.controller = self
        self.frame_count = 20
        self.apply_calls = []
        self.temporal_source_service = SimpleNamespace(revision_snapshot=lambda: {
            "timeline_id": "timeline", "timeline_revision": 1, "source_generation": 1})
        self.snapshot = SimpleNamespace(
            selections=(
                _entry("first", 1, 3, label="First", tags=("old",), note="keep"),
                _entry("second", 8, 10, label="Second"),
            ),
            active=_entry("first", 1, 3, label="First", tags=("old",), note="keep"),
        )

    def get_frame_count(self):
        return self.frame_count

    def get_timeline_selection_snapshot(self):
        return self.snapshot

    def apply_timeline_selection_snapshot(self, snapshot):
        self.apply_calls.append(snapshot)
        entries = tuple(
            _entry(
                item["selection_id"],
                item["start_frame"],
                item["end_frame"],
                label=item.get("label", ""),
                tags=item.get("tags", ()),
                note=item.get("note", ""),
            )
            for item in snapshot["selections"]
        )
        active_id = snapshot.get("active_selection_id", "")
        active = next(
            (item for item in entries if item.selection_id == active_id), None
        )
        self.snapshot = SimpleNamespace(selections=entries, active=active)


def _spec(kind):
    return ActionSpec(kind=kind, competence="capture", title=kind)


def test_edit_timeline_selection_preview_apply_and_revert():
    binding = _CaptureBinding()
    adapter = CaptureAgentAdapter(binding)
    request = ActionRequest(
        kind=CAPTURE_EDIT_TIMELINE_SELECTION_ACTION,
        input_payload={"selection_id": "first", "start_frame": 2, "end_frame": 5},
    )

    preview = adapter.preview(request, _spec(request.kind))
    applied = adapter.apply(request, _spec(request.kind))
    reverted = adapter.revert(applied.output_payload["revert_token"])

    assert preview.status is ActionStatus.PREVIEW
    assert preview.requires_confirmation is True
    edited = applied.output_payload["applied_snapshot"]["selections"][0]
    assert (edited["start_frame"], edited["end_frame"]) == (2, 5)
    assert edited["label"] == "First"
    assert edited["tags"] == ["old"]
    assert edited["note"] == "keep"
    assert reverted.status is ActionStatus.APPLIED
    restored = reverted.output_payload["applied_snapshot"]["selections"][0]
    assert (restored["start_frame"], restored["end_frame"]) == (1, 3)


def test_edit_timeline_selection_rejects_overlap_with_other_range():
    binding = _CaptureBinding()
    adapter = CaptureAgentAdapter(binding)

    result = adapter.preview(
        ActionRequest(
            kind=CAPTURE_EDIT_TIMELINE_SELECTION_ACTION,
            input_payload={"selection_id": "first", "start_frame": 6, "end_frame": 9},
        ),
        _spec(CAPTURE_EDIT_TIMELINE_SELECTION_ACTION),
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.timeline_selection_overlaps"


def test_create_timeline_selection_rejects_range_wrapping_existing_selection():
    binding = _CaptureBinding()
    adapter = CaptureAgentAdapter(binding)

    result = adapter.preview(
        ActionRequest(
            kind=CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
            input_payload={"start_frame": 0, "end_frame": 12},
        ),
        _spec(CAPTURE_CREATE_TIMELINE_SELECTION_ACTION),
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.timeline_selection_overlaps"


def test_create_timeline_selection_allocates_an_unused_assistant_id():
    binding = _CaptureBinding()
    binding.snapshot = SimpleNamespace(
        selections=(_entry("agent_sel_2", 8, 10),),
        active=_entry("agent_sel_2", 8, 10),
    )
    adapter = CaptureAgentAdapter(binding)

    result = adapter.preview(
        ActionRequest(
            kind=CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
            input_payload={"start_frame": 12, "end_frame": 13},
        ),
        _spec(CAPTURE_CREATE_TIMELINE_SELECTION_ACTION),
    )

    assert result.status is ActionStatus.PREVIEW
    assert (
        result.preview_payload["selection_after"]["selections"][-1]["selection_id"]
        == "agent_sel_1"
    )

    duplicate = adapter.preview(
        ActionRequest(
            kind=CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
            input_payload={
                "selection_id": "agent_sel_2",
                "start_frame": 12,
                "end_frame": 13,
            },
        ),
        _spec(CAPTURE_CREATE_TIMELINE_SELECTION_ACTION),
    )

    assert duplicate.error_code == "agent.capture.timeline_selection_id_duplicate"


def test_create_timeline_selection_rejects_non_exact_frame_and_boolean_inputs():
    binding = _CaptureBinding()
    adapter = CaptureAgentAdapter(binding)

    fractional = adapter.preview(
        ActionRequest(
            kind=CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
            input_payload={"start_frame": 4.5, "end_frame": 6},
        ),
        _spec(CAPTURE_CREATE_TIMELINE_SELECTION_ACTION),
    )
    boolean = adapter.preview(
        ActionRequest(
            kind=CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
            input_payload={"start_frame": True, "end_frame": 6},
        ),
        _spec(CAPTURE_CREATE_TIMELINE_SELECTION_ACTION),
    )
    replace_type = adapter.preview(
        ActionRequest(
            kind=CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
            input_payload={
                "start_frame": 12,
                "end_frame": 13,
                "replace_existing": "false",
            },
        ),
        _spec(CAPTURE_CREATE_TIMELINE_SELECTION_ACTION),
    )
    negative_number = adapter.preview(
        ActionRequest(
            kind=CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
            input_payload={"start_frame": -1, "end_frame": 6},
        ),
        _spec(CAPTURE_CREATE_TIMELINE_SELECTION_ACTION),
    )
    negative_string = adapter.preview(
        ActionRequest(
            kind=CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
            input_payload={"start_frame": "-1", "end_frame": "6"},
        ),
        _spec(CAPTURE_CREATE_TIMELINE_SELECTION_ACTION),
    )

    assert fractional.error_code == "agent.capture.timeline_selection_range_invalid"
    assert boolean.error_code == "agent.capture.timeline_selection_range_invalid"
    assert (
        replace_type.error_code
        == "agent.capture.timeline_selection_replace_existing_invalid"
    )
    assert negative_number.error_code == "agent.capture.timeline_selection_range_invalid"
    assert negative_string.error_code == "agent.capture.timeline_selection_range_invalid"


def test_create_timeline_selection_blocks_while_an_active_draft_would_be_discarded():
    binding = _CaptureBinding()
    draft = _entry("draft", 4, 5)
    draft.is_draft = True
    binding.snapshot = SimpleNamespace(
        selections=(_entry("first", 1, 3),),
        active=draft,
    )
    adapter = CaptureAgentAdapter(binding)

    result = adapter.preview(
        ActionRequest(
            kind=CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
            input_payload={
                "start_frame": 12,
                "end_frame": 13,
            },
        ),
        _spec(CAPTURE_CREATE_TIMELINE_SELECTION_ACTION),
    )
    applied = adapter.apply(
        ActionRequest(
            kind=CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
            input_payload={"start_frame": 12, "end_frame": 13},
        ),
        _spec(CAPTURE_CREATE_TIMELINE_SELECTION_ACTION),
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.timeline_selection_draft_active"
    assert applied.status is ActionStatus.BLOCKED
    assert applied.error_code == "agent.capture.timeline_selection_draft_active"
    assert binding.apply_calls == []
    assert binding.snapshot.active is draft


def test_edit_timeline_selection_blocks_while_an_active_draft_would_be_discarded():
    binding = _CaptureBinding()
    draft = _entry("draft", 4, 5)
    draft.is_draft = True
    binding.snapshot = SimpleNamespace(
        selections=(_entry("first", 1, 3), _entry("second", 8, 10)),
        active=draft,
    )
    adapter = CaptureAgentAdapter(binding)
    request = ActionRequest(
        kind=CAPTURE_EDIT_TIMELINE_SELECTION_ACTION,
        input_payload={"selection_id": "first", "start_frame": 2, "end_frame": 3},
    )

    preview = adapter.preview(request, _spec(request.kind))
    applied = adapter.apply(request, _spec(request.kind))

    assert preview.status is ActionStatus.BLOCKED
    assert preview.error_code == "agent.capture.timeline_selection_draft_active"
    assert applied.status is ActionStatus.BLOCKED
    assert applied.error_code == "agent.capture.timeline_selection_draft_active"
    assert binding.apply_calls == []
    assert binding.snapshot.active is draft


def test_replace_existing_validates_only_ranges_that_will_survive():
    binding = _CaptureBinding()
    adapter = CaptureAgentAdapter(binding)

    result = adapter.preview(
        ActionRequest(
            kind=CAPTURE_CREATE_TIMELINE_SELECTION_ACTION,
            input_payload={
                "selection_id": "first",
                "start_frame": 1,
                "end_frame": 3,
                "replace_existing": True,
            },
        ),
        _spec(CAPTURE_CREATE_TIMELINE_SELECTION_ACTION),
    )

    assert result.status is ActionStatus.PREVIEW
    assert result.preview_payload["selection_after"] == {
        "selections": [
            {
                "selection_id": "first",
                "start_frame": 1,
                "end_frame": 3,
                "source": "agent",
                "label": "",
                "tags": [],
                "note": "",
            }
        ],
        "active_selection_id": "first",
    }


def test_remove_active_timeline_selection_focuses_last_remaining_range():
    binding = _CaptureBinding()
    adapter = CaptureAgentAdapter(binding)
    request = ActionRequest(
        kind=CAPTURE_REMOVE_TIMELINE_SELECTION_ACTION,
        input_payload={"selection_id": "first"},
    )

    applied = adapter.apply(request, _spec(request.kind))

    assert applied.status is ActionStatus.APPLIED
    assert [
        item["selection_id"]
        for item in applied.output_payload["applied_snapshot"]["selections"]
    ] == ["second"]
    assert applied.output_payload["applied_snapshot"]["active_selection_id"] == "second"


def test_focus_timeline_selection_changes_only_active_id():
    binding = _CaptureBinding()
    adapter = CaptureAgentAdapter(binding)
    request = ActionRequest(
        kind=CAPTURE_FOCUS_TIMELINE_SELECTION_ACTION,
        input_payload={"selection_id": "second"},
    )

    applied = adapter.apply(request, _spec(request.kind))

    assert applied.status is ActionStatus.APPLIED
    snapshot = applied.output_payload["applied_snapshot"]
    assert snapshot["active_selection_id"] == "second"
    assert len(snapshot["selections"]) == 2


def test_revert_timeline_selection_blocks_after_an_external_change():
    binding = _CaptureBinding()
    adapter = CaptureAgentAdapter(binding)
    request = ActionRequest(
        kind=CAPTURE_EDIT_TIMELINE_SELECTION_ACTION,
        input_payload={"selection_id": "first", "start_frame": 2, "end_frame": 5},
    )
    applied = adapter.apply(request, _spec(request.kind))
    binding.apply_timeline_selection_snapshot(
        {
            "selections": [
                {
                    "selection_id": "first",
                    "start_frame": 3,
                    "end_frame": 5,
                    "source": "timeline",
                    "label": "First",
                    "tags": ["old"],
                    "note": "keep",
                },
                {
                    "selection_id": "second",
                    "start_frame": 8,
                    "end_frame": 10,
                    "source": "timeline",
                    "label": "Second",
                    "tags": [],
                    "note": "",
                },
            ],
            "active_selection_id": "first",
        }
    )

    reverted = adapter.revert(applied.output_payload["revert_token"])

    assert reverted.status is ActionStatus.BLOCKED
    assert reverted.error_code == "agent.capture.revert_timeline_selection_stale"
    assert binding.snapshot.selections[0].interval.start_frame == 3


def test_revert_timeline_selection_blocks_after_a_new_draft_begins():
    binding = _CaptureBinding()
    adapter = CaptureAgentAdapter(binding)
    request = ActionRequest(
        kind=CAPTURE_EDIT_TIMELINE_SELECTION_ACTION,
        input_payload={"selection_id": "first", "start_frame": 2, "end_frame": 5},
    )
    applied = adapter.apply(request, _spec(request.kind))
    draft = _entry("draft", 6, 7)
    draft.is_draft = True
    binding.snapshot = SimpleNamespace(
        selections=binding.snapshot.selections,
        active=draft,
    )
    apply_count = len(binding.apply_calls)

    reverted = adapter.revert(applied.output_payload["revert_token"])

    assert reverted.status is ActionStatus.BLOCKED
    assert reverted.error_code == "agent.capture.timeline_selection_draft_active"
    assert len(binding.apply_calls) == apply_count
    assert binding.snapshot.active is draft


def test_revert_timeline_selection_blocks_after_user_clears_active_focus():
    binding = _CaptureBinding()
    adapter = CaptureAgentAdapter(binding)
    request = ActionRequest(
        kind=CAPTURE_FOCUS_TIMELINE_SELECTION_ACTION,
        input_payload={"selection_id": "second"},
    )
    applied = adapter.apply(request, _spec(request.kind))
    assert applied.status is ActionStatus.APPLIED
    binding.snapshot = SimpleNamespace(
        selections=binding.snapshot.selections,
        active=None,
    )
    apply_count = len(binding.apply_calls)

    reverted = adapter.revert(applied.output_payload["revert_token"])

    assert reverted.status is ActionStatus.BLOCKED
    assert reverted.error_code == "agent.capture.revert_timeline_selection_stale"
    assert len(binding.apply_calls) == apply_count
    assert binding.snapshot.active is None


def test_revert_timeline_selection_rejects_a_token_without_expected_state():
    binding = _CaptureBinding()
    adapter = CaptureAgentAdapter(binding)

    result = adapter.revert(
        {
            "kind": CAPTURE_EDIT_TIMELINE_SELECTION_ACTION,
            "snapshot": {"selections": [], "active_selection_id": ""},
        }
    )

    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.capture.invalid_revert_token_snapshot"


def test_timeline_mutation_requires_existing_selection_id():
    binding = _CaptureBinding()
    adapter = CaptureAgentAdapter(binding)

    result = adapter.preview(
        ActionRequest(
            kind=CAPTURE_REMOVE_TIMELINE_SELECTION_ACTION,
            input_payload={"selection_id": "missing"},
        ),
        _spec(CAPTURE_REMOVE_TIMELINE_SELECTION_ACTION),
    )

    assert result.status is ActionStatus.BLOCKED
    assert result.error_code == "agent.capture.timeline_selection_not_found"


def test_runtime_routes_timeline_remove_from_context():
    runtime = AIAgentRuntime(settings_manager=_Settings())
    runtime.attach("capture", _CaptureBinding())
    context = AgentContextSnapshot(
        source="capture",
        competence="capture",
        metadata={"selection_id": "first"},
    )

    response = runtime.accept_user_task(
        "удали timeline selection",
        source="capture",
        context=context,
    )

    assert response.proposed_actions[0].kind == CAPTURE_REMOVE_TIMELINE_SELECTION_ACTION


def test_timeline_selection_summary_does_not_double_count_committed_active_range():
    binding = _CaptureBinding()

    summary = _timeline_selection_summary(binding, binding.controller)

    assert summary["selection_count"] == 2
    assert summary["selected_frame_count"] == 6


def test_timeline_selection_summary_excludes_draft_active_range():
    binding = _CaptureBinding()
    binding.snapshot = SimpleNamespace(
        selections=binding.snapshot.selections,
        active=SimpleNamespace(
            selection_id="draft",
            interval=SimpleNamespace(
                start_frame=12,
                end_frame=15,
                normalized_start_frame=12,
                normalized_end_frame=15,
            ),
            source="timeline",
            label="",
            tags=(),
            note="",
            is_draft=True,
        ),
    )

    summary = _timeline_selection_summary(binding, binding.controller)

    assert summary["selection_count"] == 2
    assert summary["selected_frame_count"] == 6
