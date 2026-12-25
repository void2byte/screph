"""Read-only draft projection using the same split owner as version publication."""

from __future__ import annotations

from dataclasses import dataclass

from .classification_store import ClassificationDraftStore
from .classification_version import _all_samples as classification_samples
from .classification_version import _split_by_class
from .detection_store import DetectionDraftStore, SceneDisposition
from .detection_version import _all_active_samples as detection_samples
from .detection_version import _split_detection_samples
from .segmentation_store import SegmentationDraftStore, SegmentationSceneDisposition
from .segmentation_version import _all_active_samples as segmentation_samples
from .segmentation_version import _split_samples


@dataclass(frozen=True, slots=True)
class TrainingDraftProjection:
    """Train/validation rows of one draft revision; test rows are already absent."""

    task_ref: str
    draft_id: str
    revision: int
    class_ids: tuple[str, ...]
    rows: tuple[dict[str, object], ...]


def project_training_draft(
    store: ClassificationDraftStore | DetectionDraftStore | SegmentationDraftStore,
    *,
    validation_fraction: float,
    test_fraction: float,
    seed: int,
) -> TrainingDraftProjection:
    """Collect train/validation metadata without publishing or reading artifacts.

    Split selection is a dry projection of the current draft, not a frozen
    version. Rows assigned to the held-out test partition never enter the
    result, so neither a profiler nor the Agent document can see them.
    """
    revision = store.revision
    class_ids = tuple(item.class_id for item in store.list_classes())
    split_args = dict(
        validation_fraction=validation_fraction,
        test_fraction=test_fraction,
        seed=seed,
    )
    annotations = {}
    if isinstance(store, ClassificationDraftStore):
        samples = classification_samples(store)
        split, _, groups = _split_by_class(samples, **split_args)
    elif isinstance(store, DetectionDraftStore):
        samples = detection_samples(store)
        if any(
            sample.state.disposition is SceneDisposition.UNANNOTATED
            for sample in samples
        ):
            raise ValueError("training.dataset_annotations_incomplete")
        annotations = {
            sample.sample_id: store.list_objects(sample.sample_id) for sample in samples
        }
        split, _, groups = _split_detection_samples(
            samples, annotations, class_ids=class_ids, **split_args
        )
    elif isinstance(store, SegmentationDraftStore):
        samples = segmentation_samples(store)
        if any(
            sample.state.disposition is SegmentationSceneDisposition.UNANNOTATED
            for sample in samples
        ):
            raise ValueError("training.dataset_annotations_incomplete")
        annotations = {
            sample.sample_id: store.list_instances(sample.sample_id) for sample in samples
        }
        split, _, groups = _split_samples(
            samples, annotations, class_ids=class_ids, **split_args
        )
    else:
        raise TypeError("Unsupported Learning draft store")
    rows = []
    for sample in samples:
        if split[sample.sample_id] == "test":
            continue
        row = {
            "sample_id": sample.sample_id,
            "group_id": groups[sample.sample_id],
            "split": split[sample.sample_id],
            "width": sample.width,
            "height": sample.height,
        }
        if isinstance(store, ClassificationDraftStore):
            row["class_id"] = sample.state.label_id
        elif isinstance(store, DetectionDraftStore):
            row["objects"] = [
                {"class_id": item.class_id, "bbox": _bbox(item.bounds)}
                for item in annotations[sample.sample_id]
            ]
        else:
            row["instances"] = [
                {
                    "class_id": item.class_id,
                    "area": item.mask.area,
                    "bbox": _bbox(item.mask.bounds),
                    "approximation_flags": [],
                }
                for item in annotations[sample.sample_id]
            ]
        rows.append(row)
    projection = TrainingDraftProjection(
        task_ref=store.summary().task_ref,
        draft_id=store.draft_id,
        revision=revision,
        class_ids=class_ids,
        rows=tuple(rows),
    )
    if store.revision != revision:
        raise ValueError("training.dataset_revision_changed")
    return projection


def _bbox(bounds):
    return {
        "x": float(bounds.left),
        "y": float(bounds.top),
        "w": float(bounds.width),
        "h": float(bounds.height),
    }
