from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any


TARGET_KIND_ELEMENT = "element"
TARGET_KIND_FEATURE = "feature"
TARGET_KIND_FEATURE_MATCH = "feature_match"
TARGET_KIND_IMAGE_SERIES_ENTRY = "image_series_entry"
TARGET_KIND_CV_RESULT = "cv_result"
TARGET_KIND_CV_RUN = "cv_run"
TARGET_KIND_EDGE = "edge"

ACTION_ELEMENT_CREATED = "element_created"
ACTION_FEATURE_CREATED = "feature_created"
ACTION_FEATURE_DUPLICATED = "feature_duplicated"
ACTION_FEATURE_CONVERTED_TO_PATTERN = "feature_converted_to_pattern"
ACTION_FEATURE_GRID_CREATED = "feature_grid_created"
ACTION_FEATURE_DERIVED_REGION_CREATED = "feature_derived_region_created"
ACTION_FEATURE_STATIC_DIFF_CREATED = "feature_static_diff_created"
ACTION_FEATURE_TARGET_CHANGED = "feature_target_changed"
ACTION_FEATURE_MATCH_CREATED = "feature_match_created"
ACTION_IMAGE_SERIES_ENTRY_CREATED = "image_series_entry_created"
ACTION_CV_RESULT_SAVED = "cv_result_saved"
ACTION_CV_RUN_NOTE_REQUESTED = "cv_run_note_requested"
ACTION_EDGE_DESCRIPTION_REQUESTED = "edge_description_requested"

_FEATURE_CREATION_ACTIONS = {
    ACTION_FEATURE_CREATED,
    ACTION_FEATURE_DUPLICATED,
    ACTION_FEATURE_CONVERTED_TO_PATTERN,
    ACTION_FEATURE_GRID_CREATED,
    ACTION_FEATURE_DERIVED_REGION_CREATED,
    ACTION_FEATURE_STATIC_DIFF_CREATED,
}
_ANNOTATE_EVEN_WHEN_DESCRIBED = {
    ACTION_ELEMENT_CREATED,
    ACTION_FEATURE_CREATED,
    ACTION_FEATURE_DUPLICATED,
    ACTION_FEATURE_CONVERTED_TO_PATTERN,
    ACTION_FEATURE_GRID_CREATED,
    ACTION_FEATURE_DERIVED_REGION_CREATED,
    ACTION_FEATURE_STATIC_DIFF_CREATED,
    ACTION_FEATURE_MATCH_CREATED,
    ACTION_IMAGE_SERIES_ENTRY_CREATED,
    ACTION_CV_RESULT_SAVED,
}


@dataclass(frozen=True)
class AnnotationRequirement:
    target_id: str
    target_kind: str
    action: str
    required: bool
    reason: str
    autostart: bool = False
    creates_codegen_context: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "target_id": self.target_id,
            "target_kind": self.target_kind,
            "action": self.action,
            "required": bool(self.required),
            "reason": self.reason,
            "autostart": bool(self.autostart),
            "creates_codegen_context": bool(self.creates_codegen_context),
        }
        if self.metadata:
            payload["metadata"] = dict(self.metadata)
        return payload


