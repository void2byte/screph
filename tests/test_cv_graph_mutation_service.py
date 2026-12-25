from __future__ import annotations

from copy import deepcopy

import pytest

from screen_selector.cv.pipeline.method_graph_ui.catalog import build_graph_node
from screen_selector.cv.pipeline.method_graph_ui.models import (
    GraphSpec,
    GraphSpecDecodeError,
)
from screen_selector.cv.pipeline.method_graph_ui.mutation_service import (
    GraphIdentityPolicy,
    GraphMutationExpectation,
    GraphMutationOutcome,
    GraphMutationRejected,
    GraphMutationRequest,
    GraphMutationService,
)
from screen_selector.cv.pipeline.spec_identity import CVSpecRevision


def _service() -> GraphMutationService:
    return GraphMutationService()


def test_mutation_is_isolated_and_service_owns_semantic_revision():
    current = GraphSpec()

    prepared = _service().mutate(
        current,
        lambda candidate: candidate.nodes.append(build_graph_node("canny")),
        request=GraphMutationRequest(operation="add_node"),
    )

    assert current.nodes == []
    assert len(prepared.result_spec.nodes) == 1
    assert prepared.semantic_changed is True
    assert prepared.layout_changed is True
    assert prepared.result_spec.revision == CVSpecRevision(semantic=1, layout=1)


def test_layout_only_mutation_advances_only_layout_revision():
    current = GraphSpec(nodes=[build_graph_node("canny", node_id="canny")])

    prepared = _service().mutate(
        current,
        lambda candidate: setattr(candidate.nodes[0], "position", (40.0, 80.0)),
        request=GraphMutationRequest(operation="move_node"),
    )

    assert prepared.semantic_changed is False
    assert prepared.layout_changed is True
    assert prepared.result_spec.revision == CVSpecRevision(semantic=0, layout=1)


def test_candidate_cannot_inject_or_skip_service_owned_revision():
    current = GraphSpec(
        nodes=[build_graph_node("canny", node_id="canny")],
        revision=CVSpecRevision(semantic=4, layout=7),
    )
    proposed = deepcopy(current)
    proposed.nodes[0].enabled = False
    proposed.revision = CVSpecRevision(semantic=900, layout=800)

    prepared = _service().prepare(
        current,
        proposed,
        request=GraphMutationRequest(operation="disable_node"),
    )

    assert prepared.result_spec.revision == CVSpecRevision(
        semantic=5,
        layout=7,
    )


@pytest.mark.parametrize(
    ("policy", "replacement", "code"),
    [
        (
            GraphIdentityPolicy.PRESERVE,
            True,
            "identity_replacement_forbidden",
        ),
        (
            GraphIdentityPolicy.REPLACE,
            False,
            "identity_replacement_required",
        ),
    ],
)
def test_identity_policy_fails_closed(policy, replacement, code):
    current = GraphSpec()
    proposed = GraphSpec() if replacement else deepcopy(current)

    with pytest.raises(GraphMutationRejected) as exc_info:
        _service().prepare(
            current,
            proposed,
            request=GraphMutationRequest(
                operation="identity_policy_test",
                identity_policy=policy,
            ),
        )

    assert exc_info.value.code == code


def test_identity_replacement_keeps_independent_revision_domain():
    current = GraphSpec(revision=CVSpecRevision(semantic=12, layout=9))
    replacement = GraphSpec(
        revision=CVSpecRevision(semantic=2, layout=3),
    )

    prepared = _service().prepare(
        current,
        replacement,
        request=GraphMutationRequest(
            operation="replace_graph",
            identity_policy=GraphIdentityPolicy.REPLACE,
        ),
    )

    assert prepared.identity_changed is True
    assert prepared.result_spec.revision == CVSpecRevision(semantic=2, layout=3)


