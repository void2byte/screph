"""Dataset workflow tools exercise real SQLite stores, panels and external MCP."""

from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import pytest
from jsonschema import Draft202012Validator, ValidationError

from ai_agent.adapters.learning_workspace import LearningWorkspaceAgentAdapter, learning_workspace_specs
from ai_agent.contracts import ActionRequest, ActionRiskLevel, ActionStatus
from ai_agent.external.client import ScrephClient
from ai_agent.external.session import ExternalAgentSession
from learning_data import ReviewState
from learning_workspace.sample_model import ImageSampleListModel, detection_sample_status, segmentation_sample_status
from tests.test_learning_plugin_ports import classification, _owner, _DatasetSignals
from tests.test_learning_detection_store import _store as detection_store
from tests.test_learning_segmentation_store import _store as segmentation_store
from tests.test_ai_agent_element_commands import commands
from tests.test_agent_external_session import isolated_external_environment, payload, remote, drain


def _spec(kind):
    return next(item for item in learning_workspace_specs() if item.kind == kind)


def _adapter(owner):
    host = SimpleNamespace(learning_workspace=owner)
    return LearningWorkspaceAgentAdapter(host), host


def _request(kind, arguments, *, context=None):
    return ActionRequest(kind, arguments, context=context, request_id=uuid4().hex)


def _inspect(adapter):
    result = adapter.apply(_request("learning.inspect_dataset", {}), _spec("learning.inspect_dataset"))
    assert result.status is ActionStatus.APPLIED, result
    return result.output_payload


def _binding(adapter):
    inspected = _inspect(adapter)
    return {"dataset_ref": inspected["dataset_ref"], "expected_revision": inspected["revision"]}


def _prepare(adapter, kind="learning.set_samples_excluded", **values):
    arguments = {**_binding(adapter), "sample_ids": ["sample:0001"], **values}
    if kind == "learning.set_samples_excluded":
        arguments.setdefault("excluded", True)
    action = _request(kind, arguments)
    preview = adapter.preview(action, _spec(kind))
    assert preview.status is ActionStatus.PREVIEW, preview
    assert preview.requires_confirmation and preview.preview_token
    return replace(action, confirmed=True, preview_token=preview.preview_token), preview


def test_learning_workflow_schemas_are_finite_and_reviewed():
    specs = learning_workspace_specs()
    assert len(specs) == 6
    for spec in specs:
        Draft202012Validator.check_schema(spec.input_schema)
        assert spec.input_schema["additionalProperties"] is False
        assert not {"path", "image", "training", "provider", "plugin_id"} & set(spec.input_schema["properties"])
        if spec.kind.startswith("learning.set_"):
            assert spec.permission_required and spec.risk_level is ActionRiskLevel.MEDIUM
    schema = _spec("learning.set_samples_excluded").input_schema
    with pytest.raises(ValidationError):
        Draft202012Validator(schema).validate({"dataset_ref": "a" * 32, "expected_revision": 1,
            "sample_ids": ["sample:0001"], "excluded": 1})


def test_inspect_classes_and_pages_are_bound_sanitized_metadata(classification):
    owner, _, store, _ = classification
    adapter, _ = _adapter(owner)
    inspected = _inspect(adapter)
    assert inspected["draft_id"] == store.draft_id
    assert inspected["workflow"]["scope"] == "current_dataset"
    assert inspected["workflow"]["operations"] == ["excluded", "review", "label"]
    binding = {"dataset_ref": inspected["dataset_ref"], "expected_revision": inspected["revision"]}
    classes = adapter.apply(_request("learning.list_dataset_classes", binding), _spec("learning.list_dataset_classes"))
    assert classes.output_payload["classes"][0]["class_id"] == "class:cat"
    first = adapter.apply(_request("learning.list_dataset_samples", {**binding, "limit": 1}),
                          _spec("learning.list_dataset_samples"))
    row = first.output_payload["samples"][0]
    assert not {"path", "source_ref", "artifact_ref", "original_name", "pixels"} & set(row)
    second = adapter.apply(_request("learning.list_dataset_samples", {**binding, "limit": 1,
        "after_ordinal": first.output_payload["next_after_ordinal"]}), _spec("learning.list_dataset_samples"))
    assert second.output_payload["samples"][0]["sample_id"] != row["sample_id"]
    store.set_review_state(("sample:0002",), ReviewState.NEEDS_REVIEW, expected_revision=store.revision)
    assert adapter.apply(_request("learning.list_dataset_samples", binding),
                         _spec("learning.list_dataset_samples")).status is ActionStatus.BLOCKED