def annotation_requirement_for_action(
    *,
    target_id: str | None,
    target_kind: str,
    action: str,
    has_existing_annotation: bool = False,
    creates_codegen_context: bool = True,
    metadata: dict[str, Any] | None = None,
) -> AnnotationRequirement:
    """Return whether a semantic selector action should autostart voice annotation."""

    normalized_target_id = str(target_id or "").strip()
    normalized_kind = str(target_kind or "").strip().lower()
    normalized_action = str(action or "").strip().lower()
    if not normalized_target_id:
        return AnnotationRequirement(
            target_id="",
            target_kind=normalized_kind,
            action=normalized_action,
            required=False,
            reason="missing_target_id",
            autostart=False,
            creates_codegen_context=bool(creates_codegen_context),
            metadata=dict(metadata or {}),
        )
    if not creates_codegen_context:
        return AnnotationRequirement(
            target_id=normalized_target_id,
            target_kind=normalized_kind,
            action=normalized_action,
            required=False,
            reason="not_codegen_context",
            autostart=False,
            creates_codegen_context=False,
            metadata=dict(metadata or {}),
        )

    required = False
    reason = "action_does_not_require_annotation"
    if (
        normalized_kind == TARGET_KIND_ELEMENT
        and normalized_action == ACTION_ELEMENT_CREATED
    ):
        required = True
        reason = "new_element_for_codegen"
    elif (
        normalized_kind == TARGET_KIND_FEATURE
        and normalized_action in _FEATURE_CREATION_ACTIONS
    ):
        required = True
        reason = "new_feature_for_codegen"
    elif (
        normalized_kind == TARGET_KIND_FEATURE
        and normalized_action == ACTION_FEATURE_TARGET_CHANGED
    ):
        required = not bool(has_existing_annotation)
        reason = (
            "feature_target_changed_without_description"
            if required
            else "existing_annotation_is_sufficient"
        )
    elif (
        normalized_kind == TARGET_KIND_FEATURE_MATCH
        and normalized_action == ACTION_FEATURE_MATCH_CREATED
    ):
        required = True
        reason = "new_feature_match_for_codegen"
    elif normalized_kind == TARGET_KIND_IMAGE_SERIES_ENTRY and normalized_action in {
        ACTION_IMAGE_SERIES_ENTRY_CREATED,
        ACTION_CV_RESULT_SAVED,
    }:
        required = False
        reason = "image_series_entry_auto_annotation_disabled"
    elif (
        normalized_kind == TARGET_KIND_CV_RESULT
        and normalized_action == ACTION_CV_RESULT_SAVED
    ):
        required = True
        reason = "new_cv_result_for_codegen"
    elif (
        normalized_kind == TARGET_KIND_EDGE
        and normalized_action == ACTION_EDGE_DESCRIPTION_REQUESTED
    ):
        required = False
        reason = "edge_description_optional"
    elif (
        normalized_kind == TARGET_KIND_CV_RUN
        and normalized_action == ACTION_CV_RUN_NOTE_REQUESTED
    ):
        required = False
        reason = "cv_run_note_optional"

    if bool(has_existing_annotation) and normalized_action not in _ANNOTATE_EVEN_WHEN_DESCRIBED:
        required = False
        if reason != "existing_annotation_is_sufficient":
            reason = "existing_annotation_is_sufficient"

    return AnnotationRequirement(
        target_id=normalized_target_id,
        target_kind=normalized_kind,
        action=normalized_action,
        required=required,
        reason=reason,
        autostart=required,
        creates_codegen_context=True,
        metadata=dict(metadata or {}),
    )


def request_voice_annotation_on_canvas(
    canvas: object,
    *,
    target_id: str | None,
    target_kind: str,
    action: str,
    has_existing_annotation: bool = False,
    creates_codegen_context: bool = True,
    metadata: dict[str, Any] | None = None,
    logger: logging.Logger | None = None,
) -> bool:
    requester = getattr(canvas, "request_voice_annotation_for_action", None)
    if callable(requester):
        try:
            return bool(
                requester(
                    target_id=target_id,
                    target_kind=target_kind,
                    action=action,
                    has_existing_annotation=has_existing_annotation,
                    creates_codegen_context=creates_codegen_context,
                    metadata=metadata,
                )
            )
        except Exception as exc:
            if logger is not None:
                logger.debug(
                    "Voice annotation policy request failed for %s: %s",
                    target_id,
                    exc,
                )
            return False

    requirement = annotation_requirement_for_action(
        target_id=target_id,
        target_kind=target_kind,
        action=action,
        has_existing_annotation=has_existing_annotation,
        creates_codegen_context=creates_codegen_context,
        metadata=metadata,
    )
    if not requirement.required:
        return False
    signal = getattr(canvas, "voice_annotation_requested_on_canvas", None)
    if signal is None or not hasattr(signal, "emit"):
        return False
    try:
        signal.emit(requirement.target_id)
        return True
    except Exception as exc:
        if logger is not None:
            logger.debug(
                "Voice annotation signal emit failed for %s: %s",
                requirement.target_id,
                exc,
            )
        return False