@pytest.mark.parametrize(
    ("expectation", "code"),
    [
        (
            GraphMutationExpectation(
                spec_id="graph-other",
                revision=CVSpecRevision(),
            ),
            "stale_identity",
        ),
        (
            GraphMutationExpectation(
                spec_id="__CURRENT__",
                revision=CVSpecRevision(semantic=1),
            ),
            "stale_revision",
        ),
        (
            GraphMutationExpectation(
                spec_id="__CURRENT__",
                revision=CVSpecRevision(),
                semantic_digest="sha256:not-current",
            ),
            "stale_semantic_digest",
        ),
    ],
)
def test_expectation_rejects_stale_base(expectation, code):
    current = GraphSpec()
    if expectation.spec_id == "__CURRENT__":
        expectation = GraphMutationExpectation(
            spec_id=current.spec_id,
            revision=expectation.revision,
            semantic_digest=expectation.semantic_digest,
        )

    with pytest.raises(GraphMutationRejected) as exc_info:
        _service().prepare(
            current,
            deepcopy(current),
            request=GraphMutationRequest(
                operation="guarded",
                expectation=expectation,
            ),
        )

    assert exc_info.value.code == code


def test_normalizer_changes_are_classified_before_revision_advance():
    current = GraphSpec()

    def _add_required(candidate):
        candidate.nodes.append(
            build_graph_node("source_image", node_id="graph-source-image")
        )

    prepared = _service().prepare(
        current,
        deepcopy(current),
        request=GraphMutationRequest(operation="migrate_graph"),
        normalizers=(_add_required,),
    )

    assert prepared.semantic_changed is True
    assert prepared.layout_changed is True
    assert prepared.result_spec.revision == CVSpecRevision(semantic=1, layout=1)


def test_unclassified_metadata_change_is_rejected_even_with_semantic_edit():
    current = GraphSpec(nodes=[build_graph_node("canny", node_id="canny")])
    proposed = deepcopy(current)
    proposed.nodes[0].enabled = False
    proposed.metadata["origin"] = "side-channel"

    with pytest.raises(GraphMutationRejected) as exc_info:
        _service().prepare(
            current,
            proposed,
            request=GraphMutationRequest(operation="mixed_hidden_change"),
        )

    assert exc_info.value.code == "unclassified_change"


def test_failed_typed_mutator_outcome_cannot_publish_partial_candidate():
    current = GraphSpec()

    def _partial_failure(candidate):
        candidate.nodes.append(build_graph_node("canny"))
        return GraphMutationOutcome(ok=False, message="deliberate failure")

    with pytest.raises(GraphMutationRejected) as exc_info:
        _service().mutate(
            current,
            _partial_failure,
            request=GraphMutationRequest(operation="partial_failure"),
        )

    assert exc_info.value.code == "mutator_rejected"
    assert current.nodes == []


def test_ambiguous_mutator_result_is_rejected():
    with pytest.raises(GraphMutationRejected) as exc_info:
        _service().mutate(
            GraphSpec(),
            lambda _candidate: False,
            request=GraphMutationRequest(operation="ambiguous_result"),
        )

    assert exc_info.value.code == "invalid_mutator_outcome"


def test_clone_uses_strict_schema_validation_without_implicit_id_repair():
    duplicate = build_graph_node("canny", node_id="duplicate")
    invalid = GraphSpec(nodes=[duplicate, deepcopy(duplicate)])

    with pytest.raises(GraphSpecDecodeError):
        _service().prepare(
            invalid,
            deepcopy(invalid),
            request=GraphMutationRequest(operation="strict_clone"),
        )


def test_authority_generation_closes_aba_guard():
    current = GraphSpec()
    expectation = GraphMutationExpectation(
        spec_id=current.spec_id,
        revision=current.revision,
        authority_generation=4,
    )

    with pytest.raises(GraphMutationRejected) as exc_info:
        _service().prepare(
            current,
            deepcopy(current),
            request=GraphMutationRequest(
                operation="aba_guard",
                expectation=expectation,
            ),
            authority_generation=6,
        )

    assert exc_info.value.code == "stale_authority_generation"