def test_classification_label_is_reviewed_and_uses_real_panel_history(classification):
    owner, _, store, panel = classification
    adapter, _ = _adapter(owner)
    before = store.revision
    action, preview = _prepare(adapter, "learning.set_sample_labels", class_id="class:cat")
    assert store.revision == before and store.get_sample("sample:0001").state.label_id is None
    assert preview.preview_payload["before"][0]["state"]["label_id"] is None
    applied = adapter.apply(action, _spec(action.kind))
    assert applied.status is ActionStatus.APPLIED, applied
    assert applied.output_payload["changed_count"] == 1 and applied.output_payload["revision"] == store.revision
    assert store.get_sample("sample:0001").state.label_id == "class:cat"
    assert store.get_sample("sample:0001").state.review_state is not ReviewState.APPROVED
    assert panel.undo_stack.count() == 1
    panel.undo_stack.undo()
    assert store.get_sample("sample:0001").state.label_id is None
    assert adapter.apply(action, _spec(action.kind)).error_code == "agent.learning.preview_expired"


@pytest.mark.parametrize("kind,values,state_key,expected", [
    ("learning.set_samples_excluded", {"excluded": True}, "excluded", True),
    ("learning.set_samples_review", {"review_state": "needs_review"}, "review_state", "needs_review"),
])
def test_classification_workflow_returns_actual_store_acknowledgement(classification, kind, values, state_key, expected):
    owner, _, store, panel = classification
    adapter, _ = _adapter(owner)
    action, _ = _prepare(adapter, kind, **values)
    result = adapter.apply(action, _spec(kind))
    assert result.status is ActionStatus.APPLIED, result
    actual = getattr(store.get_sample("sample:0001").state, state_key)
    assert (actual.value if hasattr(actual, "value") else actual) == expected
    assert result.output_payload["samples"][0]["state"][state_key] == expected
    assert panel.undo_stack.count() == 1


@pytest.mark.parametrize("change", ["revision", "dataset", "projection", "mode", "locked", "host", "scope"])
def test_workflow_confirmation_rechecks_dataset_revision_and_selection(classification, change, tmp_path):
    owner, _, store, _ = classification
    owner._scope_root = tmp_path
    adapter, host = _adapter(owner)
    action, _ = _prepare(adapter)
    if change == "revision":
        store.set_review_state(("sample:0002",), ReviewState.NEEDS_REVIEW, expected_revision=store.revision)
    elif change == "dataset":
        owner.current_store = None
    elif change == "projection":
        owner._program_mode_projection_revision += 1
    elif change == "mode":
        owner.mode = "restricted"
    elif change == "locked":
        owner.locked = True
    elif change == "host":
        host.learning_workspace = object()
    else:
        owner._scope_root = tmp_path / "another-project"
    result = adapter.apply(action, _spec(action.kind))
    assert result.status is ActionStatus.BLOCKED, result
    assert not store.get_sample("sample:0001").state.excluded
    assert adapter.apply(action, _spec(action.kind)).error_code == "agent.learning.preview_expired"


@pytest.mark.parametrize("change", ["request", "context", "arguments", "unconfirmed"])
def test_preview_cannot_be_replayed_into_another_request_or_context(classification, change):
    from ai_agent.contracts import AgentContextSnapshot

    owner, _, store, _ = classification
    adapter, _ = _adapter(owner)
    action, _ = _prepare(adapter)
    if change == "request":
        action = replace(action, request_id="another-task")
    elif change == "context":
        action = replace(action, context=AgentContextSnapshot(source="another-task"))
    elif change == "arguments":
        action = replace(action, input_payload={**action.input_payload, "excluded": False})
    else:
        action = replace(action, confirmed=False)
    assert adapter.apply(action, _spec(action.kind)).status is ActionStatus.BLOCKED
    assert not store.get_sample("sample:0001").state.excluded
    assert adapter.apply(action, _spec(action.kind)).error_code == "agent.learning.preview_expired"


def test_post_commit_projection_exception_is_failed_unknown_not_retryable_block(classification, monkeypatch):
    owner, _, store, panel = classification
    adapter, _ = _adapter(owner)
    action, _ = _prepare(adapter)

    def projection_error(*args):
        raise RuntimeError("UI refresh failed after the store mutation")

    monkeypatch.setattr(panel, "_push_change", projection_error)
    result = adapter.apply(action, _spec(action.kind))
    assert result.status is ActionStatus.FAILED
    assert result.error_code == "agent.learning.execution_outcome_unknown"
    assert store.get_sample("sample:0001").state.excluded
    assert "changed_count" not in result.output_payload
    assert adapter.apply(action, _spec(action.kind)).error_code == "agent.learning.preview_expired"


@pytest.mark.parametrize("factory,status", [(detection_store, detection_sample_status),
                                            (segmentation_store, segmentation_sample_status)])
