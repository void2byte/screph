from __future__ import annotations

"""Domain-neutral transaction preparation for authored linear CV pipelines."""

from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Iterable
from uuid import uuid4

from .models import (
    PipelineSpec,
    PIPELINE_JSON_ROLE,
    PIPELINE_SCHEMA_VERSION,
    PRODUCER,
    advance_pipeline_spec_revision,
    deserialize_pipeline_spec_strict,
    pipeline_spec_semantic_digest,
    pipeline_spec_semantic_payload,
)
from .spec_identity import CVSpecRevision, parse_spec_revision


PipelineMutationNormalizer = Callable[[PipelineSpec], PipelineSpec | None]
PipelineMutationCallable = Callable[[PipelineSpec], object]


def clone_pipeline_spec(spec: PipelineSpec | None) -> PipelineSpec:
    source = spec or PipelineSpec()
    if not isinstance(source, PipelineSpec):
        raise TypeError("Pipeline snapshot source must be PipelineSpec.")
    revision = getattr(source, "revision", None)
    payload = {
        "json_role": PIPELINE_JSON_ROLE,
        "version": deepcopy(getattr(source, "version", 2)),
        "schema_version_semver": PIPELINE_SCHEMA_VERSION,
        "producer": PRODUCER,
        "spec_id": deepcopy(getattr(source, "spec_id", "")),
        "spec_kind": deepcopy(
            getattr(
                getattr(source, "spec_kind", ""),
                "value",
                getattr(source, "spec_kind", ""),
            )
        ),
        "revision": deepcopy(
            revision.to_dict()
            if hasattr(revision, "to_dict")
            else revision
        ),
        "cv_mode": deepcopy(
            getattr(
                getattr(source, "cv_mode", ""),
                "value",
                getattr(source, "cv_mode", ""),
            )
        ),
        "steps": [
            {
                "id": deepcopy(getattr(step, "id", None)),
                "type": deepcopy(getattr(step, "type", None)),
                "enabled": deepcopy(getattr(step, "enabled", None)),
                "params": deepcopy(getattr(step, "params", None)),
            }
            for step in tuple(getattr(source, "steps", ()) or ())
        ],
        "metadata": deepcopy(getattr(source, "metadata", None)),
    }
    return deserialize_pipeline_spec_strict(payload)


class PipelineIdentityPolicy(str, Enum):
    PRESERVE = "preserve"
    REPLACE = "replace"
    ALLOW_REPLACEMENT = "allow_replacement"


@dataclass(frozen=True)
class PipelineMutationExpectation:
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
        if not self.spec_id:
            raise ValueError("Pipeline mutation expectation requires spec_id.")
        if self.authority_generation is not None:
            generation = int(self.authority_generation)
            if generation < 0:
                raise ValueError(
                    "Pipeline authority generation must be non-negative."
                )
            object.__setattr__(self, "authority_generation", generation)


@dataclass(frozen=True)
class PipelineMutationRequest:
    origin: str = "system"
    operation: str = "pipeline_mutation"
    identity_policy: PipelineIdentityPolicy = PipelineIdentityPolicy.PRESERVE
    expectation: PipelineMutationExpectation | None = None
    transaction_id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "origin",
            str(self.origin or "").strip() or "system",
        )
        object.__setattr__(
            self,
            "operation",
            str(self.operation or "").strip() or "pipeline_mutation",
        )
        policy = (
            self.identity_policy
            if isinstance(self.identity_policy, PipelineIdentityPolicy)
            else PipelineIdentityPolicy(
                str(self.identity_policy or "").strip()
            )
        )
        object.__setattr__(self, "identity_policy", policy)
        object.__setattr__(
            self,
            "transaction_id",
            str(self.transaction_id or "").strip() or uuid4().hex,
        )


