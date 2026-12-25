from __future__ import annotations

from copy import deepcopy

import pytest

from screen_selector.cv.pipeline.models import PipelineSpec, new_step
from screen_selector.cv.pipeline.mutation_service import (
    PipelineIdentityPolicy,
    PipelineMutationExpectation,
    PipelineMutationOutcome,
    PipelineMutationRejected,
    PipelineMutationRequest,
    PipelineMutationService,
)
from screen_selector.cv.pipeline.spec_identity import CVSpecRevision


def test_pipeline_service_isolates_candidate_and_owns_revision():
    current = PipelineSpec()

    prepared = PipelineMutationService().mutate(
        current,
        lambda candidate: candidate.steps.append(new_step("canny")),
        request=PipelineMutationRequest(operation="add_step"),
    )

    assert current.steps == []
    assert len(prepared.result_spec.steps) == 1
    assert prepared.result_spec.revision == CVSpecRevision(semantic=1)


def test_pipeline_normalization_is_classified_before_revision():
    current = PipelineSpec(
        steps=[new_step("text_ocr"), new_step("canny")],
    )

    def _ocr_last(candidate):
        candidate.steps = [candidate.steps[1], candidate.steps[0]]

    prepared = PipelineMutationService().prepare(
        current,
        deepcopy(current),
        request=PipelineMutationRequest(operation="normalize_ocr"),
        normalizers=(_ocr_last,),
    )

    assert [step.type for step in prepared.result_spec.steps] == [
        "canny",
        "text_ocr",
    ]
    assert prepared.result_spec.revision.semantic == 1


def test_pipeline_service_rejects_unclassified_metadata_hitchhiking():
    current = PipelineSpec(steps=[new_step("canny")])
    proposed = deepcopy(current)
    proposed.steps[0].enabled = False
    proposed.metadata["origin"] = "hidden"

    with pytest.raises(PipelineMutationRejected) as exc_info:
        PipelineMutationService().prepare(
            current,
            proposed,
            request=PipelineMutationRequest(operation="hidden_metadata"),
        )

    assert exc_info.value.code == "unclassified_change"


def test_pipeline_identity_replacement_keeps_independent_revision():
    current = PipelineSpec(
        revision=CVSpecRevision(semantic=7),
    )
    replacement = PipelineSpec(
        revision=CVSpecRevision(semantic=2),
    )

    prepared = PipelineMutationService().prepare(
        current,
        replacement,
        request=PipelineMutationRequest(
            operation="replace",
            identity_policy=PipelineIdentityPolicy.REPLACE,
        ),
    )

    assert prepared.identity_changed
    assert prepared.result_spec.revision.semantic == 2


def test_pipeline_failed_mutator_cannot_publish_partial_candidate():
    current = PipelineSpec()

    def _fail(candidate):
        candidate.steps.append(new_step("canny"))
        return PipelineMutationOutcome(ok=False, message="failed")

    with pytest.raises(PipelineMutationRejected) as exc_info:
        PipelineMutationService().mutate(
            current,
            _fail,
            request=PipelineMutationRequest(operation="partial"),
        )

    assert exc_info.value.code == "mutator_rejected"
    assert current.steps == []


def test_pipeline_authority_generation_closes_aba_guard():
    current = PipelineSpec()
    expectation = PipelineMutationExpectation(
        spec_id=current.spec_id,
        revision=current.revision,
        authority_generation=1,
    )

    with pytest.raises(PipelineMutationRejected) as exc_info:
        PipelineMutationService().prepare(
            current,
            deepcopy(current),
            request=PipelineMutationRequest(
                operation="guarded",
                expectation=expectation,
            ),
            authority_generation=3,
        )

    assert exc_info.value.code == "stale_authority_generation"


def test_pipeline_service_ignores_candidate_injected_revision():
    current = PipelineSpec(revision=CVSpecRevision(semantic=4))
    proposed = deepcopy(current)
    proposed.steps.append(new_step("canny"))
    proposed.revision = CVSpecRevision(semantic=100)

    prepared = PipelineMutationService().prepare(
        current,
        proposed,
        request=PipelineMutationRequest(operation="inject_revision"),
    )

    assert prepared.result_spec.revision == CVSpecRevision(semantic=5)


def test_pipeline_service_enforces_identity_policies():
    current = PipelineSpec()
    replacement = PipelineSpec()

    with pytest.raises(PipelineMutationRejected) as preserve_error:
        PipelineMutationService().prepare(
            current,
            replacement,
            request=PipelineMutationRequest(
                operation="preserve",
                identity_policy=PipelineIdentityPolicy.PRESERVE,
            ),
        )
    with pytest.raises(PipelineMutationRejected) as replace_error:
        PipelineMutationService().prepare(
            current,
            deepcopy(current),
            request=PipelineMutationRequest(
                operation="replace",
                identity_policy=PipelineIdentityPolicy.REPLACE,
            ),
        )

    assert preserve_error.value.code == "identity_replacement_forbidden"
    assert replace_error.value.code == "identity_replacement_required"


def test_pipeline_service_rejects_stale_semantic_digest():
    current = PipelineSpec()
    expectation = PipelineMutationExpectation(
        spec_id=current.spec_id,
        revision=current.revision,
        semantic_digest="not-the-current-digest",
    )

    with pytest.raises(PipelineMutationRejected) as exc_info:
        PipelineMutationService().prepare(
            current,
            deepcopy(current),
            request=PipelineMutationRequest(
                operation="guarded",
                expectation=expectation,
            ),
        )

    assert exc_info.value.code == "stale_semantic_digest"


def test_pipeline_service_rejects_ambiguous_mutator_result():
    current = PipelineSpec()

    with pytest.raises(PipelineMutationRejected) as exc_info:
        PipelineMutationService().mutate(
            current,
            lambda _candidate: True,
            request=PipelineMutationRequest(operation="ambiguous"),
        )

    assert exc_info.value.code == "invalid_mutator_outcome"


def test_pipeline_service_strict_clone_rejects_duplicate_step_ids():
    current = PipelineSpec(
        steps=[
            new_step("canny"),
            new_step("hsv_mask"),
        ]
    )
    current.steps[1].id = current.steps[0].id

    with pytest.raises(Exception, match="Duplicate pipeline step id"):
        PipelineMutationService().prepare(
            current,
            deepcopy(current),
            request=PipelineMutationRequest(operation="duplicate_ids"),
        )
