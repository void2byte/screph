"""Learning-owned dataset reads and reviewed workflow commands for trusted hosts."""
from __future__ import annotations

from collections import OrderedDict
from hashlib import sha256
import json
from uuid import uuid4

from PySide6.QtCore import QCoreApplication

from learning_data import (
    ClassificationDraftStore, DetectionDraftStore, SegmentationDraftStore,
    ReviewState, DetectionReviewState, SegmentationReviewState,
)
from utils.qt_threading import require_qt_gui_thread


def _sample_dict(sample):
    state = sample.state
    result = {"sample_id": sample.sample_id, "ordinal": sample.ordinal,
              "width": sample.width, "height": sample.height,
              "state": {"excluded": state.excluded, "review_state": state.review_state.value}}
    for name in ("label_id", "disposition", "object_count", "instance_count"):
        if hasattr(state, name):
            value = getattr(state, name)
            result["state"][name] = value.value if hasattr(value, "value") else value
    return result


class LearningDatasetWorkflow:
    """No database handle, source paths, media pixels or training authority escapes."""

    def __init__(self, owner, *, require_active):
        self._owner = owner
        self._require_active = require_active
        self._store = owner.current_store
        self._owner_id = uuid4().hex
        self._pending = OrderedDict()

    def _admit(self, *, mutation=False):
        if not require_qt_gui_thread("learning.plugin_ports"):
            raise RuntimeError("learning_workspace_requires_gui_thread")
        self._require_active()
        current = self._owner.current_store
        if self._store is None:
            self._store = current
        if current is not self._store:
            raise RuntimeError("learning_dataset_changed")
        if current is None:
            raise ValueError("learning_dataset_unavailable")
        if not isinstance(current, (ClassificationDraftStore, DetectionDraftStore, SegmentationDraftStore)):
            raise ValueError("learning_dataset_unsupported")
        if mutation:
            self._owner._require_dataset_mutation(store=current)
        return current

    def _require_revision(self, store, expected):
        if type(expected) is not int or expected < 0:
            raise ValueError("learning_expected_revision_required")
        if store.revision != expected:
            raise RuntimeError("learning_stale_revision")

    def context_revision(self) -> str:
        """Detached identity of this dataset selection and owner mode context."""
        store = self._admit()
        context = self._owner._dataset_mutation_context()
        identity = (self._owner_id, id(store), store.draft_id, store.revision,
                    context[2], context[3], str(getattr(self._owner, "_scope_root", "")))
        return sha256(json.dumps(identity, ensure_ascii=False, allow_nan=False).encode()).hexdigest()

    def snapshot(self) -> dict:
        store = self._admit()
        summary = store.summary()
        result = {"owner_id": self._owner_id, "draft_id": summary.draft_id,
                  "context_revision": self.context_revision(),
                  "revision": summary.revision, "task_ref": summary.task_ref, "name": summary.name}
        # These are counts, never arbitrary metadata, local paths or model config.
        for name in ("sample_count", "class_count", "labeled_sample_count", "unlabeled_sample_count",
                     "excluded_sample_count", "approved_sample_count", "needs_review_sample_count",
                     "unannotated_sample_count", "empty_sample_count", "object_count", "instance_count"):
            if hasattr(summary, name):
                result[name] = getattr(summary, name)
        try:
            self._owner._require_dataset_mutation(store=store)
            result["editable"] = True
        except ValueError:
            result["editable"] = False
        return result

    def describe(self) -> dict:
        store = self._admit()
        return {"scope": "current_dataset", "operations": ["excluded", "review"] + (
            ["label"] if isinstance(store, ClassificationDraftStore) else []),
                "max_page_size": 200, "max_sample_ids": 200, "max_previews": 32,
                "review_states": ["unreviewed", "needs_review", "approved"],
                "training": False, "apply_single_use": True,
                "undo_available": isinstance(store, ClassificationDraftStore)}

    def classes(self) -> dict:
        store = self._admit()
        classes = store.list_classes()
        if len(classes) > 2000:
            raise ValueError("learning_class_catalog_too_large")
        return {"draft_id": store.draft_id, "revision": store.revision, "classes": [
            {"class_id": item.class_id, "name": item.name, "color": item.color, "ordinal": item.ordinal}
            for item in classes]}

    def samples(self, *, after_ordinal: int = -1, limit: int = 50,
                expected_revision: int | None = None) -> dict:
        store = self._admit()
        if type(after_ordinal) is not int or after_ordinal < -1 or type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError("learning_invalid_page")
        if after_ordinal != -1 and expected_revision is None:
            raise ValueError("learning_page_revision_required")
        if expected_revision is not None:
            self._require_revision(store, expected_revision)
        rows = store.list_samples(after_ordinal=after_ordinal, limit=limit)
        return {"draft_id": store.draft_id, "revision": store.revision,
                "samples": [_sample_dict(sample) for sample in rows],
                "next_after_ordinal": rows[-1].ordinal if len(rows) == limit else None}

    def preview_change(self, operation: str, payload: dict, *, expected_revision: int) -> dict:
        store = self._admit(mutation=True)
        self._require_revision(store, expected_revision)
        if operation not in ("label", "excluded", "review"):
            raise ValueError("learning_operation_unavailable")
        if type(payload) is not dict or set(payload) != {"sample_ids", "value"}:
            raise ValueError("learning_invalid_change")
        ids, value = payload["sample_ids"], payload["value"]
        if (type(ids) is not list or not 1 <= len(ids) <= 200 or
                any(type(item) is not str or not item or len(item) > 240 for item in ids) or
                len(set(ids)) != len(ids)):
            raise ValueError("learning_invalid_sample_ids")
        if operation == "label":
            if not isinstance(store, ClassificationDraftStore):
                raise ValueError("learning_label_requires_classification")
            if value is not None and (type(value) is not str or value not in {row.class_id for row in store.list_classes()}):
                raise ValueError("learning_class_missing")
        elif operation == "excluded":
            if type(value) is not bool:
                raise ValueError("learning_excluded_requires_bool")
        elif type(value) is not str or value not in ("unreviewed", "needs_review", "approved"):
            raise ValueError("learning_invalid_review_state")
        before = [_sample_dict(store.get_sample(identity)) for identity in ids]
        context = self._owner._dataset_mutation_context()
        token = uuid4().hex
        self._pending[token] = (expected_revision, context, operation, tuple(ids), value)
        while len(self._pending) > 32:
            self._pending.popitem(last=False)
        return {"token": token, "draft_id": store.draft_id, "revision": expected_revision,
                "operation": operation, "sample_ids": list(ids), "value": value, "before": before,
                "undo_available": isinstance(store, ClassificationDraftStore),
                "atomic": True}

    def _pending_change(self, token: str, *, consume: bool):
        store = self._admit(mutation=True)
        pending = self._pending.pop(token, None) if consume else self._pending.get(token)
        if pending is None:
            raise ValueError("learning_preview_expired")
        revision, context, operation, ids, value = pending
        self._require_revision(store, revision)
        self._owner._require_dataset_mutation(store=store, context=context)
        return store, revision, operation, ids, value

    def check_change(self, token: str) -> None:
        """Pure application admission before entering an execution boundary."""
        self._pending_change(token, consume=False)

    def apply_change(self, token: str) -> dict:
        store, revision, operation, ids, value = self._pending_change(token, consume=True)
        label = QCoreApplication.translate("LearningWorkspaceCoordinator", "Изменить состояние изображений")
        if isinstance(store, ClassificationDraftStore):
            panel = self._owner.classification_panel
            if panel._store is not store:
                raise RuntimeError("learning_panel_owner_changed")
            if operation == "label":
                change = store.set_label(ids, value, expected_revision=revision)
            elif operation == "excluded":
                change = store.set_excluded(ids, value, expected_revision=revision)
            else:
                change = store.set_review_state(ids, ReviewState(value), expected_revision=revision)
            # Same history/model/signal boundary used by the owner's own UI.
            panel._push_change(change, label)
            changed = change.changed_count
            undo = bool(changed)
        else:
            panel = (self._owner.detection_panel if isinstance(store, DetectionDraftStore)
                     else self._owner.segmentation_panel)
            if panel._store is not store:
                raise RuntimeError("learning_panel_owner_changed")
            review_type = DetectionReviewState if isinstance(store, DetectionDraftStore) else SegmentationReviewState
            changed = 0
            # Existing store transaction uses nested savepoints. A later sample
            # conflict rolls back the complete command and all revision bumps.
            with store.atomic_write():
                for identity in ids:
                    kwargs = {"excluded": value} if operation == "excluded" else {"review_state": review_type(value)}
                    change = store.update_sample_workflow(identity, **kwargs, expected_revision=store.revision)
                    changed += int(change.changed)
            if changed:
                panel.model.refresh_samples(ids)
                panel.refresh_summary()
                panel.dataset_changed.emit()
            undo = False
        return {"draft_id": store.draft_id, "revision_before": revision, "revision": store.revision,
                "changed_count": changed, "undo_available": undo, "atomic": True,
                "samples": [_sample_dict(store.get_sample(identity)) for identity in ids]}

    def discard(self, token: str) -> None:
        self._admit()
        self._pending.pop(token, None)