class PipelineMutationRejected(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = str(code or "").strip() or "pipeline_mutation_rejected"
        super().__init__(str(message or "").strip() or self.code)


@dataclass(frozen=True)
class PipelineMutationOutcome:
    ok: bool = True
    value: object = None
    message: str = ""


@dataclass(frozen=True)
class PreparedPipelineMutation:
    request: PipelineMutationRequest
    base_spec: PipelineSpec
    result_spec: PipelineSpec
    identity_changed: bool
    semantic_changed: bool
    mutator_result: object = None

    @property
    def changed(self) -> bool:
        return bool(self.identity_changed or self.semantic_changed)


class PipelineMutationService:
    def prepare(
        self,
        current: PipelineSpec,
        proposed: PipelineSpec,
        *,
        request: PipelineMutationRequest | None = None,
        normalizers: Iterable[PipelineMutationNormalizer] = (),
        authority_generation: int | None = None,
    ) -> PreparedPipelineMutation:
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
        current: PipelineSpec,
        mutator: PipelineMutationCallable,
        *,
        request: PipelineMutationRequest | None = None,
        normalizers: Iterable[PipelineMutationNormalizer] = (),
        authority_generation: int | None = None,
    ) -> PreparedPipelineMutation:
        if not callable(mutator):
            raise TypeError("Pipeline mutation mutator must be callable.")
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
        current: PipelineSpec,
        *,
        proposed: PipelineSpec | None,
        mutator: PipelineMutationCallable | None,
        request: PipelineMutationRequest | None,
        normalizers: Iterable[PipelineMutationNormalizer],
        authority_generation: int | None,
    ) -> PreparedPipelineMutation:
        intent = request or PipelineMutationRequest()
        base = clone_pipeline_spec(current)
        self._verify_expectation(
            base,
            intent.expectation,
            authority_generation=authority_generation,
        )
        candidate = clone_pipeline_spec(
            proposed if proposed is not None else base
        )
        mutator_result = mutator(candidate) if mutator is not None else None
        if mutator is not None:
            mutator_result = self._validate_mutator_result(mutator_result)
        for normalizer in tuple(normalizers or ()):
            if not callable(normalizer):
                raise TypeError("Pipeline mutation normalizer must be callable.")
            normalized = normalizer(candidate)
            if normalized is not None:
                if not isinstance(normalized, PipelineSpec):
                    raise TypeError(
                        "Pipeline normalizer must return PipelineSpec or None."
                    )
                candidate = clone_pipeline_spec(normalized)

        identity_changed = str(base.spec_id) != str(candidate.spec_id)
        self._verify_identity_policy(
            identity_changed,
            intent.identity_policy,
        )
        semantic_changed = pipeline_spec_semantic_payload(base) != (
            pipeline_spec_semantic_payload(candidate)
        )
        if (
            not identity_changed
            and _unclassified_payload(base) != _unclassified_payload(candidate)
        ):
            raise PipelineMutationRejected(
                "unclassified_change",
                "Pipeline mutation changed authored fields outside semantic "
                "revision classification.",
            )
        if identity_changed:
            candidate.revision = parse_spec_revision(candidate.revision)
        else:
            candidate.revision = base.revision
            advance_pipeline_spec_revision(
                base,
                candidate,
                base_revision=base.revision,
            )
        return PreparedPipelineMutation(
            request=intent,
            base_spec=base,
            result_spec=clone_pipeline_spec(candidate),
            identity_changed=identity_changed,
            semantic_changed=semantic_changed,
            mutator_result=mutator_result,
        )

    @staticmethod
    def _validate_mutator_result(result: object) -> object:
        if result is None:
            return None
        if not isinstance(result, PipelineMutationOutcome):
            raise PipelineMutationRejected(
                "invalid_mutator_outcome",
                "Pipeline mutator must return None or PipelineMutationOutcome.",
            )
        if not result.ok:
            raise PipelineMutationRejected(
                "mutator_rejected",
                result.message or "Pipeline mutator rejected the candidate.",
            )
        return result.value

    @staticmethod
    def _verify_identity_policy(
        identity_changed: bool,
        policy: PipelineIdentityPolicy,
    ) -> None:
        if policy is PipelineIdentityPolicy.PRESERVE and identity_changed:
            raise PipelineMutationRejected(
                "identity_replacement_forbidden",
                "This pipeline mutation must preserve identity.",
            )
        if policy is PipelineIdentityPolicy.REPLACE and not identity_changed:
            raise PipelineMutationRejected(
                "identity_replacement_required",
                "This pipeline mutation requires a new identity.",
            )

    @staticmethod
    def _verify_expectation(
        current: PipelineSpec,
        expectation: PipelineMutationExpectation | None,
        *,
        authority_generation: int | None,
    ) -> None:
        if expectation is None:
            return
        if expectation.authority_generation is not None:
            if authority_generation is None:
                raise PipelineMutationRejected(
                    "authority_generation_unavailable",
                    "Pipeline authority generation is unavailable.",
                )
            if int(authority_generation) != expectation.authority_generation:
                raise PipelineMutationRejected(
                    "stale_authority_generation",
                    "Pipeline authority changed since preview (generation).",
                )
        if str(current.spec_id) != expectation.spec_id:
            raise PipelineMutationRejected(
                "stale_identity",
                "Pipeline changed since preview (identity).",
            )
        if current.revision != expectation.revision:
            raise PipelineMutationRejected(
                "stale_revision",
                "Pipeline changed since preview (revision).",
            )
        if (
            expectation.semantic_digest
            and pipeline_spec_semantic_digest(current)
            != expectation.semantic_digest
        ):
            raise PipelineMutationRejected(
                "stale_semantic_digest",
                "Pipeline changed since preview (digest).",
            )


def _unclassified_payload(spec: PipelineSpec) -> dict[str, object]:
    return {
        "version": int(getattr(spec, "version", 2) or 2),
        "spec_kind": str(
            getattr(getattr(spec, "spec_kind", ""), "value", spec.spec_kind)
            or ""
        ),
        "metadata": dict(getattr(spec, "metadata", {}) or {}),
    }


__all__ = [
    "PipelineIdentityPolicy",
    "PipelineMutationExpectation",
    "PipelineMutationOutcome",
    "PipelineMutationRejected",
    "PipelineMutationRequest",
    "PipelineMutationService",
    "PreparedPipelineMutation",
    "clone_pipeline_spec",
]
