"""Learning-owned receipts and frozen destinations for Canvas dataset imports.

Canvas owns neither a draft nor an annotation.  It may persist this module's
small receipt in a frame's properties, but every lookup and mutation returns to
the frozen Learning draft captured when the frame was created.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Callable, Mapping
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QObject, Signal, Slot

from learning_data import (
    ClassificationDraftStore,
    DetectionDraftStore,
    SegmentationDraftStore,
)

from .selector_import import MaterializedSelectorImport, SelectorDatasetImportError

RECEIPT_KEY = "learning_dataset_receipt"
RECEIPT_FORMAT = "screph.canvas-dataset-receipt.v1"

DraftStore = ClassificationDraftStore | DetectionDraftStore | SegmentationDraftStore


class CanvasDatasetReceiptError(RuntimeError):
    """A Canvas request cannot safely change Learning-owned state."""


@dataclass(frozen=True, slots=True)
class FrozenDatasetIntent:
    intent_id: str
    dataset_id: str
    class_id: str | None
    source_ref: str
    source_digest: str
    geometry_digest: str
    draft_revision: int
    store: DraftStore
    selection_context: dict[str, object]


@dataclass(frozen=True, slots=True)
class ReceiptProjection:
    state: str
    message: str
    sample_id: str = ""
    annotation_id: str = ""
    dataset_id: str = ""


def geometry_digest(geometry: Mapping[str, object] | None) -> str:
    """Stable digest for the exact source geometry a Canvas command used."""

    payload = json.dumps(
        geometry or {}, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return "sha256:" + sha256(payload.encode("utf-8")).hexdigest()


def _same_digest(left: str, right: str) -> bool:
    return left.removeprefix("sha256:") == right.removeprefix("sha256:")


def freeze_dataset_intent(
    *,
    store: DraftStore,
    class_id: str | None,
    source_ref: str,
    source_digest: str,
    geometry: Mapping[str, object] | None,
    selection_context: Mapping[str, object] | None = None,
) -> FrozenDatasetIntent:
    """Capture destination synchronously, before a timer or CV job can run."""

    # A digest is sufficient provenance when a Canvas source has no durable
    # reference (for example an in-memory capture).  A reference alone is not:
    # deferred work must never apply to pixels whose content was replaced.
    if not source_digest:
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt", "Canvas source SHA-256 is required"
            )
        )
    if class_id is not None and not any(
        item.class_id == class_id for item in store.list_classes()
    ):
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt", "The selected Learning class no longer exists"
            )
        )
    return FrozenDatasetIntent(
        intent_id=f"intent:{uuid4().hex}",
        dataset_id=store.draft_id,
        class_id=class_id,
        source_ref=source_ref,
        source_digest=source_digest,
        geometry_digest=geometry_digest(geometry),
        draft_revision=store.revision,
        store=store,
        selection_context=dict(selection_context or {}),
    )


def assert_frozen_intent_matches(
    intent: FrozenDatasetIntent,
    *,
    source: object,
    geometry: Mapping[str, object] | None,
) -> None:
    """Reject a deferred import once its Canvas source or frame has changed."""

    if geometry_digest(geometry) != intent.geometry_digest:
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "Canvas frame changed before the Learning import completed",
            )
        )
    context = getattr(source, "context", None)
    digest = str(getattr(context, "source_image_sha256", "") or "").strip()
    if not digest or not _same_digest(digest, intent.source_digest):
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "Canvas source changed before the Learning import completed",
            )
        )
    source_ref = str(
        getattr(source, "source_ref", "")
        or getattr(context, "source_image_ref", "")
        or ""
    ).strip()
    # A known conflicting reference is evidence of a different lineage.  An
    # absent reference is acceptable because the verified digest remains exact.
    if intent.source_ref and source_ref and source_ref != intent.source_ref:
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "Canvas source lineage changed before the Learning import completed",
            )
        )
    source_payload = dict(geometry or {}).get("source")
    geometry_source = (
        str(dict(source_payload).get("revision") or "").strip()
        if isinstance(source_payload, Mapping)
        else ""
    )
    if geometry_source and not _same_digest(geometry_source, intent.source_digest):
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "Canvas frame belongs to a different source image",
            )
        )


def assert_cv_result_matches_intent(
    intent: FrozenDatasetIntent, metadata: Mapping[str, object]
) -> None:
    """Require immutable CV evidence to describe this exact frozen Canvas frame."""

    provenance = metadata.get("spatial_provenance")
    if not isinstance(provenance, Mapping):
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "CV result has no spatial provenance for this Canvas frame",
            )
        )
    context = provenance.get("selection_context")
    if not isinstance(context, Mapping) or not intent.selection_context:
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt", "CV result has no frozen selection context"
            )
        )
    for key in (
        "project_ref",
        "element_id",
        "geometry_revision",
        "source_revision",
        "source_ref",
        "frame_ref",
        "timeline_id",
        "timeline_revision",
        "frame_index",
    ):
        if context.get(key) != intent.selection_context.get(key):
            raise CanvasDatasetReceiptError(
                QCoreApplication.translate(
                    "CanvasDatasetReceipt",
                    "CV result belongs to a different Canvas selection",
                )
            )
    if str(metadata.get("element_id") or "") != str(
        intent.selection_context.get("element_id") or ""
    ):
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "CV result belongs to a different Canvas element",
            )
        )
    geometry = provenance.get("selection_geometry")
    if (
        not isinstance(geometry, Mapping)
        or geometry_digest(geometry) != intent.geometry_digest
    ):
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "CV result geometry does not match the frozen Canvas frame",
            )
        )
    # The canonical image is a newly materialized artifact and its digest
    # verifies that artifact only.  Compare the immutable origin embedded in
    # the frozen geometry, which remains stable across lossless re-encoding.
    source = geometry.get("source")
    source_digest = (
        str(source.get("revision") or "") if isinstance(source, Mapping) else ""
    )
    if not source_digest or not _same_digest(source_digest, intent.source_digest):
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "CV result source does not match the frozen Canvas frame",
            )
        )


def receipt_from_materialized(
    intent: FrozenDatasetIntent,
    result: MaterializedSelectorImport,
) -> dict[str, object]:
    """Build the durable frame-property projection from the materialized result."""

    return {
        "format": RECEIPT_FORMAT,
        "dataset_id": intent.dataset_id,
        "class_id": intent.class_id or "",
        "source_ref": intent.source_ref,
        "source_digest": intent.source_digest,
        "geometry_digest": intent.geometry_digest,
        "intent_revision": intent.draft_revision,
        "materialized_revision": intent.store.revision,
        "sample_id": result.sample.sample_id,
        "annotation_id": result.annotation_id or "",
        "annotation_revision": _annotation_revision(intent.store, result.annotation_id),
        "evidence_ref": result.evidence_ref,
        "evidence_digest": result.evidence_digest,
        "reused_artifact": result.reused_artifact,
        "reused_sample": result.reused_sample,
    }


def _annotation_revision(store: DraftStore, annotation_id: str | None) -> int:
    if not annotation_id:
        return 0
    if isinstance(store, DetectionDraftStore):
        return store.get_object(annotation_id).geometry_revision
    if isinstance(store, SegmentationDraftStore):
        return store.get_instance(annotation_id).mask_revision
    return 0


def validate_receipt(value: object) -> dict[str, object]:
    required = {
        "format",
        "dataset_id",
        "class_id",
        "source_ref",
        "source_digest",
        "geometry_digest",
        "intent_revision",
        "materialized_revision",
        "sample_id",
        "annotation_id",
        "annotation_revision",
        "evidence_ref",
        "evidence_digest",
        "reused_artifact",
        "reused_sample",
    }
    if (
        not isinstance(value, Mapping)
        or set(value) != required
        or value.get("format") != RECEIPT_FORMAT
    ):
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt", "Invalid Canvas Learning receipt"
            )
        )
    for key in (
        "dataset_id",
        "source_digest",
        "geometry_digest",
        "sample_id",
        "evidence_ref",
        "evidence_digest",
    ):
        if not isinstance(value[key], str) or not value[key]:
            raise CanvasDatasetReceiptError(
                QCoreApplication.translate(
                    "CanvasDatasetReceipt", "Canvas Learning receipt requires {key}"
                ).format(key=key)
            )
    if not all(
        isinstance(value[key], str)
        for key in ("class_id", "annotation_id", "source_ref")
    ):
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt", "Invalid Canvas Learning receipt identifiers"
            )
        )
    if not all(
        type(value[key]) is int and value[key] >= 0
        for key in ("intent_revision", "materialized_revision", "annotation_revision")
    ):
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt", "Invalid Canvas Learning receipt revision"
            )
        )
    if not all(
        type(value[key]) is bool for key in ("reused_artifact", "reused_sample")
    ):
        raise CanvasDatasetReceiptError(
            QCoreApplication.translate(
                "CanvasDatasetReceipt", "Invalid Canvas Learning receipt reuse flags"
            )
        )
    return dict(value)


class CanvasDatasetReceiptAdapter(QObject):
    """Adapter boundary for Canvas menus and deferred-CV callbacks.

    ``resolve_store`` must resolve by *receipt dataset_id*, never by whichever
    dataset is currently open in the workspace.  ``write_properties`` is the
    Selector-owned project/history mutation boundary.
    """

    receipt_changed = Signal(str, object)
    action_refused = Signal(str, str)
    annotation_open_requested = Signal(str, str)

    def __init__(
        self,
        *,
        resolve_store: Callable[[str], DraftStore | None],
        write_properties: Callable[[str, Mapping[str, object]], None],
        open_sample: Callable[[DraftStore, str], None],
        can_mutate: Callable[[], bool] = lambda: True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._resolve_store = resolve_store
        self._write_properties = write_properties
        self._open_sample = open_sample
        self._can_mutate = can_mutate
        self.last_frame_batch = None
        self._intents: dict[str, FrozenDatasetIntent] = {}
        self._cv_run_intents: dict[str, str] = {}

    def freeze(self, frame_id: str, **kwargs) -> FrozenDatasetIntent:
        intent = freeze_dataset_intent(**kwargs)
        self._intents[frame_id] = intent
        return intent

    def intent_for(self, frame_id: str) -> FrozenDatasetIntent | None:
        return self._intents.get(frame_id)

    def clear_frozen_state(self) -> None:
        """Invalidate deferred callbacks when their project scope is disposed."""

        self._intents.clear()
        self._cv_run_intents.clear()
        self.last_frame_batch = None

    def bind_cv_run(self, frame_id: str, run_id: str, intent_id: str) -> None:
        """Bind a persisted CV run to its frozen target exactly once."""

        current = self._intents.get(frame_id)
        if current is None or current.intent_id != intent_id:
            raise CanvasDatasetReceiptError(
                QCoreApplication.translate(
                    "CanvasDatasetReceipt",
                    "The frozen Canvas target is no longer available",
                )
            )
        bound = self._cv_run_intents.get(run_id)
        if bound is not None and bound != intent_id:
            raise CanvasDatasetReceiptError(
                QCoreApplication.translate(
                    "CanvasDatasetReceipt",
                    "CV run is already bound to a different Canvas frame",
                )
            )
        self._cv_run_intents[run_id] = intent_id

    def store_for(self, dataset_id: str) -> DraftStore | None:
        return self._resolve_store(dataset_id)

    def materialize(
        self,
        frame_id: str,
        *,
        materialize: Callable[[FrozenDatasetIntent], MaterializedSelectorImport],
        properties: Mapping[str, object],
    ) -> dict[str, object]:
        intent = self._intents.get(frame_id)
        if intent is None:
            raise CanvasDatasetReceiptError(
                QCoreApplication.translate(
                    "CanvasDatasetReceipt",
                    "Dataset intent was not frozen for this Canvas frame",
                )
            )
        if not self._can_mutate():
            raise CanvasDatasetReceiptError(
                QCoreApplication.translate(
                    "CanvasDatasetReceipt",
                    "Learning dataset editing is unavailable in the current program context",
                )
            )
        # A closed/deleted target is a refusal; do not redirect to the current dataset.
        if self._resolve_store(intent.dataset_id) is not intent.store:
            raise CanvasDatasetReceiptError(
                QCoreApplication.translate(
                    "CanvasDatasetReceipt",
                    "The frozen Learning dataset is no longer available",
                )
            )
        try:
            result = materialize(intent)
        except SelectorDatasetImportError:
            raise
        receipt = receipt_from_materialized(intent, result)
        updated = deepcopy(dict(properties))
        updated[RECEIPT_KEY] = receipt
        self._write_properties(frame_id, updated)
        self.receipt_changed.emit(frame_id, receipt)
        return receipt

    def projection(
        self,
        properties: Mapping[str, object],
        *,
        geometry: Mapping[str, object] | None = None,
    ) -> ReceiptProjection:
        raw = properties.get(RECEIPT_KEY)
        if raw is None:
            return ReceiptProjection(
                "none",
                QCoreApplication.translate(
                    "CanvasDatasetReceipt", "No Learning import receipt"
                ),
            )
        try:
            receipt = validate_receipt(raw)
        except CanvasDatasetReceiptError as error:
            return ReceiptProjection("invalid", str(error))
        store = self._resolve_store(str(receipt["dataset_id"]))
        if store is None:
            return ReceiptProjection(
                "target_missing",
                QCoreApplication.translate(
                    "CanvasDatasetReceipt", "Frozen Learning dataset is unavailable"
                ),
                dataset_id=str(receipt["dataset_id"]),
            )
        try:
            store.get_sample(str(receipt["sample_id"]))
        except KeyError:
            return ReceiptProjection(
                "sample_missing",
                QCoreApplication.translate(
                    "CanvasDatasetReceipt", "Imported Learning sample was removed"
                ),
                dataset_id=store.draft_id,
            )
        annotation_id = str(receipt["annotation_id"])
        if annotation_id:
            try:
                if isinstance(store, DetectionDraftStore):
                    store.get_object(annotation_id)
                elif isinstance(store, SegmentationDraftStore):
                    store.get_instance(annotation_id)
            except KeyError:
                return ReceiptProjection(
                    "annotation_missing",
                    QCoreApplication.translate(
                        "CanvasDatasetReceipt",
                        "Imported Learning annotation was removed",
                    ),
                    str(receipt["sample_id"]),
                    annotation_id,
                    store.draft_id,
                )
        if (
            geometry is not None
            and geometry_digest(geometry) != receipt["geometry_digest"]
        ):
            return ReceiptProjection(
                "frame_changed",
                QCoreApplication.translate(
                    "CanvasDatasetReceipt",
                    "Canvas frame changed since the Learning import",
                ),
                str(receipt["sample_id"]),
                annotation_id,
                store.draft_id,
            )
        if annotation_id:
            current_revision = _annotation_revision(store, annotation_id)
            if current_revision != receipt["annotation_revision"]:
                return ReceiptProjection(
                    "dataset_changed",
                    QCoreApplication.translate(
                        "CanvasDatasetReceipt",
                        "Imported Learning annotation changed since this receipt",
                    ),
                    str(receipt["sample_id"]),
                    annotation_id,
                    store.draft_id,
                )
        state = (
            "imported"
            if store.revision == receipt["materialized_revision"]
            else "dataset_changed"
        )
        message = (
            QCoreApplication.translate(
                "CanvasDatasetReceipt", "Imported into Learning dataset"
            )
            if state == "imported"
            else QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "Learning dataset changed elsewhere; this annotation remains available",
            )
        )
        return ReceiptProjection(
            state, message, str(receipt["sample_id"]), annotation_id, store.draft_id
        )

    @Slot(str, object)
    def open_annotation(self, frame_id: str, properties: Mapping[str, object]) -> None:
        projection = self.projection(properties)
        if projection.state in {"target_missing", "invalid", "none"}:
            self.action_refused.emit(frame_id, projection.message)
            return
        store = self._resolve_store(projection.dataset_id)
        assert store is not None
        self._open_sample(store, projection.sample_id)
        self.annotation_open_requested.emit(
            projection.dataset_id, projection.annotation_id
        )

    def delete_annotation(
        self, frame_id: str, properties: Mapping[str, object]
    ) -> bool:
        if not self._can_mutate():
            self.action_refused.emit(
                frame_id,
                QCoreApplication.translate(
                    "CanvasDatasetReceipt",
                    "Learning dataset editing is unavailable in the current program context",
                ),
            )
            return False
        projection = self.projection(properties)
        store = self._resolve_store(projection.dataset_id)
        if store is None or not projection.annotation_id:
            self.action_refused.emit(
                frame_id,
                QCoreApplication.translate(
                    "CanvasDatasetReceipt",
                    "This receipt has no mutable spatial annotation",
                ),
            )
            return False
        if isinstance(store, DetectionDraftStore):
            store.delete_object(
                projection.annotation_id, expected_revision=store.revision
            )
        elif isinstance(store, SegmentationDraftStore):
            store.delete_instance(
                projection.annotation_id, expected_revision=store.revision
            )
        else:
            self.action_refused.emit(
                frame_id,
                QCoreApplication.translate(
                    "CanvasDatasetReceipt",
                    "Classification labels are updated from the sample command",
                ),
            )
            return False
        return True

    def delete_sample(self, frame_id: str, properties: Mapping[str, object]) -> bool:
        """Explicit Learning command; it never deletes Canvas geometry or evidence."""
        if not self._can_mutate():
            self.action_refused.emit(
                frame_id,
                QCoreApplication.translate(
                    "CanvasDatasetReceipt",
                    "Learning dataset editing is unavailable in the current program context",
                ),
            )
            return False
        projection = self.projection(properties)
        store = self._resolve_store(projection.dataset_id)
        if store is None or projection.state in {"invalid", "none", "target_missing"}:
            self.action_refused.emit(frame_id, projection.message)
            return False
        store.delete_sample(projection.sample_id, expected_revision=store.revision)
        return True

    def update_annotation_from_frame(
        self,
        frame_id: str,
        properties: Mapping[str, object],
        *,
        bounds=None,
        mask=None,
        class_id: str | None = None,
    ) -> bool:
        if not self._can_mutate():
            self.action_refused.emit(
                frame_id,
                QCoreApplication.translate(
                    "CanvasDatasetReceipt",
                    "Learning dataset editing is unavailable in the current program context",
                ),
            )
            return False
        projection = self.projection(properties)
        store = self._resolve_store(projection.dataset_id)
        if store is None:
            self.action_refused.emit(
                frame_id,
                QCoreApplication.translate(
                    "CanvasDatasetReceipt", "Frozen Learning dataset is unavailable"
                ),
            )
            return False
        if isinstance(store, DetectionDraftStore) and projection.annotation_id:
            store.update_object(
                projection.annotation_id,
                bounds=bounds,
                class_id=class_id,
                expected_revision=store.revision,
            )
            return True
        if isinstance(store, SegmentationDraftStore) and projection.annotation_id:
            store.update_instance(
                projection.annotation_id,
                mask=mask,
                class_id=class_id,
                expected_revision=store.revision,
            )
            return True
        if isinstance(store, ClassificationDraftStore) and class_id:
            store.set_label(
                (projection.sample_id,), class_id, expected_revision=store.revision
            )
            return True
        self.action_refused.emit(
            frame_id,
            QCoreApplication.translate(
                "CanvasDatasetReceipt",
                "Frame geometry cannot update this Learning receipt",
            ),
        )
        return False

    def refresh_receipt(
        self,
        frame_id: str,
        properties: Mapping[str, object],
        *,
        geometry: Mapping[str, object],
    ) -> None:
        receipt = validate_receipt(properties[RECEIPT_KEY])
        store = self._resolve_store(str(receipt["dataset_id"]))
        if store is None:
            raise CanvasDatasetReceiptError(
                QCoreApplication.translate(
                    "CanvasDatasetReceipt", "Frozen Learning dataset is unavailable"
                )
            )
        updated = dict(receipt)
        updated["geometry_digest"] = geometry_digest(geometry)
        updated["materialized_revision"] = store.revision
        if updated["annotation_id"]:
            updated["annotation_revision"] = _annotation_revision(
                store, str(updated["annotation_id"])
            )
        props = deepcopy(dict(properties))
        props[RECEIPT_KEY] = updated
        self._write_properties(frame_id, props)
        self.receipt_changed.emit(frame_id, updated)


__all__ = [
    "CanvasDatasetReceiptAdapter",
    "CanvasDatasetReceiptError",
    "FrozenDatasetIntent",
    "RECEIPT_FORMAT",
    "RECEIPT_KEY",
    "ReceiptProjection",
    "assert_cv_result_matches_intent",
    "assert_frozen_intent_matches",
    "freeze_dataset_intent",
    "geometry_digest",
    "receipt_from_materialized",
    "validate_receipt",
]
