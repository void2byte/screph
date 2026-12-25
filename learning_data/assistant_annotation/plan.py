"""Freeze draft metadata on its owning thread, without decoding any pixels."""

from dataclasses import dataclass
from uuid import uuid4

from ..classification_store import ClassificationDraftStore
from ..detection_store import DetectionDraftStore
from ..segmentation_store import SegmentationDraftStore
from ..source_evidence import parse_source_evidence_link

MAX_CLASSES = 32
MAX_QUEUE = 10000


@dataclass(frozen=True)
class PlannedAnnotationImage:
    """An immutable input whose media has not yet entered the destination draft."""

    sample_id: str
    artifact_ref: str
    content_sha256: str
    width: int
    height: int
    source_ref: str

    @classmethod
    def from_import(cls, image):
        return cls(
            image.sample_id,
            image.artifact.artifact_ref,
            image.artifact.content_sha256,
            image.width,
            image.height,
            image.source_ref,
        )

    def matches_sample(self, sample):
        return all(
            getattr(sample, name) == getattr(self, name)
            for name in self.__dataclass_fields__
        )


@dataclass(frozen=True)
class Example:
    sample: object
    class_id: str
    box: tuple[float, float, float, float] | None = None


@dataclass(frozen=True)
class AnnotationPlan:
    job_id: str
    draft_id: str
    revision: int
    input_revision: int
    task_ref: str
    classes: tuple
    samples: tuple
    examples: tuple[Example, ...]
    incoming_samples: tuple = ()


def is_unannotated(sample) -> bool:
    if isinstance(sample, PlannedAnnotationImage):
        return True
    if sample.state.excluded:
        return False
    if hasattr(sample.state, "label_id"):
        return sample.state.label_id is None
    return sample.state.disposition.value == "unannotated" and not getattr(
        sample.state, "object_count", getattr(sample.state, "instance_count", 0)
    )


def freeze_annotation_plan(store, class_ids, *, include_samples=True) -> AnnotationPlan:
    if not isinstance(
        store, (ClassificationDraftStore, DetectionDraftStore, SegmentationDraftStore)
    ):
        raise ValueError("An image dataset draft is required")
    chosen = frozenset(class_ids)
    classes = tuple(item for item in store.list_classes() if item.class_id in chosen)
    if not 1 <= len(classes) <= MAX_CLASSES or len(classes) != len(chosen):
        raise ValueError("Choose 1..32 existing classes")
    revision = store.revision
    samples, examples = [], {}
    ordinal = -1
    while page := store.list_samples(after_ordinal=ordinal, limit=200):
        ordinal = page[-1].ordinal
        for sample in page:
            if is_unannotated(sample):
                if include_samples:
                    samples.append(sample)
                    if len(samples) > MAX_QUEUE:
                        raise ValueError("The annotation queue exceeds 10000 images")
            elif (
                not sample.state.excluded
                and sample.state.review_state.value != "needs_review"
                and (
                    len(examples) < len(classes)
                    or sample.state.review_state.value == "approved"
                    and any(
                        e.sample.state.review_state.value != "approved"
                        for e in examples.values()
                    )
                )
            ):
                candidates = []
                if isinstance(store, ClassificationDraftStore):
                    if sample.state.label_id in chosen:
                        candidates.append(Example(sample, sample.state.label_id))
                else:
                    objects = (
                        store.list_objects(sample.sample_id)
                        if isinstance(store, DetectionDraftStore)
                        else store.list_instances(sample.sample_id)
                    )
                    for item in objects:
                        if item.class_id in chosen:
                            bounds = (
                                item.bounds
                                if isinstance(store, DetectionDraftStore)
                                else item.mask.bounds
                            )
                            candidates.append(
                                Example(
                                    sample,
                                    item.class_id,
                                    (
                                        bounds.left,
                                        bounds.top,
                                        bounds.width,
                                        bounds.height,
                                    ),
                                )
                            )
                for candidate in candidates:
                    previous = examples.get(candidate.class_id)
                    if previous is None or (
                        previous.sample.state.review_state.value != "approved"
                        and sample.state.review_state.value == "approved"
                    ):
                        examples[candidate.class_id] = candidate
    if store.revision != revision:
        raise ValueError("Dataset changed while preparing the queue")
    return AnnotationPlan(
        uuid4().hex,
        store.draft_id,
        revision,
        revision,
        store.summary().task_ref,
        classes,
        tuple(samples),
        tuple(examples[item.class_id] for item in classes if item.class_id in examples),
    )


def require_plan_current(store, plan):
    if (
        store is None
        or store.draft_id != plan.draft_id
        or store.revision != plan.revision
    ):
        raise ValueError("Dataset changed; prepare the annotation queue again")
    if (
        tuple(
            item
            for item in store.list_classes()
            if item.class_id in {c.class_id for c in plan.classes}
        )
        != plan.classes
    ):
        raise ValueError("Dataset classes changed")


def sample_group(sample):
    evidence = parse_source_evidence_link(sample.source_ref)
    return evidence.split_group_id if evidence else sample.sample_id
