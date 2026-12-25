"""Learning-owned, revision-checked class changes for a Canvas frame selection."""

from copy import deepcopy
from dataclasses import dataclass
from PySide6.QtCore import QCoreApplication

from learning_data import (
    ClassificationDraftStore,
    DetectionDraftStore,
    SegmentationDraftStore,
)
from .canvas_dataset_receipts import RECEIPT_KEY, validate_receipt, _annotation_revision


@dataclass(frozen=True)
class FrameClassPlan:
    dataset_id: str
    revision: int
    frames: tuple
    conflicts: tuple[str, ...]


def plan_class_change(adapter, frames):
    rows, conflicts, datasets = [], [], set()
    for frame in frames:
        try:
            receipt = validate_receipt(frame.properties.get(RECEIPT_KEY))
            projection = adapter.projection(frame.properties)
            if projection.state in {
                "none",
                "invalid",
                "target_missing",
                "sample_missing",
                "annotation_missing",
            }:
                raise ValueError(projection.message or projection.state)
            store = adapter.store_for(receipt["dataset_id"])
            if isinstance(store, ClassificationDraftStore):
                current_class = (
                    store.get_sample(receipt["sample_id"]).state.label_id or ""
                )
            elif isinstance(store, DetectionDraftStore):
                current_class = store.get_object(receipt["annotation_id"]).class_id
            else:
                current_class = store.get_instance(receipt["annotation_id"]).class_id
            annotation = frame.properties.get("learning_annotation") or {}
            if (
                current_class != receipt["class_id"]
                or (annotation and annotation.get("class_id") != receipt["class_id"])
                or (
                    receipt["annotation_id"]
                    and _annotation_revision(store, receipt["annotation_id"])
                    != receipt["annotation_revision"]
                )
            ):
                raise ValueError(
                    QCoreApplication.translate(
                        "CanvasDatasetReceipt",
                        "Imported Learning annotation changed since this receipt",
                    )
                )
            datasets.add(receipt["dataset_id"])
            rows.append((frame.id, deepcopy(frame.properties), receipt))
        except (TypeError, ValueError, KeyError, RuntimeError) as error:
            conflicts.append(f"{frame.name or frame.id}: {error}")
    dataset_id = next(iter(datasets)) if len(datasets) == 1 else ""
    store = adapter.store_for(dataset_id) if dataset_id else None
    return FrameClassPlan(
        dataset_id,
        store.revision if store is not None else -1,
        tuple(rows),
        tuple(conflicts),
    )


def _set_class(store, receipt, class_id):
    if isinstance(store, ClassificationDraftStore):
        return store.set_label(
            (receipt["sample_id"],), class_id, expected_revision=store.revision
        )
    if isinstance(store, DetectionDraftStore):
        return store.update_object(
            receipt["annotation_id"],
            class_id=class_id,
            expected_revision=store.revision,
        )
    if isinstance(store, SegmentationDraftStore):
        return store.update_instance(
            receipt["annotation_id"],
            class_id=class_id,
            expected_revision=store.revision,
        )
    raise ValueError("Unsupported dataset task")


def _publish(adapter, store, frames, class_id, class_name):
    for frame_id, properties, original_receipt in frames:
        props = deepcopy(properties)
        receipt = dict(original_receipt)
        receipt["class_id"] = class_id
        receipt["materialized_revision"] = store.revision
        if receipt["annotation_id"]:
            receipt["annotation_revision"] = _annotation_revision(
                store, receipt["annotation_id"]
            )
        props[RECEIPT_KEY] = receipt
        annotation = dict(props.get("learning_annotation") or {})
        if annotation:
            annotation.update(class_id=class_id, class_name=class_name)
            props["learning_annotation"] = annotation
        adapter._write_properties(frame_id, props)
        adapter.receipt_changed.emit(frame_id, receipt)


def _current_rows(plan, current_frames):
    by_id = {frame.id: frame for frame in current_frames}
    rows = []
    for frame_id, _properties, original in plan.frames:
        frame = by_id.get(frame_id)
        if frame is None:
            raise ValueError(
                QCoreApplication.translate(
                    "CanvasFrameBatch", "Область больше не существует"
                )
            )
        receipt = validate_receipt(frame.properties.get(RECEIPT_KEY))
        if any(
            receipt[key] != original[key]
            for key in (
                "dataset_id",
                "sample_id",
                "annotation_id",
                "source_digest",
                "intent_revision",
            )
        ):
            raise ValueError(
                QCoreApplication.translate(
                    "CanvasFrameBatch", "Область уже привязана к другим данным"
                )
            )
        rows.append((frame_id, deepcopy(frame.properties), receipt))
    return tuple(rows)


def apply_class_change(adapter, plan, class_id, *, current_frames):
    store = adapter.store_for(plan.dataset_id)
    if (
        not adapter._can_mutate()
        or plan.conflicts
        or store is None
        or store.revision != plan.revision
    ):
        raise ValueError(
            QCoreApplication.translate(
                "CanvasFrameBatch",
                "Датасет изменён или заблокирован. Откройте команду заново.",
            )
        )
    classes = {item.class_id: item.name for item in store.list_classes()}
    if class_id not in classes:
        raise ValueError(
            QCoreApplication.translate(
                "CanvasFrameBatch", "Выбранный класс больше не существует"
            )
        )
    rows = _current_rows(plan, current_frames)
    changes = []
    with store.atomic_write():
        seen = set()
        for _frame_id, _properties, receipt in plan.frames:
            key = receipt["annotation_id"] or receipt["sample_id"]
            if key in seen:
                continue
            seen.add(key)
            changes.append((receipt, _set_class(store, receipt, class_id)))
    adapter.last_frame_batch = (plan, tuple(changes), store.revision)
    _publish(adapter, store, rows, class_id, classes[class_id])
    return True


def undo_class_change(adapter, *, current_frames):
    pending = adapter.last_frame_batch
    if pending is None or not adapter._can_mutate():
        return False
    plan, changes, expected_revision = pending
    store = adapter.store_for(plan.dataset_id)
    if store is None or store.revision != expected_revision:
        raise ValueError(
            QCoreApplication.translate(
                "CanvasFrameBatch",
                "После этой операции датасет изменён. Групповая отмена недоступна.",
            )
        )
    rows = _current_rows(plan, current_frames)
    with store.atomic_write():
        for receipt, change in reversed(changes):
            if isinstance(store, ClassificationDraftStore):
                store.restore_change(
                    change, undo=True, expected_revision=store.revision
                )
            else:
                _set_class(store, receipt, change.before.class_id)
    for original, current in zip(plan.frames, rows):
        annotation = original[1].get("learning_annotation", {})
        _publish(
            adapter,
            store,
            (current,),
            original[2]["class_id"],
            annotation.get("class_name", ""),
        )
    adapter.last_frame_batch = None
    return True
