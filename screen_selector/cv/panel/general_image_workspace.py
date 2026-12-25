from __future__ import annotations

from ui_common import notifications

import logging
import json
from copy import deepcopy
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.app_mode import AppMode
from screen_selector.cv.agent_contracts import CVModeAgentCommand
from screen_selector.cv.candidate_to_markup import (
    require_single_canonical_markup_operation,
)
from screen_selector.cv.general_agent_provider import GeneralImageCvAgentProvider
from screen_selector.cv.mode_markup_store import mode_markup_store_for_panel
from screen_selector.cv.panel.mode_workspace_layout import mode_action_row
from screen_selector.cv.settings_access import cv_app_mode_for_panel
from screen_selector.cv.pipeline.result_identity import project_binding
from screen_selector.cv.promotion_draft_identity import with_reviewed_constructor_fields

logger = logging.getLogger(__name__)


class GeneralImageCvWorkspace(QWidget):
    def __init__(self, panel: object, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._panel = panel
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.group = QGroupBox(
            QCoreApplication.translate("GeneralImageCvWorkspace", "General Image CV"),
            self,
        )
        group_layout = QFormLayout(self.group)
        self._form_layout = group_layout
        group_layout.setContentsMargins(6, 6, 6, 6)
        group_layout.setSpacing(4)

        self.markup_label = QLabel(self.group)
        self.review_label = QLabel(self.group)
        self.promotion_label = QLabel(self.group)
        for label in (self.markup_label, self.review_label, self.promotion_label):
            label.setTextInteractionFlags(label.textInteractionFlags())
            label.setWordWrap(True)

        self.prepare_promotion_patch_btn = QPushButton(
            QCoreApplication.translate(
                "GeneralImageCvWorkspace",
                "Prepare promotion patch",
            ),
            self.group,
        )
        self.apply_promotion_patch_btn = QPushButton(
            QCoreApplication.translate(
                "GeneralImageCvWorkspace",
                "Apply promotion patch",
            ),
            self.group,
        )

        group_layout.addRow(
            QCoreApplication.translate("GeneralImageCvWorkspace", "Markup"),
            self.markup_label,
        )
        group_layout.addRow(
            QCoreApplication.translate("GeneralImageCvWorkspace", "Review"),
            self.review_label,
        )
        group_layout.addRow(
            "",
            mode_action_row(
                self.prepare_promotion_patch_btn,
                self.apply_promotion_patch_btn,
            ),
        )
        group_layout.addRow(
            QCoreApplication.translate("GeneralImageCvWorkspace", "Promotion"),
            self.promotion_label,
        )
        layout.addWidget(self.group)

        self.prepare_promotion_patch_btn.clicked.connect(
            self.prepare_promotion_patch_from_panel
        )
        self.apply_promotion_patch_btn.clicked.connect(
            self.apply_promotion_patch_from_panel
        )
        self.refresh_from_panel()

    def retranslate_ui(self) -> None:
        self.group.setTitle(
            QCoreApplication.translate(
                "GeneralImageCvWorkspace", "General Image CV"
            )
        )
        self.prepare_promotion_patch_btn.setText(
            QCoreApplication.translate(
                "GeneralImageCvWorkspace", "Prepare promotion patch"
            )
        )
        self.apply_promotion_patch_btn.setText(
            QCoreApplication.translate(
                "GeneralImageCvWorkspace", "Apply promotion patch"
            )
        )
        for field, source in (
            (self.markup_label, "Markup"),
            (self.review_label, "Review"),
            (self.promotion_label, "Promotion"),
        ):
            self._form_layout.labelForField(field).setText(
                QCoreApplication.translate("GeneralImageCvWorkspace", source)
            )
        self.refresh_from_panel()

    def refresh_from_panel(self) -> dict[str, Any]:
        snapshot = general_image_workspace_snapshot(self._panel)
        self.markup_label.setText(_markup_text(snapshot))
        self.review_label.setText(_review_text(snapshot))
        self.promotion_label.setText(_promotion_text(snapshot))
        self.setVisible(_general_image_surface_enabled(self._panel))
        return snapshot

    def prepare_promotion_patch_from_panel(self) -> dict[str, Any]:
        try:
            preparer = getattr(
                self._panel,
                "prepare_general_image_markup_promotion_patch",
                None,
            ) or getattr(
                self._panel,
                "prepare_general_image_cv_markup_promotion_patch",
                None,
            )
            patch = (
                preparer()
                if callable(preparer)
                else prepare_general_image_cv_markup_promotion_patch(self._panel)
            )
            self.refresh_from_panel()
            return patch
        except Exception as exc:
            _show_general_image_workspace_error(
                self,
                QCoreApplication.translate(
                    "GeneralImageCvWorkspace",
                    "Prepare General Image promotion patch failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def apply_promotion_patch_from_panel(self) -> dict[str, Any]:
        try:
            applier = getattr(
                self._panel,
                "apply_general_image_markup_promotion_patch",
                None,
            ) or getattr(
                self._panel,
                "apply_general_image_cv_markup_promotion_patch",
                None,
            )
            result = (
                applier()
                if callable(applier)
                else apply_general_image_cv_markup_promotion_patch(self._panel)
            )
            self.refresh_from_panel()
            return result
        except Exception as exc:
            _show_general_image_workspace_error(
                self,
                QCoreApplication.translate(
                    "GeneralImageCvWorkspace",
                    "Apply General Image promotion patch failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}


def install_general_image_cv_workspace(panel: object, layout: QVBoxLayout) -> None:
    workspace = GeneralImageCvWorkspace(
        panel,
        getattr(panel, "cv_left_column_widget", None),
    )
    workspace.setVisible(_general_image_surface_enabled(panel))
    setattr(panel, "general_image_cv_workspace", workspace)
    if not callable(getattr(panel, "prepare_general_image_markup_promotion_patch", None)):
        setattr(
            panel,
            "prepare_general_image_markup_promotion_patch",
            lambda: prepare_general_image_cv_markup_promotion_patch(panel),
        )
    if not callable(getattr(panel, "apply_general_image_markup_promotion_patch", None)):
        setattr(
            panel,
            "apply_general_image_markup_promotion_patch",
            lambda: apply_general_image_cv_markup_promotion_patch(panel),
        )
    layout.addWidget(workspace)


def refresh_general_image_cv_workspace(panel: object) -> None:
    workspace = getattr(panel, "general_image_cv_workspace", None)
    if workspace is None:
        return
    refresh = getattr(workspace, "refresh_from_panel", None)
    if callable(refresh):
        refresh()


def general_image_workspace_snapshot(panel: object) -> dict[str, Any]:
    markup_refs = _current_general_image_markup_refs(panel)
    review = _accepted_general_image_review_for_snapshot(panel)
    promotion = (
        getattr(panel, "general_image_cv_markup_promotion_patch", None)
        or getattr(panel, "general_image_cv_markup_promotion_result", None)
    )
    return {
        "markup": _markup_summary(markup_refs),
        "review": _review_summary(review),
        "promotion_patch": _promotion_summary(
            promotion,
            canvas=_promotion_preview_canvas(panel),
        ),
    }


def prepare_general_image_cv_markup_promotion_patch(panel: object) -> dict[str, Any]:
    patch, receipt = _prepare_general_image_promotion_draft(panel)
    _publish_general_image_promotion_draft(panel, patch, receipt)
    return patch


def _prepare_general_image_promotion_draft(
    panel: object, *, reviewed_patch: Mapping[str, Any] | None = None,
    expected_context_revision: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    owner_binding = _promotion_owner_binding(panel)
    markup_refs = deepcopy(_current_general_image_markup_refs(panel))
    if not markup_refs:
        raise ValueError(
            "General image markup_refs package is required before preparing "
            "promotion patch."
        )
    review = deepcopy(_accepted_general_image_review_for_promotion(panel))
    candidate_id = str(review.get("markup_candidate_id") or "").strip()
    if not candidate_id:
        raise ValueError("General image promotion requires review markup_candidate_id.")
    target_ref = _promotion_target_ref(candidate_id)
    name = ""
    if reviewed_patch is not None:
        operation = require_single_canonical_markup_operation(reviewed_patch)
        target_ref = str(operation.get("target_ref") or "")
        name = str(dict(operation.get("payload") or {}).get("name") or "")
    outcome = GeneralImageCvAgentProvider().preview(
        CVModeAgentCommand(
            kind="cv.general.prepare_markup_promotion_patch",
            payload={
                "markup_refs": markup_refs,
                "review_decision": review,
                "markup_candidate_id": candidate_id,
                "target_ref": target_ref,
                "name": name,
            },
        )
    )
    payload = dict(outcome.payload or {})
    patch = dict(payload.get("promotion_patch") or {})
    if not patch:
        diagnostics = list(outcome.diagnostics or ())
        diagnostic = diagnostics[0] if diagnostics else {}
        raise ValueError(
            str(
                diagnostic.get("message")
                or "General image agent did not return a promotion patch."
            )
        )
    _attach_persisted_markup_refs_to_patch(panel, patch)
    if reviewed_patch is not None:
        if (not expected_context_revision
                or payload.get("context_revision") != expected_context_revision):
            raise ValueError(QCoreApplication.translate("GeneralImageCvWorkspace", "General image Agent draft context is stale."))
        try:
            regenerated = with_reviewed_constructor_fields(patch, reviewed_patch)
        except ValueError as exc:
            raise ValueError(QCoreApplication.translate(
                "GeneralImageCvWorkspace",
                "General image Agent draft constructor allocation is invalid.",
            )) from exc
        if _promotion_patch_bytes(regenerated) != _promotion_patch_bytes(reviewed_patch):
            raise ValueError(QCoreApplication.translate("GeneralImageCvWorkspace", "General image Agent draft does not match owner projection."))
        patch = deepcopy(dict(reviewed_patch))
    receipt = _agent_outcome_payload(outcome)
    receipt["payload"]["promotion_patch"] = deepcopy(patch)
    receipt["owner_binding"] = owner_binding
    if _promotion_owner_binding(panel) != owner_binding:
        raise ValueError(QCoreApplication.translate(
            "GeneralImageCvWorkspace", "General image promotion project changed."
        ))
    if reviewed_patch is not None:
        current = GeneralImageCvAgentProvider().build_snapshot(
            markup_refs=deepcopy(_current_general_image_markup_refs(panel)),
            review=deepcopy(_accepted_general_image_review_for_promotion(panel)))
        if current["context_revision"] != expected_context_revision:
            raise ValueError(QCoreApplication.translate(
                "GeneralImageCvWorkspace", "General image Agent draft context changed during validation."))
    return patch, receipt


def _publish_general_image_promotion_draft(panel: object, patch: object, receipt: object) -> None:
    setattr(panel, "general_image_cv_markup_promotion_patch", patch)
    setattr(
        panel,
        "general_image_cv_markup_promotion_patch_outcome",
        receipt,
    )
    refresh_general_image_cv_workspace(panel)


def set_general_image_cv_agent_promotion_draft(
    panel: object, draft: Mapping[str, Any], *, expected_context_revision: str,
    expected_current: Mapping[str, Any],
) -> None:
    """Validate a confirmed Agent draft and mint provenance through this owner."""
    if _promotion_patch_bytes(general_image_cv_promotion_draft_state(panel)) != _promotion_patch_bytes(expected_current):
        raise ValueError(QCoreApplication.translate("GeneralImageCvWorkspace", "General image Agent draft owner or current draft changed."))
    patch, receipt = _prepare_general_image_promotion_draft(
        panel, reviewed_patch=draft, expected_context_revision=expected_context_revision)
    if _promotion_patch_bytes(general_image_cv_promotion_draft_state(panel)) != _promotion_patch_bytes(expected_current):
        raise ValueError(QCoreApplication.translate("GeneralImageCvWorkspace", "General image Agent draft owner changed during validation."))
    _publish_general_image_promotion_draft(panel, patch, receipt)


def general_image_cv_promotion_draft_state(panel: object) -> dict[str, Any]:
    return {
        "owner_binding": _promotion_owner_binding(panel),
        "patch": deepcopy(getattr(panel, "general_image_cv_markup_promotion_patch", None)),
        "outcome": deepcopy(getattr(panel, "general_image_cv_markup_promotion_patch_outcome", None)),
    }


def restore_general_image_cv_promotion_draft(
    panel: object, *, previous: Mapping[str, Any], expected_current: Mapping[str, Any],
) -> None:
    """Restore genuine prior provenance only within the exact current owner."""
    before = general_image_cv_promotion_draft_state(panel)
    if (_promotion_patch_bytes(previous.get("owner_binding")) != _promotion_patch_bytes(before["owner_binding"])
            or _promotion_patch_bytes(before) != _promotion_patch_bytes(expected_current)):
        raise ValueError(QCoreApplication.translate("GeneralImageCvWorkspace", "General image promotion restore owner or current draft changed."))
    patch = previous.get("patch")
    receipt = previous.get("outcome")
    if patch is not None:
        if not isinstance(patch, Mapping) or not isinstance(receipt, Mapping):
            raise ValueError(QCoreApplication.translate("GeneralImageCvWorkspace", "General image promotion restore receipt is missing."))
        payload = dict(receipt.get("payload") or {})
        if (_promotion_patch_bytes(receipt.get("owner_binding")) != _promotion_patch_bytes(before["owner_binding"])
                or _promotion_patch_bytes(payload.get("promotion_patch")) != _promotion_patch_bytes(patch)):
            raise ValueError(QCoreApplication.translate("GeneralImageCvWorkspace", "General image promotion restore receipt changed."))
        _prepare_general_image_promotion_draft(panel, reviewed_patch=patch,
            expected_context_revision=str(payload.get("context_revision") or ""))
    if _promotion_patch_bytes(general_image_cv_promotion_draft_state(panel)) != _promotion_patch_bytes(before):
        raise ValueError(QCoreApplication.translate("GeneralImageCvWorkspace", "General image promotion restore context changed during validation."))
    _publish_general_image_promotion_draft(panel, deepcopy(patch), deepcopy(receipt))


def apply_general_image_cv_markup_promotion_patch(panel: object) -> dict[str, Any]:
    from screen_selector.cv.candidate_to_markup import (
        apply_candidate_to_markup_batch,
    )

    patch = deepcopy(_to_mapping(getattr(
        panel, "general_image_cv_markup_promotion_patch", None
    )))
    if not patch:
        raise ValueError(
            "General image markup promotion patch is required before applying."
        )
    review = deepcopy(_accepted_general_image_review_for_promotion(panel))
    canvas = _canvas_controller_for_promotion(panel)
    _validate_general_image_promotion_patch_for_apply(panel, dict(patch), review)
    apply_plan = apply_candidate_to_markup_batch(
        (patch,),
        canvas=canvas,
        operation_label="General image promotion",
        after_apply=lambda plans: _refresh_after_promotion_apply(
            panel,
            plans[0].target_kind,
            plans[0].target_ref,
        ),
    )[0]
    from screen_selector.cv.candidate_to_markup import mark_canvas_cv_result_applied
    mark_canvas_cv_result_applied(panel, patch)
    result = {
        "schema_version": str(patch.get("schema_version") or "cv-mode-markup-promotion.v1"),
        "target_kind": apply_plan.target_kind,
        "target_ref": apply_plan.target_ref,
        f"{apply_plan.target_kind}_id": apply_plan.target_ref,
        "markup_candidate_id": str(patch.get("markup_candidate_id") or ""),
        "decision_id": str(patch.get("decision_id") or ""),
        "applied": True,
        "apply_preview": apply_plan.preview,
    }
    setattr(panel, "general_image_cv_markup_promotion_result", result)
    setattr(panel, "general_image_cv_markup_promotion_patch", None)
    refresh_general_image_cv_workspace(panel)
    return result


def _general_image_surface_enabled(panel: object) -> bool:
    mode = cv_app_mode_for_panel(panel, context="GeneralImageCvWorkspace")
    return mode is AppMode.GENERAL


def _current_general_image_markup_refs(panel: object) -> dict[str, Any]:
    markup_refs = (
        getattr(panel, "general_image_cv_markup_refs", None)
        or getattr(panel, "general_image_markup_refs", None)
    )
    payload = _to_mapping(markup_refs)
    if payload:
        return payload
    package = getattr(panel, "general_image_cv_markup_ref_package", None) or getattr(
        panel,
        "general_image_markup_ref_package",
        None,
    )
    payload = _to_mapping(package)
    if payload:
        return payload
    persisted = _load_persisted_general_image_markup_state(panel)
    if persisted:
        return _to_mapping(persisted.get("markup_refs"))
    return {}


def _accepted_general_image_review_for_snapshot(panel: object) -> dict[str, Any]:
    try:
        return _accepted_general_image_review_for_promotion(panel)
    except ValueError:
        return _to_mapping(
            getattr(panel, "general_image_cv_review_draft", None)
            or getattr(panel, "general_image_review_draft", None)
        )


def _accepted_general_image_review_for_promotion(panel: object) -> dict[str, Any]:
    review = _to_mapping(
        getattr(panel, "general_image_cv_review_decision", None)
        or getattr(panel, "general_image_review_decision", None)
    )
    if not review:
        review = _to_mapping(
            getattr(panel, "general_image_cv_review_draft", None)
            or getattr(panel, "general_image_review_draft", None)
        )
    if not review:
        persisted = _load_persisted_general_image_markup_state(panel)
        review = _to_mapping(persisted.get("review")) if persisted else {}
    if not review:
        raise ValueError(
            "General image accepted review decision is required for promotion."
        )
    if str(review.get("decision") or "").strip().lower() != "accepted":
        raise ValueError("General image promotion requires an accepted review decision.")
    return dict(review)


def _validate_general_image_promotion_patch_for_apply(
    panel: object,
    patch: dict[str, Any],
    review: dict[str, Any],
) -> None:
    candidate_id = str(patch.get("markup_candidate_id") or "").strip()
    target_kind = str(patch.get("target_kind") or "").strip()
    target_ref = str(patch.get("target_ref") or "").strip()
    receipt = deepcopy(_to_mapping(getattr(
        panel, "general_image_cv_markup_promotion_patch_outcome", None
    )))
    prepared = dict(receipt.get("payload") or {})
    revision = str(prepared.get("context_revision") or "")
    if (not revision or _promotion_patch_bytes(prepared.get("promotion_patch"))
            != _promotion_patch_bytes(patch)):
        raise ValueError(QCoreApplication.translate(
            "GeneralImageCvWorkspace", "General image prepared promotion patch changed."
        ))
    if _promotion_patch_bytes(receipt.get("owner_binding")) != _promotion_patch_bytes(_promotion_owner_binding(panel)):
        raise ValueError(QCoreApplication.translate(
            "GeneralImageCvWorkspace", "General image promotion project changed."
        ))
    provider = GeneralImageCvAgentProvider()
    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.general.prepare_markup_promotion_patch",
            expected_context_revision=revision,
            payload={
                "markup_refs": deepcopy(_current_general_image_markup_refs(panel)),
                "review_decision": review,
                "markup_candidate_id": candidate_id,
                "target_ref": target_ref,
                "name": str(dict(require_single_canonical_markup_operation(patch).get("payload") or {}).get("name") or ""),
            },
        )
    )
    if str(outcome.status or "") == "applied" and not outcome.diagnostics:
        expected = dict(dict(outcome.payload or {}).get("promotion_patch") or {})
        _attach_persisted_markup_refs_to_patch(panel, expected)
        # Independent projections allocate identity/creation metadata. The exact
        # receipt above protects the originals; only regeneration normalizes them.
        expected_payload = require_single_canonical_markup_operation(expected)["payload"]
        original_payload = require_single_canonical_markup_operation(patch)["payload"]
        generated_fields = (
            ("uuid_val",) if target_kind == "element"
            else ("created_at", "updated_at") if target_kind == "feature" else ()
        )
        for field in generated_fields:
            expected_payload[field] = original_payload[field]
        if _promotion_patch_bytes(expected) != _promotion_patch_bytes(patch):
            raise ValueError(QCoreApplication.translate(
                "GeneralImageCvWorkspace", "General image promotion payload is stale."
            ))
        current = provider.build_snapshot(
            markup_refs=deepcopy(_current_general_image_markup_refs(panel)),
            review=deepcopy(_accepted_general_image_review_for_promotion(panel)),
        )
        current_patch = _to_mapping(getattr(
            panel, "general_image_cv_markup_promotion_patch", None
        ))
        if (current["context_revision"] != revision
                or _promotion_patch_bytes(current_patch) != _promotion_patch_bytes(patch)
                or _promotion_patch_bytes(receipt.get("owner_binding")) != _promotion_patch_bytes(_promotion_owner_binding(panel))):
            raise ValueError(QCoreApplication.translate(
                "GeneralImageCvWorkspace", "General image promotion context is stale."
            ))
        return
    diagnostics = list(outcome.diagnostics or ())
    diagnostic = diagnostics[0] if diagnostics else {}
    code = str(
        diagnostic.get("code") or "agent.cv.general.markup_promotion_invalid"
    )
    message = str(
        diagnostic.get("message") or "General image promotion patch failed validation."
    )
    raise ValueError(f"{code}: {message}")


def _promotion_patch_bytes(patch: object) -> bytes:
    # Dict equality conflates JSON booleans with numeric 0/1. Promotion receipts
    # certify the exact typed JSON payload, including nested evidence properties.
    return json.dumps(
        patch, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


def _markup_summary(markup_refs: object) -> dict[str, Any]:
    payload = _to_mapping(markup_refs)
    summary = _mapping(payload.get("summary"))
    refs = [item for item in list(payload.get("refs") or []) if isinstance(item, Mapping)]
    return {
        "available": bool(payload),
        "source_id": str(payload.get("source_id") or ""),
        "type_catalog_id": str(payload.get("type_catalog_id") or ""),
        "candidate_count": int(summary.get("candidate_count") or len(refs) or 0),
    }


def _review_summary(review: object) -> dict[str, Any]:
    payload = _to_mapping(review)
    return {
        "available": bool(payload),
        "decision_id": str(payload.get("decision_id") or ""),
        "decision": str(payload.get("decision") or ""),
        "source_id": str(payload.get("source_id") or ""),
        "markup_candidate_id": str(payload.get("markup_candidate_id") or ""),
        "artifact_ref": str(payload.get("artifact_ref") or ""),
    }


def _promotion_summary(
    promotion: object,
    *,
    canvas: object | None = None,
) -> dict[str, Any]:
    from screen_selector.cv.candidate_to_markup import (
        summarize_candidate_to_markup_apply_preview,
    )

    payload = _to_mapping(promotion)
    operations = [
        item
        for item in list(payload.get("operations") or [])
        if isinstance(item, Mapping)
        and item.get("target_kind") in {"element", "feature"}
    ]
    return {
        "available": bool(payload),
        "schema_version": str(payload.get("schema_version") or ""),
        "state": "applied" if payload.get("applied") else "draft",
        "target_kind": str(payload.get("target_kind") or ""),
        "target_ref": str(payload.get("target_ref") or ""),
        "markup_candidate_id": str(payload.get("markup_candidate_id") or ""),
        "decision_id": str(payload.get("decision_id") or ""),
        "targets": len(operations),
        "apply_preview": summarize_candidate_to_markup_apply_preview(
            payload,
            canvas=canvas,
            operation_label="General image promotion",
        ),
    }


def _markup_text(snapshot: Mapping[str, Any]) -> str:
    markup = _mapping(snapshot.get("markup"))
    if not markup.get("available"):
        return QCoreApplication.translate(
            "GeneralImageCvWorkspace",
            "No general image markup refs",
        )
    return QCoreApplication.translate(
        "GeneralImageCvWorkspace",
        "source={source_id}; candidates={candidates}; catalog={catalog}",
    ).format(
        source_id=markup.get("source_id") or "unknown",
        candidates=int(markup.get("candidate_count") or 0),
        catalog=markup.get("type_catalog_id") or "none",
    )


def _review_text(snapshot: Mapping[str, Any]) -> str:
    review = _mapping(snapshot.get("review"))
    if not review.get("available"):
        return QCoreApplication.translate("GeneralImageCvWorkspace", "No review draft")
    target = review.get("markup_candidate_id") or "unknown"
    return QCoreApplication.translate(
        "GeneralImageCvWorkspace",
        "id={decision_id}; decision={decision}; target={target}",
    ).format(
        decision_id=review.get("decision_id") or "unknown",
        decision=review.get("decision") or "unknown",
        target=target,
    )


def _promotion_text(snapshot: Mapping[str, Any]) -> str:
    promotion = _mapping(snapshot.get("promotion_patch"))
    if not promotion.get("available"):
        return QCoreApplication.translate(
            "GeneralImageCvWorkspace",
            "No promotion patch",
        )
    return QCoreApplication.translate(
        "GeneralImageCvWorkspace",
        "state={state}; target={target_kind}:{target_ref}; candidate={candidate_id}",
    ).format(
        state=promotion.get("state") or "draft",
        target_kind=promotion.get("target_kind") or "unknown",
        target_ref=promotion.get("target_ref") or "unknown",
        candidate_id=promotion.get("markup_candidate_id") or "unknown",
    )


def _canvas_controller_for_promotion(panel: object) -> object:
    for candidate in (
        getattr(panel, "canvas_controller", None),
        getattr(panel, "canvas", None),
        getattr(getattr(panel, "mw", None), "canvas_controller", None),
        getattr(getattr(panel, "mw", None), "canvas", None),
        getattr(getattr(panel, "main_window", None), "canvas_controller", None),
        getattr(getattr(panel, "main_window", None), "canvas", None),
    ):
        if candidate is not None:
            return candidate
    raise ValueError("CanvasController is required for General Image promotion apply.")


def _promotion_owner_binding(panel: object) -> tuple[int, str, int]:
    canvas = _canvas_controller_for_promotion(panel)
    window = getattr(panel, "mw", None) or getattr(panel, "main_window", None) or panel
    project_id, generation = project_binding(window)
    if getattr(window, "canvas_controller", None) is not canvas:
        raise ValueError("General image promotion canvas does not match project owner.")
    return id(canvas), project_id, generation


def _promotion_preview_canvas(panel: object) -> object | None:
    try:
        return _canvas_controller_for_promotion(panel)
    except ValueError:
        return None


def _refresh_after_promotion_apply(
    panel: object,
    target_kind: str,
    target_ref: str,
) -> None:
    canvas = _canvas_controller_for_promotion(panel)
    for owner in (
        canvas,
        getattr(panel, "mw", None),
        getattr(panel, "main_window", None),
    ):
        if owner is None:
            continue
        for name in (
            "refresh_elements_from_graph_manager",
            "refresh_element_tree",
            "refresh_save_profile_ui",
        ):
            callback = getattr(owner, name, None)
            if callable(callback):
                try:
                    callback()
                except TypeError:
                    callback(target_ref)
    if target_kind != "element":
        return
    info = getattr(getattr(panel, "mw", None), "info_panel_controller", None) or getattr(
        getattr(panel, "main_window", None),
        "info_panel_controller",
        None,
    )
    if info is not None:
        set_selected = getattr(info, "set_selected_element", None)
        if callable(set_selected):
            set_selected(target_ref)


def _promotion_target_ref(markup_candidate_id: str) -> str:
    return f"general_image_{_safe_run_component(markup_candidate_id)}"


def _load_persisted_general_image_markup_state(panel: object) -> dict[str, Any]:
    store = mode_markup_store_for_panel(
        panel,
        type_catalog_id="general_image",
    )
    manifest = store.read_manifest()
    source_ids = [
        str(item or "").strip()
        for item in list(manifest.get("sources") or [])
        if str(item or "").strip()
    ]
    if not source_ids:
        return {}
    source_id = source_ids[-1]
    package = store.read_markup_refs(source_id=source_id)
    review = _latest_review_for_source(store.list_review_decisions(), source_id)
    state = {
        "source_id": source_id,
        "markup_refs_ref": str(
            dict(manifest.get("markup_refs_by_source", {}) or {}).get(source_id) or ""
        ),
        "markup_refs": package.to_dict(),
        "review": review.to_dict() if review is not None else {},
    }
    setattr(panel, "general_image_cv_markup_refs", state["markup_refs"])
    if state["markup_refs_ref"]:
        setattr(panel, "general_image_cv_markup_refs_ref", state["markup_refs_ref"])
    if review is not None:
        setattr(panel, "general_image_cv_review_decision", state["review"])
    return state


def _attach_persisted_markup_refs_to_patch(
    panel: object,
    patch: dict[str, Any],
) -> None:
    markup_refs_ref = str(
        getattr(panel, "general_image_cv_markup_refs_ref", None)
        or getattr(panel, "general_image_markup_refs_ref", None)
        or ""
    ).strip()
    if not markup_refs_ref:
        return
    patch["markup_refs_ref"] = markup_refs_ref
    operation = require_single_canonical_markup_operation(
        patch,
        operation_label="General image promotion",
    )
    target = operation["payload"]
    properties = target.setdefault("properties", {})
    if not isinstance(properties, dict):
        raise ValueError(
            "General image promotion patch target properties must be an object."
        )
    properties["markup_refs_ref"] = markup_refs_ref
    properties["mode_package_ref"] = markup_refs_ref


def _latest_review_for_source(decisions: tuple[object, ...], source_id: str) -> object | None:
    for decision in reversed(decisions):
        if str(getattr(decision, "source_id", "") or "") == source_id:
            return decision
    return None


def _agent_outcome_payload(outcome: object) -> dict[str, Any]:
    return {
        "status": str(getattr(outcome, "status", "") or ""),
        "payload": deepcopy(dict(getattr(outcome, "payload", {}) or {})),
        "diagnostics": [
            dict(item)
            for item in list(getattr(outcome, "diagnostics", ()) or ())
            if isinstance(item, Mapping)
        ],
    }


def _to_mapping(value: object) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        payload = to_dict()
        if isinstance(payload, Mapping):
            return dict(payload)
    return {}


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _safe_run_component(value: object) -> str:
    text = str(value or "").strip()
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_" for char in text
    )
    return cleaned.strip("_") or "unknown"


def _show_general_image_workspace_error(
    parent: QWidget | None,
    title: str,
    exc: Exception,
) -> None:
    logger.exception("%s: %s", title, exc)
    notifications.warning(
        parent,
        title,
        QCoreApplication.translate(
            "GeneralImageCvWorkspace",
            "{title}: {error}",
        ).format(title=title, error=str(exc)),
    )
