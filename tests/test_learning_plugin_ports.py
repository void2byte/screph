"""Real SQLite mutations/history and owner policy, with no train/model work."""
from types import MethodType, SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from learning_data import ImageClassDefinition, ReviewState, DetectionContentConflict, SegmentationContentConflict
from learning_workspace.classification_panel import ClassificationDatasetPanel
from learning_workspace.coordinator import LearningWorkspaceCoordinator
from learning_workspace.plugin_ports import build_plugin_services
from learning_workspace.sample_model import ImageSampleListModel, detection_sample_status, segmentation_sample_status
from tests.test_learning_classification_store import _draft, _sample
from tests.test_learning_detection_store import _store as detection_store
from tests.test_learning_segmentation_store import _store as segmentation_store


def _owner(store, panel):
    owner = SimpleNamespace(current_store=store, _store=store, classification_panel=panel,
                            detection_panel=panel, segmentation_panel=panel, locked=False,
                            mode="general", _program_mode_projection_revision=1, active=True)
    owner._training_data_locked = lambda: owner.locked
    owner.tr = str
    owner._current_program_mode = lambda: owner.mode

    def require_action(action_id, **_):
        assert action_id == "annotation.manual"
        if owner.mode != "general":
            raise ValueError("mode policy")

    owner._require_mode_action = require_action
    owner._dataset_mutation_context = MethodType(LearningWorkspaceCoordinator._dataset_mutation_context, owner)
    owner._require_dataset_mutation = MethodType(LearningWorkspaceCoordinator._require_dataset_mutation, owner)

    def guard():
        if not owner.active:
            raise RuntimeError("inactive")

    return owner, build_plugin_services(owner)["learning.workspace"](guard)


@pytest.fixture
def classification(qtbot, tmp_path):
    store = _draft(tmp_path)
    store.add_classes((ImageClassDefinition("class:cat", "Cat", "#ff0000"),), expected_revision=store.revision)
    store.add_samples((_sample(1), _sample(2)), expected_revision=store.revision)
    panel = ClassificationDatasetPanel()
    qtbot.addWidget(panel)
    panel.bind(store, None)
    owner, port = _owner(store, panel)
    panel.set_mutation_guard(lambda: owner._dataset_mutation_available() if hasattr(owner, "_dataset_mutation_available") else not owner.locked)
    yield owner, port, store, panel
    panel.bind(None, None)
    store.close()


def test_classification_actual_history_and_sanitized_pages(classification):
    _, port, store, panel = classification
    before = port.snapshot()
    page = port.samples(limit=1)
    assert page["next_after_ordinal"] is not None
    assert not {"original_name", "source_ref", "artifact_ref", "path"}.intersection(page["samples"][0])
    page["samples"][0]["state"]["excluded"] = True
    assert not store.get_sample("sample:0001").state.excluded
    with pytest.raises(ValueError, match="page_revision_required"):
        port.samples(after_ordinal=page["next_after_ordinal"])
    preview = port.preview_change("label", {"sample_ids": ["sample:0001"], "value": "class:cat"},
                                  expected_revision=before["revision"])
    assert store.get_sample("sample:0001").state.label_id is None
    result = port.apply_change(preview["token"])
    assert result["changed_count"] == 1 and result["undo_available"]
    assert panel.undo_stack.count() == 1
    assert store.get_sample("sample:0001").state.label_id == "class:cat"
    panel.undo_stack.undo()
    assert store.get_sample("sample:0001").state.label_id is None
    with pytest.raises(ValueError, match="preview_expired"):
        port.apply_change(preview["token"])


@pytest.mark.parametrize("change", ["revision", "locked", "mode", "projection", "inactive", "dataset"])
def test_dataset_apply_respects_owner_policy_and_exact_context(classification, change):
    owner, port, store, _ = classification
    preview = port.preview_change("excluded", {"sample_ids": ["sample:0001"], "value": True}, expected_revision=store.revision)
    if change == "revision":
        store.set_review_state(("sample:0002",), ReviewState.NEEDS_REVIEW, expected_revision=store.revision)
    elif change == "locked":
        owner.locked = True
    elif change == "mode":
        owner.mode = "restricted"
    elif change == "projection":
        owner._program_mode_projection_revision += 1
    elif change == "inactive":
        owner.active = False
    else:
        owner.current_store = None
    with pytest.raises((ValueError, RuntimeError)):
        port.apply_change(preview["token"])
    assert not store.get_sample("sample:0001").state.excluded


@pytest.mark.parametrize("factory", [detection_store, segmentation_store])
def test_workflow_bulk_approval_rolls_back_earlier_sample_and_revision(qapp, tmp_path, factory):
    # The first empty scene can be approved; the second incomplete one cannot.
    # Proves store savepoints are inside one actual SQLite transaction.
    store = factory(tmp_path)
    try:
        disposition = type(store.get_sample("sample:0001").state.disposition)
        store.set_scene_disposition("sample:0001", disposition("empty"), expected_revision=store.revision)
        owner, port = _owner(store, SimpleNamespace(_store=store))
        revision = store.revision
        preview = port.preview_change("review", {"sample_ids": ["sample:0001", "sample:0002"], "value": "approved"},
                                      expected_revision=revision)
        with pytest.raises((DetectionContentConflict, SegmentationContentConflict)):
            port.apply_change(preview["token"])
        assert store.revision == revision
        assert store.get_sample("sample:0001").state.review_state.value == "unreviewed"
        with pytest.raises(ValueError, match="preview_expired"):
            port.apply_change(preview["token"])
    finally:
        store.close()


class _DatasetSignals(QObject):
    dataset_changed = Signal()


@pytest.mark.parametrize("factory,status", [(detection_store, detection_sample_status),
                                            (segmentation_store, segmentation_sample_status)])
def test_workflow_bulk_updates_real_store_and_sample_projection(qtbot, tmp_path, factory, status):
    store = factory(tmp_path)
    model = ImageSampleListModel(status_text=status)
    model.bind(store, None)
    signals = _DatasetSignals()
    panel = SimpleNamespace(_store=store, model=model, refresh_summary=store.summary,
                            dataset_changed=signals.dataset_changed)
    _, port = _owner(store, panel)
    try:
        preview = port.preview_change("excluded", {"sample_ids": ["sample:0001", "sample:0002"], "value": True},
                                      expected_revision=store.revision)
        with qtbot.waitSignal(signals.dataset_changed):
            receipt = port.apply_change(preview["token"])
        assert receipt["changed_count"] == 2 and receipt["atomic"] and not receipt["undo_available"]
        assert all(row["state"]["excluded"] for row in receipt["samples"])
        assert model.sample_at(model.index(0)).state.excluded
        assert model.sample_at(model.index(1)).state.excluded
    finally:
        model.bind(None, None)
        store.close()
