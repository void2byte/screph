"""Deterministic, read-only recipe advice for one exact training context."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType

from .contracts import (
    ADVISABLE_RECIPE_FIELDS,
    AUGMENTATION_OFF_REF,
    AUGMENTATION_STANDARD_REF,
    RecipePatchEntry,
    RecipePatchValue,
    RecipeUnchangedReason,
    RuntimeCapabilityEvidence,
    TrainingDatasetProfile,
    TrainingRecipeAdvice,
    TrainingRecipeAdviceRequest,
)
from .search_space import (
    TrainingSearchSpacePolicy,
    training_search_space_policy,
)
from ..model_catalog import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    training_backend_for_model,
    validate_training_model_image_size,
)
from ..training_mode_policy import (
    require_current_profile_action_allowed,
    require_training_model_allowed,
    training_mode_policy,
)

RECIPE_ADVICE_ACTION_ID = "training.recipe.advise"
RECIPE_ADVISOR_POLICY_REF = "recipe-advisor:deterministic-heuristics"
RECIPE_ADVISOR_POLICY_REVISION = "1.0.0"

RUNTIME_CAPACITY_UNCONFIRMED_WARNING = "recipe_advisor.runtime_capacity_unconfirmed"
NO_QUALIFIED_BATCH_WARNING = "recipe_advisor.no_qualified_batch_within_capacity"
NO_QUALIFIED_IMAGE_WARNING = "recipe_advisor.no_qualified_image_within_capacity"
FIXED_IMAGE_CAPACITY_WARNING = "recipe_advisor.fixed_image_exceeds_capacity"

RECIPE_ADVICE_RATIONALE_TEXT = MappingProxyType(
    {
        "recipe_advisor.learning_rate.outside_closed_range": (
            "The current learning rate is outside the qualified closed range; "
            "use the family policy default."
        ),
        "recipe_advisor.learning_rate.small_or_imbalanced_dataset": (
            "Use the conservative family default for a small or strongly "
            "imbalanced training set."
        ),
        "recipe_advisor.learning_rate.within_policy": (
            "The current learning rate is already inside the qualified range."
        ),
        "recipe_advisor.batch_size.outside_closed_set": (
            "Move the batch size to the nearest qualified value that fits the "
            "confirmed runtime and dataset capacity."
        ),
        "recipe_advisor.batch_size.exceeds_confirmed_capacity": (
            "Reduce the batch size to the largest qualified value within the "
            "confirmed runtime and dataset capacity."
        ),
        "recipe_advisor.batch_size.runtime_capacity_unconfirmed": (
            "Keep the batch size unchanged because no qualified runtime-capacity "
            "evidence was supplied."
        ),
        "recipe_advisor.batch_size.no_qualified_value_within_capacity": (
            "Keep the batch size unchanged because the confirmed capacity does "
            "not contain any qualified value."
        ),
        "recipe_advisor.batch_size.within_policy_and_capacity": (
            "The current batch size is qualified and fits the confirmed capacity."
        ),
        "recipe_advisor.image_size.outside_closed_set": (
            "Move the image size to a qualified value without exceeding confirmed "
            "runtime capacity."
        ),
        "recipe_advisor.image_size.small_annotations": (
            "Use a larger qualified input for evidence containing many small "
            "objects or masks."
        ),
        "recipe_advisor.image_size.exceeds_confirmed_capacity": (
            "Reduce the image size to the largest qualified value within confirmed "
            "runtime capacity."
        ),
        "recipe_advisor.image_size.fixed_by_model": (
            "The model catalog fixes this architecture's input size."
        ),
        "recipe_advisor.image_size.runtime_capacity_unconfirmed": (
            "Keep the image size unchanged because increasing it requires "
            "qualified runtime-capacity evidence."
        ),
        "recipe_advisor.image_size.no_qualified_value_within_capacity": (
            "Keep the image size unchanged because the confirmed capacity does "
            "not contain any qualified value."
        ),
        "recipe_advisor.image_size.within_policy": (
            "The current image size is qualified and the dataset profile does not "
            "justify a change."
        ),
        "recipe_advisor.augmentation.small_or_imbalanced_dataset": (
            "Enable the qualified standard augmentation recipe for a small, rare, "
            "or strongly imbalanced training set."
        ),
        "recipe_advisor.augmentation.already_standard": (
            "The qualified standard augmentation recipe is already enabled."
        ),
        "recipe_advisor.augmentation.insufficient_class_evidence": (
            "Keep augmentation unchanged because at least one class has fewer than "
            "two training examples."
        ),
        "recipe_advisor.augmentation.not_indicated": (
            "The current dataset profile does not justify changing augmentation."
        ),
    }
)


class TrainingRecipeAdvisorError(ValueError):
    """Raised when an advice request is not valid for the current policies."""


class TrainingRecipeAdviceStaleError(TrainingRecipeAdvisorError):
    """Raised when an Advice no longer matches its complete input context."""


@dataclass(frozen=True, slots=True)
class _Decision:
    after: RecipePatchValue | None
    rationale_code: str
    evidence_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.rationale_code not in RECIPE_ADVICE_RATIONALE_TEXT:
            raise TrainingRecipeAdvisorError(
                f"Undocumented recipe-advice rationale: {self.rationale_code!r}"
            )
        if self.after is None and self.evidence_refs:
            raise TrainingRecipeAdvisorError(
                "Unchanged recipe decision cannot contain evidence refs"
            )
        if self.after is not None and not self.evidence_refs:
            raise TrainingRecipeAdvisorError(
                "Changed recipe decision requires evidence refs"
            )


def advise_training_recipe(
    request: TrainingRecipeAdviceRequest,
) -> TrainingRecipeAdvice:
    """Return a deterministic preview patch without mutating training state."""

    if not isinstance(request, TrainingRecipeAdviceRequest):
        raise TypeError("request must be TrainingRecipeAdviceRequest")
    policy = _resolve_request_policy(request)
    evidence = _base_evidence_refs(request.dataset_profile, policy)
    warnings = set(request.dataset_profile.warnings)

    learning_rate = _learning_rate_decision(request, policy, evidence)
    batch_size = _batch_size_decision(request, policy, evidence, warnings)
    image_size = _image_size_decision(request, policy, evidence, warnings)
    augmentation = _augmentation_decision(request, evidence)
    decisions = {
        "learning_rate": learning_rate,
        "batch_size": batch_size,
        "image_size": image_size,
        "augmentation_recipe_ref": augmentation,
    }

    patches: list[RecipePatchEntry] = []
    unchanged: list[RecipeUnchangedReason] = []
    for field in ADVISABLE_RECIPE_FIELDS:
        decision = decisions[field]
        before = _recipe_field_value(request, field)
        if decision.after is None:
            unchanged.append(
                RecipeUnchangedReason(
                    field=field,
                    reason_code=decision.rationale_code,
                )
            )
            continue
        patches.append(
            RecipePatchEntry(
                field=field,
                before=before,
                after=decision.after,
                rationale_code=decision.rationale_code,
                evidence_refs=decision.evidence_refs,
            )
        )

    return TrainingRecipeAdvice(
        request_digest=request.canonical_digest,
        dataset_profile_digest=request.dataset_profile.canonical_digest,
        current_recipe_digest=request.current_recipe.canonical_digest,
        mode_policy_digest=request.mode_policy_digest,
        advisor_policy_ref=RECIPE_ADVISOR_POLICY_REF,
        advisor_policy_revision=RECIPE_ADVISOR_POLICY_REVISION,
        search_policy_ref=policy.policy_ref,
        search_policy_revision=policy.policy_revision,
        search_policy_digest=policy.canonical_digest,
        proposed_patch=tuple(patches),
        unchanged_reasons=tuple(unchanged),
        warnings=tuple(sorted(warnings)),
    )


def require_training_recipe_advice_applicable(
    advice: TrainingRecipeAdvice,
    request: TrainingRecipeAdviceRequest,
) -> TrainingRecipeAdvice:
    """Revalidate every identity used by a preview before a future apply."""

    if not isinstance(advice, TrainingRecipeAdvice):
        raise TypeError("advice must be TrainingRecipeAdvice")
    if not isinstance(request, TrainingRecipeAdviceRequest):
        raise TypeError("request must be TrainingRecipeAdviceRequest")
    try:
        policy = _resolve_request_policy(request)
    except (TrainingRecipeAdvisorError, ValueError) as exc:
        raise TrainingRecipeAdviceStaleError(
            "Training recipe Advice is stale: current policy context differs"
        ) from exc

    expected = {
        "request_digest": request.canonical_digest,
        "dataset_profile_digest": request.dataset_profile.canonical_digest,
        "current_recipe_digest": request.current_recipe.canonical_digest,
        "mode_policy_digest": request.mode_policy_digest,
        "advisor_policy_ref": RECIPE_ADVISOR_POLICY_REF,
        "advisor_policy_revision": RECIPE_ADVISOR_POLICY_REVISION,
        "search_policy_ref": policy.policy_ref,
        "search_policy_revision": policy.policy_revision,
        "search_policy_digest": policy.canonical_digest,
    }
    stale_fields = tuple(
        field for field, value in expected.items() if getattr(advice, field) != value
    )
    if stale_fields:
        raise TrainingRecipeAdviceStaleError(
            "Training recipe Advice is stale: " + ", ".join(stale_fields)
        )
    return advice


def recipe_advice_rationale_text(rationale_code: str) -> str:
    """Return the maintained explanation for one stable rationale code."""

    normalized = str(rationale_code).strip()
    try:
        return RECIPE_ADVICE_RATIONALE_TEXT[normalized]
    except KeyError as exc:
        raise TrainingRecipeAdvisorError(
            f"Unknown recipe-advice rationale code: {normalized!r}"
        ) from exc


def _resolve_request_policy(
    request: TrainingRecipeAdviceRequest,
) -> TrainingSearchSpacePolicy:
    try:
        mode_policy = training_mode_policy(request.program_mode)
        if mode_policy.canonical_digest != request.mode_policy_digest:
            raise TrainingRecipeAdvisorError(
                "Training mode policy digest differs from the current registry"
            )
        require_current_profile_action_allowed(
            request.program_mode,
            RECIPE_ADVICE_ACTION_ID,
            task_ref=request.task_ref,
        )
        require_training_model_allowed(
            request.program_mode,
            request.task_ref,
            request.architecture,
        )
        backend = training_backend_for_model(
            request.task_ref, request.architecture
        )
        if backend.backend_ref != request.backend_ref:
            raise TrainingRecipeAdvisorError(
                "Advice request backend does not match the model catalog"
            )
        if request.model_family != request.architecture:
            raise TrainingRecipeAdvisorError(
                "AT-1 Advice requires an exact-architecture model family"
            )
        policy = training_search_space_policy(
            task_ref=request.task_ref,
            backend_ref=request.backend_ref,
            model_family=request.model_family,
            program_mode=request.program_mode,
            policy_revision=request.search_policy_revision,
        )
        if policy.architecture != request.architecture:
            raise TrainingRecipeAdvisorError(
                "Search-space architecture differs from the Advice request"
            )
        validate_training_model_image_size(
            request.task_ref,
            request.architecture,
            request.current_recipe.image_size,
        )
        _validate_runtime_evidence(request)
    except TrainingRecipeAdvisorError:
        raise
    except ValueError as exc:
        raise TrainingRecipeAdvisorError(
            "Training recipe Advice request is not valid for current policies"
        ) from exc
    return policy


def _validate_runtime_evidence(request: TrainingRecipeAdviceRequest) -> None:
    runtime = request.runtime_capability
    if runtime is None or request.current_recipe.requested_device == "auto":
        return
    if runtime.resolved_device != request.current_recipe.requested_device:
        raise TrainingRecipeAdvisorError(
            "Runtime capability device differs from the requested recipe device"
        )


def _learning_rate_decision(
    request: TrainingRecipeAdviceRequest,
    policy: TrainingSearchSpacePolicy,
    evidence: tuple[str, ...],
) -> _Decision:
    current = request.current_recipe.learning_rate
    if not policy.learning_rate_min <= current <= policy.learning_rate_max:
        return _changed(
            current,
            policy.default_learning_rate,
            "recipe_advisor.learning_rate.outside_closed_range",
            evidence,
        )
    profile = request.dataset_profile
    conservative = "dataset_profile.small_training_set" in profile.warnings or (
        profile.class_imbalance_ratio is not None
        and profile.class_imbalance_ratio >= 4.0
    )
    if conservative and current > policy.default_learning_rate:
        return _changed(
            current,
            policy.default_learning_rate,
            "recipe_advisor.learning_rate.small_or_imbalanced_dataset",
            evidence,
        )
    return _unchanged("recipe_advisor.learning_rate.within_policy")


def _batch_size_decision(
    request: TrainingRecipeAdviceRequest,
    policy: TrainingSearchSpacePolicy,
    evidence: tuple[str, ...],
    warnings: set[str],
) -> _Decision:
    current = request.current_recipe.batch_size
    runtime = request.runtime_capability
    if runtime is None:
        warnings.add(RUNTIME_CAPACITY_UNCONFIRMED_WARNING)
        return _unchanged("recipe_advisor.batch_size.runtime_capacity_unconfirmed")
    capacity = min(
        runtime.max_safe_batch_size,
        request.dataset_profile.train_sample_count,
    )
    eligible = tuple(value for value in policy.batch_sizes if value <= capacity)
    if not eligible:
        warnings.add(NO_QUALIFIED_BATCH_WARNING)
        return _unchanged(
            "recipe_advisor.batch_size.no_qualified_value_within_capacity"
        )
    runtime_evidence = _with_runtime_evidence(evidence, runtime)
    if current > capacity:
        return _changed(
            current,
            eligible[-1],
            "recipe_advisor.batch_size.exceeds_confirmed_capacity",
            runtime_evidence,
        )
    if current not in policy.batch_sizes:
        target = min(eligible, key=lambda value: (abs(value - current), value))
        return _changed(
            current,
            target,
            "recipe_advisor.batch_size.outside_closed_set",
            runtime_evidence,
        )
    return _unchanged("recipe_advisor.batch_size.within_policy_and_capacity")


def _image_size_decision(
    request: TrainingRecipeAdviceRequest,
    policy: TrainingSearchSpacePolicy,
    evidence: tuple[str, ...],
    warnings: set[str],
) -> _Decision:
    current = request.current_recipe.image_size
    runtime = request.runtime_capability
    if len(policy.image_sizes) == 1:
        if runtime is not None and current > runtime.max_safe_image_size:
            warnings.add(FIXED_IMAGE_CAPACITY_WARNING)
        return _unchanged("recipe_advisor.image_size.fixed_by_model")

    if runtime is not None:
        eligible = tuple(
            value
            for value in policy.image_sizes
            if value <= runtime.max_safe_image_size
        )
        if not eligible:
            warnings.add(NO_QUALIFIED_IMAGE_WARNING)
            return _unchanged(
                "recipe_advisor.image_size.no_qualified_value_within_capacity"
            )
        if current > runtime.max_safe_image_size:
            return _changed(
                current,
                eligible[-1],
                "recipe_advisor.image_size.exceeds_confirmed_capacity",
                _with_runtime_evidence(evidence, runtime),
            )
    else:
        eligible = policy.image_sizes

    if current not in policy.image_sizes:
        target = _nearest_image_without_unconfirmed_increase(
            current=current,
            eligible=eligible,
            runtime_confirmed=runtime is not None,
        )
        if target is None:
            warnings.add(RUNTIME_CAPACITY_UNCONFIRMED_WARNING)
            return _unchanged("recipe_advisor.image_size.runtime_capacity_unconfirmed")
        refs = (
            evidence if runtime is None else _with_runtime_evidence(evidence, runtime)
        )
        return _changed(
            current,
            target,
            "recipe_advisor.image_size.outside_closed_set",
            refs,
        )

    indicated = _small_annotation_target(request.dataset_profile, policy)
    if indicated <= current:
        return _unchanged("recipe_advisor.image_size.within_policy")
    if runtime is None:
        warnings.add(RUNTIME_CAPACITY_UNCONFIRMED_WARNING)
        return _unchanged("recipe_advisor.image_size.runtime_capacity_unconfirmed")
    target = max(value for value in eligible if value <= indicated)
    if target == current:
        return _unchanged("recipe_advisor.image_size.within_policy")
    return _changed(
        current,
        target,
        "recipe_advisor.image_size.small_annotations",
        _with_runtime_evidence(evidence, runtime),
    )


def _augmentation_decision(
    request: TrainingRecipeAdviceRequest,
    evidence: tuple[str, ...],
) -> _Decision:
    current = request.current_recipe.augmentation_recipe_ref
    if current == AUGMENTATION_STANDARD_REF:
        return _unchanged("recipe_advisor.augmentation.already_standard")
    if current != AUGMENTATION_OFF_REF:
        raise TrainingRecipeAdvisorError(
            f"Unsupported current augmentation recipe: {current!r}"
        )
    profile = request.dataset_profile
    if any(item.train_count < 2 for item in profile.class_counts):
        return _unchanged("recipe_advisor.augmentation.insufficient_class_evidence")
    indicated = bool(
        {
            "dataset_profile.small_training_set",
            "dataset_profile.rare_training_class",
            "dataset_profile.class_imbalance",
        }
        & set(profile.warnings)
    )
    if not indicated:
        return _unchanged("recipe_advisor.augmentation.not_indicated")
    return _changed(
        current,
        AUGMENTATION_STANDARD_REF,
        "recipe_advisor.augmentation.small_or_imbalanced_dataset",
        evidence,
    )


def _small_annotation_target(
    profile: TrainingDatasetProfile,
    policy: TrainingSearchSpacePolicy,
) -> int:
    if profile.task_ref == CLASSIFICATION_TASK_REF:
        return policy.default_image_size
    if profile.task_ref == DETECTION_TASK_REF:
        summary = profile.bbox_area_ratio
    elif profile.task_ref == INSTANCE_SEGMENTATION_TASK_REF:
        summary = profile.mask_area_ratio
    else:  # guarded by the request contract
        raise TrainingRecipeAdvisorError(
            f"Unsupported dataset profile task: {profile.task_ref!r}"
        )
    if summary is None or summary.p25 >= 0.04:
        return policy.default_image_size
    if summary.p25 < 0.01:
        return policy.image_sizes[-1]
    above_default = tuple(
        value for value in policy.image_sizes if value > policy.default_image_size
    )
    return above_default[0] if above_default else policy.default_image_size


def _nearest_image_without_unconfirmed_increase(
    *,
    current: int,
    eligible: tuple[int, ...],
    runtime_confirmed: bool,
) -> int | None:
    candidates = eligible
    if not runtime_confirmed:
        candidates = tuple(value for value in eligible if value <= current)
    if not candidates:
        return None
    return min(candidates, key=lambda value: (abs(value - current), value))


def _base_evidence_refs(
    profile: TrainingDatasetProfile,
    policy: TrainingSearchSpacePolicy,
) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                f"dataset-profile:{profile.canonical_digest}",
                f"search-policy:{policy.canonical_digest}",
            }
        )
    )


def _with_runtime_evidence(
    evidence: tuple[str, ...],
    runtime: RuntimeCapabilityEvidence,
) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                *evidence,
                runtime.evidence_ref,
                f"runtime-capability:{runtime.capability_digest}",
            }
        )
    )


def _recipe_field_value(
    request: TrainingRecipeAdviceRequest,
    field: str,
) -> RecipePatchValue:
    value = getattr(request.current_recipe, field)
    if type(value) not in {str, int, float, bool}:
        raise TypeError(f"Unsupported recipe field value for {field!r}")
    return value


def _changed(
    before: RecipePatchValue,
    after: RecipePatchValue,
    rationale_code: str,
    evidence_refs: tuple[str, ...],
) -> _Decision:
    if before == after:
        return _unchanged(_matching_unchanged_code(rationale_code))
    return _Decision(
        after=after,
        rationale_code=rationale_code,
        evidence_refs=evidence_refs,
    )


def _unchanged(rationale_code: str) -> _Decision:
    return _Decision(after=None, rationale_code=rationale_code)


def _matching_unchanged_code(rationale_code: str) -> str:
    if rationale_code.startswith("recipe_advisor.learning_rate."):
        return "recipe_advisor.learning_rate.within_policy"
    if rationale_code.startswith("recipe_advisor.batch_size."):
        return "recipe_advisor.batch_size.within_policy_and_capacity"
    if rationale_code.startswith("recipe_advisor.image_size."):
        return "recipe_advisor.image_size.within_policy"
    if rationale_code.startswith("recipe_advisor.augmentation."):
        return "recipe_advisor.augmentation.already_standard"
    raise TrainingRecipeAdvisorError(f"No unchanged rationale for {rationale_code!r}")


__all__ = [
    "FIXED_IMAGE_CAPACITY_WARNING",
    "NO_QUALIFIED_BATCH_WARNING",
    "NO_QUALIFIED_IMAGE_WARNING",
    "RECIPE_ADVICE_ACTION_ID",
    "RECIPE_ADVISOR_POLICY_REF",
    "RECIPE_ADVISOR_POLICY_REVISION",
    "RECIPE_ADVICE_RATIONALE_TEXT",
    "RUNTIME_CAPACITY_UNCONFIRMED_WARNING",
    "TrainingRecipeAdviceStaleError",
    "TrainingRecipeAdvisorError",
    "advise_training_recipe",
    "recipe_advice_rationale_text",
    "require_training_recipe_advice_applicable",
]