def test_detection_segmentation_workflow_and_atomic_rejection(qtbot, tmp_path, factory, status):
    store = factory(tmp_path)
    model = ImageSampleListModel(status_text=status)
    model.bind(store, None)
    signals = _DatasetSignals()
    panel = SimpleNamespace(_store=store, model=model, refresh_summary=store.summary,
                            dataset_changed=signals.dataset_changed)
    owner, _ = _owner(store, panel)
    adapter, _ = _adapter(owner)
    try:
        action, _ = _prepare(adapter)
        applied = adapter.apply(action, _spec(action.kind))
        assert applied.status is ActionStatus.APPLIED, applied
        assert store.get_sample("sample:0001").state.excluded
        assert model.sample_at(model.index(0)).state.excluded
        review, _ = _prepare(adapter, "learning.set_samples_review", review_state="needs_review")
        assert adapter.apply(review, _spec(review.kind)).status is ActionStatus.APPLIED
        assert store.get_sample("sample:0001").state.review_state.value == "needs_review"
        invalid = _request("learning.set_sample_labels", {**_binding(adapter),
            "sample_ids": ["sample:0001"], "class_id": "class:cat"})
        assert adapter.preview(invalid, _spec(invalid.kind)).status is ActionStatus.BLOCKED
        disposition = type(store.get_sample("sample:0001").state.disposition)
        store.set_scene_disposition("sample:0001", disposition("empty"), expected_revision=store.revision)
        revision = store.revision
        before = [store.get_sample(identity).state for identity in ("sample:0001", "sample:0002")]
        # Include an incomplete second sample, so the actual SQLite savepoint
        # must roll back the already processed first sample and revision.
        arguments = {**_binding(adapter), "sample_ids": ["sample:0001", "sample:0002"], "review_state": "approved"}
        action = _request("learning.set_samples_review", arguments)
        preview = adapter.preview(action, _spec(action.kind))
        assert preview.status is ActionStatus.PREVIEW
        action = replace(action, confirmed=True, preview_token=preview.preview_token)
        rejected = adapter.apply(action, _spec(action.kind))
        assert rejected.status is ActionStatus.FAILED and "changed_count" not in rejected.output_payload
        assert store.revision == revision
        assert [store.get_sample(identity).state for identity in ("sample:0001", "sample:0002")] == before
    finally:
        model.bind(None, None)
        store.close()


def test_external_client_reads_and_reviews_actual_dataset_without_plugin_lease(classification, commands, qtbot, tmp_path):
    owner, plugin, store, _ = classification
    owner.active = False
    with pytest.raises(RuntimeError, match="inactive"):
        plugin.snapshot()
    adapter, _ = _adapter(owner)
    router = commands.runtime.action_router
    for spec in learning_workspace_specs():
        if router.registry.get(spec.kind) is None:
            router.registry.register(spec)
    router.adapters[adapter.key] = adapter
    session = ExternalAgentSession(commands.runtime, status_provider=lambda: {"phase": "running"})
    session.begin_turn(replace(commands.request, text="Read the selected dataset, then prepare its reviewed label."), commands.context)
    session.open(tmp_path / "external-learning")
    try:
        qtbot.waitUntil(lambda: session.bundle is not None, timeout=30000)
        client = ScrephClient(session.bundle.connection_path)

        def call(name, arguments):
            return payload(remote(qtbot, lambda: client.call(name, arguments)))

        assert call("agent.use_competence", {"competence": "model_training"})["status"] == "applied"
        inspected = call("learning.inspect_dataset", {})["output"]
        binding = {"dataset_ref": inspected["dataset_ref"], "expected_revision": inspected["revision"]}
        assert call("learning.list_dataset_classes", binding)["output"]["classes"][0]["class_id"] == "class:cat"
        assert len(call("learning.list_dataset_samples", {**binding, "limit": 1})["output"]["samples"]) == 1
        prepared = call("learning.set_sample_labels", {**binding, "sample_ids": ["sample:0001"], "class_id": "class:cat"})
        assert prepared["status"] == "preview" and store.get_sample("sample:0001").state.label_id is None
        proposal = session.service.proposals[0]
        action = ActionRequest(proposal["kind"], proposal["input_payload"], commands.context,
            confirmed=True, request_id=proposal["action_id"], preview_token=proposal["preview_token"])
        applied = commands.runtime.apply_action(action)
        assert applied.status is ActionStatus.APPLIED, applied
        assert applied.output_payload["draft_id"] == store.draft_id
        assert applied.output_payload["samples"][0]["state"]["label_id"] == "class:cat"
        assert store.get_sample("sample:0001").state.label_id == "class:cat"
        session.begin_turn(replace(commands.request, request_id="fresh-learning-turn",
            text="Inspect the current dataset again."), commands.context)
        call("agent.use_competence", {"competence": "model_training"})
        previous_turn = call("learning.list_dataset_samples", binding)
        assert previous_turn["status"] == "blocked" and previous_turn["error_code"] == "learning.read_required"
        inspected = call("learning.inspect_dataset", {})["output"]
        current = {"dataset_ref": inspected["dataset_ref"], "expected_revision": inspected["revision"]}
        owner.current_store = None
        stale = call("learning.set_samples_excluded", {**current, "sample_ids": ["sample:0001"], "excluded": True})
        assert stale["status"] == "blocked" and not session.service.proposals
        assert not store.get_sample("sample:0001").state.excluded
    finally:
        drain(qtbot, session)
