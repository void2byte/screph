from __future__ import annotations

"""Domain-neutral transaction preparation for authored processing graphs.

The service deliberately has no Qt, agent, persistence, or mode-workflow
dependencies.  Callers provide optional normalizers and own the final
observable commit.  This keeps revision and stale-base decisions in one place
without making the common CV core an Industrial/UAV/Ground workflow owner.
"""

import copy
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Iterable
from uuid import uuid4

from ..spec_identity import CVSpecRevision, parse_spec_revision
from .models import (
    GraphSpec,
    advance_graph_spec_revision,
    deserialize_graph_spec_strict,
    graph_spec_change_flags,
    graph_spec_semantic_digest,
    serialize_graph_spec,
)


GraphMutationNormalizer = Callable[[GraphSpec], GraphSpec | None]
GraphMutationCallable = Callable[[GraphSpec], object]


def clone_graph_spec(spec: GraphSpec | None) -> GraphSpec:
    """Return a detached snapshot validated by the current strict schema."""

    source = spec or GraphSpec()
    if not isinstance(source, GraphSpec):
        raise TypeError("Graph snapshot source must be GraphSpec.")
    payload = serialize_graph_spec(copy.deepcopy(source))
    return deserialize_graph_spec_strict(payload)


class GraphIdentityPolicy(str, Enum):
    """Allowed relationship between the base and result identities."""

    PRESERVE = "preserve"
    REPLACE = "replace"
    ALLOW_REPLACEMENT = "allow_replacement"


@dataclass(frozen=True)
class GraphMutationExpectation:
    """Optimistic-concurrency guard captured from a previously observed base."""

    spec_id: str
    revision: CVSpecRevision
    semantic_digest: str = ""
    authority_generation: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "spec_id", str(self.spec_id or "").strip())
        object.__setattr__(self, "revision", parse_spec_revision(self.revision))
        object.__setattr__(
            self,
            "semantic_digest",
            str(self.semantic_digest or "").strip(),
        )
        if self.authority_generation is not None:
            generation = int(self.authority_generation)
            if generation < 0:
                raise ValueError(
                    "Graph authority generation must be non-negative."
                )
            object.__setattr__(self, "authority_generation", generation)
        if not self.spec_id:
            raise ValueError("Graph mutation expectation requires spec_id.")


@dataclass(frozen=True)
class GraphMutationRequest:
    """Intent and authority constraints for one authored graph transition."""

    origin: str = "system"
    operation: str = "graph_mutation"
    identity_policy: GraphIdentityPolicy = GraphIdentityPolicy.PRESERVE
    expectation: GraphMutationExpectation | None = None
    transaction_id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        origin = str(self.origin or "").strip() or "system"
        operation = str(self.operation or "").strip() or "graph_mutation"
        policy = (
            self.identity_policy
            if isinstance(self.identity_policy, GraphIdentityPolicy)
            else GraphIdentityPolicy(str(self.identity_policy or "").strip())
        )
        transaction_id = str(self.transaction_id or "").strip() or uuid4().hex
        object.__setattr__(self, "origin", origin)
        object.__setattr__(self, "operation", operation)
        object.__setattr__(self, "identity_policy", policy)
        object.__setattr__(self, "transaction_id", transaction_id)


class GraphMutationRejected(RuntimeError):
    """A fail-closed graph transaction rejection with a stable reason code."""

    def __init__(self, code: str, message: str):
        self.code = str(code or "").strip() or "graph_mutation_rejected"
        super().__init__(str(message or "").strip() or self.code)


@dataclass(frozen=True)
class GraphMutationOutcome:
    """Explicit success/failure result returned by a service mutator."""

    ok: bool = True
    value: object = None
    message: str = ""


@dataclass(frozen=True)
class PreparedGraphMutation:
    """Detached result of graph mutation preparation, ready for one commit."""

    request: GraphMutationRequest
    base_spec: GraphSpec
    result_spec: GraphSpec
    identity_changed: bool
    semantic_changed: bool
    layout_changed: bool
    mutator_result: object = None

    @property
    def changed(self) -> bool:
        return bool(
            self.identity_changed
            or self.semantic_changed
            or self.layout_changed
        )

    @property
    def change_kind(self) -> str:
        if self.identity_changed:
            return "identity_replacement"
        if self.semantic_changed and self.layout_changed:
            return "semantic_and_layout"
        if self.semantic_changed:
            return "semantic"
        if self.layout_changed:
            return "layout"
        return "none"


