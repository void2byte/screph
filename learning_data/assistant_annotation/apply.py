"""Reviewed proposals enter the existing store through one atomic command."""

from dataclasses import dataclass
from uuid import uuid4

from ..classification_store import ClassificationDraftStore, ReviewState
from ..detection_store import (
    DetectionDraftStore,
    NewDetectionObject,
    AnnotationSourceKind,
    DetectionReviewState,
)
from ..segmentation_store import (
    NewSegmentationInstance,
    SegmentationSourceKind,
    SegmentationReviewState,
)
from ..source_evidence import encode_source_evidence_link
from .plan import (
    AnnotationPlan,
    PlannedAnnotationImage,
    require_plan_current,
    is_unannotated,
    sample_group,
)
from .proposals import parse_proposal
import json


@dataclass(frozen=True)
class PreparedAnnotations:
    plan: AnnotationPlan
    proposals: tuple
    definitions: tuple
    receipt_ref: str


def prepare_annotation_proposals(
    artifacts, plan, proposals, *, model, shape, checkpoint=lambda: None
):
    inputs = {sample.sample_id: sample for sample in plan.samples}
    proposals = tuple(proposals)
    if not proposals or len({p.sample_id for p in proposals}) != len(proposals):
        raise ValueError("Select distinct image proposals")
    inspected = {e.sample.sample_id: e.sample for e in plan.examples}
    inspected.update(
        {p.sample_id: inputs[p.sample_id] for p in proposals if p.sample_id in inputs}
    )
    for sample in inspected.values():
        if artifacts.current_digest(sample.artifact_ref) != sample.content_sha256:
            raise ValueError("An input image or labeled example changed")
    for proposal in proposals:
        checkpoint()
        sample = inputs.get(proposal.sample_id)
        if sample is None or not is_unannotated(sample):
            raise ValueError("An image changed or already has annotations")
        checked = parse_proposal(
            json.dumps(proposal.as_dict()), sample=sample, plan=plan, shape=shape
        )
        if checked != proposal or not (proposal.regions or proposal.label_id):
            raise ValueError("An empty response is not a negative training label")
    # Evidence is immutable; publication failure happens before any SQLite write.
    receipt = artifacts.write_json(
        f"agent-annotations/{plan.job_id}/proposal.json",
        {
            "format": "screph.agent-annotation.v1",
            "draft_id": plan.draft_id,
            "draft_revision": plan.revision,
            "input_revision": plan.input_revision,
            "model": {"profile_id": model.profile_id, "model_id": model.model_id},
            "examples": [
                {
                    "sample_id": e.sample.sample_id,
                    "class_id": e.class_id,
                    "content_sha256": e.sample.content_sha256,
                }
                for e in plan.examples
            ],
            "proposals": [p.as_dict() for p in proposals],
            "provenance": {
                "route": "assistant_dataset_annotation",
                "review": "human_selected; needs_review",
            },
        },
        producer="learning_data.assistant_annotation",
    )
    definitions, mask_bytes = [], 0
    for proposal in proposals:
        sample = inputs[proposal.sample_id]
        source = encode_source_evidence_link(
            receipt.artifact_ref,
            receipt.content_sha256,
            sample.sample_id,
            sample_group(sample),
        )
        for region in proposal.regions:
            checkpoint()
            if plan.task_ref.startswith("detection."):
                definition = NewDetectionObject(
                    "object:" + uuid4().hex,
                    sample.sample_id,
                    region.class_id,
                    region.bounds,
                    AnnotationSourceKind.ASSISTANT,
                    source,
                )
            else:
                mask = region.mask(sample.width, sample.height)
                mask_bytes += len(mask.packed_bits)
                if mask_bytes > 64 * 1024 * 1024:
                    raise ValueError(
                        "Select fewer masks per apply operation (64 MiB limit)"
                    )
                definition = NewSegmentationInstance(
                    "instance:" + uuid4().hex,
                    sample.sample_id,
                    region.class_id,
                    mask,
                    SegmentationSourceKind.ASSISTANT,
                    source,
                )
            definitions.append(definition)
    return PreparedAnnotations(
        plan, proposals, tuple(definitions), receipt.artifact_ref
    )


def apply_annotation_proposals(store, artifacts, plan, prepared):
    if prepared.plan != plan:
        raise ValueError("Prepared annotations belong to a different dataset plan")
    require_plan_current(store, plan)
    inputs = {sample.sample_id: sample for sample in plan.samples}
    definitions_by_sample = {}
    for definition in prepared.definitions:
        definitions_by_sample.setdefault(definition.sample_id, []).append(definition)
    changed = []
    with store.atomic_write():
        require_plan_current(store, plan)
        selected_ids = {proposal.sample_id for proposal in prepared.proposals}
        incoming = tuple(
            image for image in plan.incoming_samples if image.sample_id in selected_ids
        )
        if incoming:
            if len({image.sample_id for image in incoming}) != len(incoming):
                raise ValueError("Incoming image identities are not distinct")
            for image in incoming:
                if inputs.get(image.sample_id) != PlannedAnnotationImage.from_import(
                    image
                ):
                    raise ValueError("Incoming media differs from the reviewed image")
            if store.existing_media_digests(
                image.artifact.content_sha256 for image in incoming
            ):
                raise ValueError("Incoming images already exist in the destination")
            store.add_samples(incoming, expected_revision=store.revision)
        for proposal in prepared.proposals:
            sample = inputs[proposal.sample_id]
            actual = store.get_sample(sample.sample_id)
            matches = (
                sample.matches_sample(actual)
                if isinstance(sample, PlannedAnnotationImage)
                else actual == sample
            )
            if (
                not matches
                or not is_unannotated(actual)
                or artifacts.current_digest(sample.artifact_ref)
                != sample.content_sha256
            ):
                raise ValueError("An image changed or already has annotations")
            definitions = tuple(definitions_by_sample.get(sample.sample_id, ()))
            if isinstance(store, ClassificationDraftStore):
                store.set_label(
                    (sample.sample_id,),
                    proposal.label_id,
                    expected_revision=store.revision,
                )
                store.set_review_state(
                    (sample.sample_id,),
                    ReviewState.NEEDS_REVIEW,
                    expected_revision=store.revision,
                )
                if (
                    store.get_sample(sample.sample_id).state.label_id
                    != proposal.label_id
                ):
                    raise ValueError(
                        "Stored label does not match the reviewed proposal"
                    )
            elif isinstance(store, DetectionDraftStore):
                for definition in definitions:
                    result = store.add_object(
                        definition, expected_revision=store.revision
                    )
                    if result.as_new() != definition:
                        raise ValueError("Stored detection differs from its proposal")
                store.update_sample_workflow(
                    sample.sample_id,
                    review_state=DetectionReviewState.NEEDS_REVIEW,
                    expected_revision=store.revision,
                )
            else:
                results = store.add_instances(
                    definitions, expected_revision=store.revision
                )
                if tuple(item.as_new() for item in results) != definitions:
                    raise ValueError("Stored masks differ from their proposals")
                store.update_sample_workflow(
                    sample.sample_id,
                    review_state=SegmentationReviewState.NEEDS_REVIEW,
                    expected_revision=store.revision,
                )
            changed.append(sample.sample_id)
    return tuple(changed), prepared.receipt_ref
