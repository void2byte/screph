"""Frozen assignments flow through the worker and into the same map the agent reads."""

from dataclasses import replace
import json
from types import SimpleNamespace

from PySide6.QtCore import QObject, Signal

from learning_data import ClassificationDraftStore, ImageClassDefinition
from learning_workspace.canvas_dataset_receipts import RECEIPT_KEY, freeze_dataset_intent, receipt_from_materialized
from learning_workspace.selector_import import materialize_selector_import, prepare_selector_import
from project_core import ArtifactStore
from screen_selector.capture.domain.frame_manager import FrameManager
from screen_selector.selector.application.canvas.project_map.model import Ref
from screen_selector.selector.application.canvas.source_identity import source_properties
from screen_selector.selector.ui.canvas.project_map.controller import CanvasProjectMap
from tests.canvas_map_part import part_of_map  # noqa: F401
from tests.test_ai_agent_element_commands import commands
from tests.test_canvas_training_lineage_owner import _scope, _source, _freeze_classification, _complete_and_promote
from training_experiments import set_active_promoted_model


class _Learning(QObject):
    project_map_lineage_changed = Signal()

    def __init__(self, scope):
        super().__init__()
        self.scope = scope

    def project_map_scope(self):
        return self.scope


def test_import_exclusion_publication_and_active_switch_do_not_relabel_history(commands, tmp_path, qtbot):
    canvas = commands.canvas
    scope = _scope(tmp_path)
    artifacts = ArtifactStore(scope.artifact_root)
    draft = ClassificationDraftStore.create(scope.artifact_root.parent / "draft.sqlite3",
                                            draft_id="dataset:cats", name="Same name")
    learning = _Learning(scope)
    capture = SimpleNamespace(controller=SimpleNamespace(model=SimpleNamespace(frame_manager=FrameManager())))
    owner = canvas.project_map = CanvasProjectMap(canvas, capture, learning=learning)
    commands.runtime.attach("selector_canvas", canvas)
    try:
        draft.add_classes((ImageClassDefinition("class:cat", "Cat", "#ef4444"),
                           ImageClassDefinition("class:dog", "Dog", "#3b82f6")), expected_revision=draft.revision)
        for i in range(8):
            source = _source(i)
            class_id = "class:cat" if i < 4 else "class:dog"
            intent = freeze_dataset_intent(store=draft, class_id=class_id, source_ref=source.source_ref,
                                           source_digest=source.context.source_image_sha256, geometry=None)
            plan = prepare_selector_import(source, dataset_id=draft.draft_id, geometry=None,
                                           initial_class_id=class_id, task_ref=draft.summary().task_ref)
            imported = materialize_selector_import(plan, artifacts=artifacts, store=draft)
            if i == 0:
                canvas.set_image_source(source)
                receipt = receipt_from_materialized(intent, imported)
                canvas.elements_cache["1"].properties.update(source_properties(canvas), **{RECEIPT_KEY: receipt})
        first = _freeze_classification(draft, artifacts)
        old_summary = draft.summary()
        draft.set_excluded((receipt["sample_id"],), True, expected_revision=draft.revision)
        second = _freeze_classification(draft, artifacts)
        old_model = _complete_and_promote(scope, first, old_summary, "old")
        new_model = _complete_and_promote(scope, second, draft.summary(), "new")
        owner.present(replace(owner.view, hops=8), owner.revision)
        session = commands.runtime.create_tool_session(commands.request, commands.context)
        first_read = session.invoke("canvas.inspect_project_map", {}).payload
        assert first_read["status"] == "applied", first_read
        assert first_read["output"]["index_state"] == "building"
        qtbot.waitUntil(lambda: owner.index_state != "building", timeout=15000)
        scene = owner.scene()
        assert owner.index_state == "ready" and "invalid_dataset_version" not in scene.issues
        sample = Ref("sample", receipt["sample_id"], draft.draft_id)
        memberships = [e for e in scene.links if e.source == sample and e.kind in {"train", "validation", "test"}]
        assert [e.target.id for e in memberships] == [first.version_digest]
        assert [e.target.id for e in scene.links if e.kind == "active_model"] == [new_model.model_id]
        assert {e.source.id: e.target.id for e in scene.links if e.kind == "run_version"} == {
            "run:old": first.version_digest, "run:new": second.version_digest}
        assert {e.source.id: e.target.id for e in scene.links if e.kind == "published_model"} == {
            "run:old": old_model.model_id, "run:new": new_model.model_id}
        payload = session.invoke("canvas.inspect_project_map", {}).payload["output"]
        assert payload["membership_revisions"][0]["import"] == receipt["materialized_revision"]
        assert "manifest.json" not in json.dumps(payload) and "capture:0" not in json.dumps(payload)
        verified = owner._training
        assert verified is not None
        canvas.elements_cache["1"].name = "Edited caption"
        canvas.elements_changed_signal.emit()
        qtbot.waitUntil(lambda: bool(owner.scene().nodes), timeout=15000)
        assert owner._training is verified
        old_revision = owner.revision
        set_active_promoted_model(scope.artifact_root, model_id=old_model.model_id, task_ref=old_summary.task_ref)
        learning.project_map_lineage_changed.emit()
        assert owner.revision != old_revision
        qtbot.waitUntil(lambda: bool(owner.scene().nodes), timeout=15000)
        assert owner._training is not verified
        assert [e.target.id for e in owner.scene().links if e.kind == "active_model"] == [old_model.model_id]
        assert memberships[0] in owner.scene().links
        owner.present(replace(owner.view, hidden_links=frozenset({"train", "validation", "test"})), owner.revision)
        assert not any(e.kind in {"train", "validation", "test"} for e in owner.scene().links)
        canvas.elements_cache["1"].properties.pop(RECEIPT_KEY)
        canvas.elements_changed_signal.emit()
        qtbot.waitUntil(lambda: bool(owner.scene().nodes), timeout=15000)
        assert not owner._training.receipts and not owner._training.lineage.memberships
    finally:
        owner.cleanup()
        draft.close()