class GraphMutationService:
    """Prepare isolated, revision-owned GraphSpec transitions."""

    def prepare(
        self,
        current: GraphSpec,
        proposed: GraphSpec,
        *,
        request: GraphMutationRequest | None = None,
        normalizers: Iterable[GraphMutationNormalizer] = (),
        authority_generation: int | None = None,
    ) -> PreparedGraphMutation:
        return self._prepare(
            current,
            proposed=proposed,
            mutator=None,
            request=request,
            normalizers=normalizers,
            authority_generation=authority_generation,
        )

    def mutate(
        self,
        current: GraphSpec,
        mutator: GraphMutationCallable,
        *,
        request: GraphMutationRequest | None = None,
        normalizers: Iterable[GraphMutationNormalizer] = (),
        authority_generation: int | None = None,
    ) -> PreparedGraphMutation:
        if not callable(mutator):
            raise TypeError("Graph mutation mutator must be callable.")
        return self._prepare(
            current,
            proposed=None,
            mutator=mutator,
            request=request,
            normalizers=normalizers,
            authority_generation=authority_generation,
        )

    def _prepare(
        self,
        current: GraphSpec,
        *,
        proposed: GraphSpec | None,
        mutator: GraphMutationCallable | None,
        request: GraphMutationRequest | None,
        normalizers: Iterable[GraphMutationNormalizer],
        authority_generation: int | None,
    ) -> PreparedGraphMutation:
        intent = request or GraphMutationRequest()
        base = clone_graph_spec(current)
        self._verify_expectation(
            base,
            intent.expectation,
            authority_generation=authority_generation,
        )

        candidate = clone_graph_spec(proposed if proposed is not None else base)
        mutator_result = mutator(candidate) if mutator is not None else None
        if mutator is not None:
            mutator_result = self._validate_mutator_result(mutator_result)
        for normalizer in tuple(normalizers or ()):
            if not callable(normalizer):
                raise TypeError("Graph mutation normalizer must be callable.")
            normalized = normalizer(candidate)
            if normalized is not None:
                if not isinstance(normalized, GraphSpec):
                    raise TypeError(
                        "Graph mutation normalizer must return GraphSpec or None."
                    )
                candidate = clone_graph_spec(normalized)

        base_id = str(base.spec_id or "")
        result_id = str(candidate.spec_id or "")
        identity_changed = base_id != result_id
        self._verify_identity_policy(
            identity_changed=identity_changed,
            policy=intent.identity_policy,
        )

        semantic_changed, layout_changed = graph_spec_change_flags(
            base,
            candidate,
        )
        if (
            not identity_changed
            and _graph_unclassified_payload(base)
            != _graph_unclassified_payload(candidate)
        ):
            raise GraphMutationRejected(
                "unclassified_change",
                "Graph mutation changed authored fields outside semantic/layout "
                "revision classification.",
            )
        if identity_changed:
            # A replacement begins or resumes its own independent revision
            # domain.  Never cross-bump it from the outgoing identity.
            candidate.revision = parse_spec_revision(candidate.revision)
        else:
            # The service, not a caller-supplied candidate, owns revision
            # advancement.  Discard speculative/high revisions first.
            candidate.revision = base.revision
            advance_graph_spec_revision(
                base,
                candidate,
                base_revision=base.revision,
            )

        return PreparedGraphMutation(
            request=intent,
            base_spec=base,
            result_spec=clone_graph_spec(candidate),
            identity_changed=identity_changed,
            semantic_changed=semantic_changed,
            layout_changed=layout_changed,
            mutator_result=mutator_result,
        )

    @staticmethod
    def _validate_mutator_result(result: object) -> object:
        if result is None:
            return None
        if not isinstance(result, GraphMutationOutcome):
            raise GraphMutationRejected(
                "invalid_mutator_outcome",
                "Graph mutator must return None or GraphMutationOutcome.",
            )
        if not result.ok:
            raise GraphMutationRejected(
                "mutator_rejected",
                result.message or "Graph mutator rejected the candidate.",
            )
        return result.value

    @staticmethod
    def _verify_expectation(
        current: GraphSpec,
        expectation: GraphMutationExpectation | None,
        *,
        authority_generation: int | None,
    ) -> None:
        if expectation is None:
            return
        if expectation.authority_generation is not None:
            if authority_generation is None:
                raise GraphMutationRejected(
                    "authority_generation_unavailable",
                    "Graph authority generation is unavailable for guarded "
                    "mutation.",
                )
            if int(authority_generation) != expectation.authority_generation:
                raise GraphMutationRejected(
                    "stale_authority_generation",
                    "Graph authority changed since the mutation was prepared "
                    "(generation).",
                )
        if str(current.spec_id or "") != expectation.spec_id:
            raise GraphMutationRejected(
                "stale_identity",
                "Graph spec changed since the mutation was prepared (identity).",
            )
        if current.revision != expectation.revision:
            raise GraphMutationRejected(
                "stale_revision",
                "Graph spec changed since the mutation was prepared (revision).",
            )
        if (
            expectation.semantic_digest
            and graph_spec_semantic_digest(current)
            != expectation.semantic_digest
        ):
            raise GraphMutationRejected(
                "stale_semantic_digest",
                "Graph spec changed since the mutation was prepared (digest).",
            )

    @staticmethod
    def _verify_identity_policy(
        *,
        identity_changed: bool,
        policy: GraphIdentityPolicy,
    ) -> None:
        if policy is GraphIdentityPolicy.PRESERVE and identity_changed:
            raise GraphMutationRejected(
                "identity_replacement_forbidden",
                "This graph mutation must preserve the current spec identity.",
            )
        if policy is GraphIdentityPolicy.REPLACE and not identity_changed:
            raise GraphMutationRejected(
                "identity_replacement_required",
                "This graph mutation requires a new spec identity.",
            )


_UNCLASSIFIED_ROOT_METADATA_FIELDS = frozenset(
    {
        "fixture_id",
        "legacy_fields_removed",
        "migration_warnings",
        "origin",
        "schema_version_from",
        "schema_version_to",
        "validation_errors",
    }
)


def _graph_unclassified_payload(spec: GraphSpec) -> dict[str, object]:
    metadata = dict(getattr(spec, "metadata", {}) or {})
    return {
        "version": int(getattr(spec, "version", 1) or 1),
        "spec_kind": str(
            getattr(getattr(spec, "spec_kind", ""), "value", spec.spec_kind)
            or ""
        ),
        "metadata": {
            key: metadata.get(key)
            for key in sorted(_UNCLASSIFIED_ROOT_METADATA_FIELDS)
            if key in metadata
        },
    }


__all__ = [
    "GraphIdentityPolicy",
    "GraphMutationExpectation",
    "GraphMutationOutcome",
    "GraphMutationRejected",
    "GraphMutationRequest",
    "GraphMutationService",
    "PreparedGraphMutation",
    "clone_graph_spec",
]
