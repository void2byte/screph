from __future__ import annotations

from ui_common import notifications

from copy import deepcopy
import hashlib
import json
import logging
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
from screen_selector.cv.gui_automation_agent_provider import (
    GuiAutomationCvAgentProvider,
)
from screen_selector.cv.gui_automation_workspace_snapshot import (
    _markup_summary,
    _promotion_summary,
    _review_summary,
)
from screen_selector.cv.mode_markup_store import mode_markup_store_for_panel
from screen_selector.cv.panel.gui_automation_workspace_presenter import (
    _markup_text,
    _promotion_text,
    _review_text,
)
from screen_selector.cv.panel.mode_workspace_layout import mode_action_row
from screen_selector.cv.promotion_draft_identity import require_draft_of_current_candidate
from screen_selector.cv.settings_access import cv_app_mode_for_panel

logger = logging.getLogger(__name__)


class GuiAutomationCvWorkspace(QWidget):
    def __init__(self, panel: object, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._panel = panel
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.group = QGroupBox(
            QCoreApplication.translate(
                "GuiAutomationCvWorkspace",
                "GUI Automation CV",
            ),
            self,
        )
        from PySide6.QtWidgets import QSizePolicy as _SP
        self.group.setSizePolicy(_SP.Policy.Expanding, _SP.Policy.Fixed)
        group_layout = QFormLayout(self.group)
        self._form_layout = group_layout
        group_layout.setContentsMargins(6, 4, 6, 4)
        group_layout.setSpacing(2)
        group_layout.setHorizontalSpacing(8)

        self.markup_label = QLabel(self.group)
        self.review_label = QLabel(self.group)
        self.promotion_label = QLabel(self.group)
        for label in (self.markup_label, self.review_label, self.promotion_label):
            label.setTextInteractionFlags(label.textInteractionFlags())
            label.setWordWrap(True)

        self.prepare_promotion_patch_btn = QPushButton(
            QCoreApplication.translate(
                "GuiAutomationCvWorkspace",
                "Prepare promotion patch",
            ),
            self.group,
        )
        self.apply_promotion_patch_btn = QPushButton(
            QCoreApplication.translate(
                "GuiAutomationCvWorkspace",
                "Apply promotion patch",
            ),
            self.group,
        )

        group_layout.addRow(
            QCoreApplication.translate("GuiAutomationCvWorkspace", "Markup"),
            self.markup_label,
        )
        group_layout.addRow(
            QCoreApplication.translate("GuiAutomationCvWorkspace", "Review"),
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
            QCoreApplication.translate("GuiAutomationCvWorkspace", "Promotion"),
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
                "GuiAutomationCvWorkspace", "GUI Automation CV"
            )
        )
        self.prepare_promotion_patch_btn.setText(
            QCoreApplication.translate(
                "GuiAutomationCvWorkspace", "Prepare promotion patch"
            )
        )
        self.apply_promotion_patch_btn.setText(
            QCoreApplication.translate(
                "GuiAutomationCvWorkspace", "Apply promotion patch"
            )
        )
        for field, source in (
            (self.markup_label, "Markup"),
            (self.review_label, "Review"),
            (self.promotion_label, "Promotion"),
        ):
            self._form_layout.labelForField(field).setText(
                QCoreApplication.translate("GuiAutomationCvWorkspace", source)
            )
        self.refresh_from_panel()

    def refresh_from_panel(self) -> dict[str, Any]:
        snapshot = gui_automation_workspace_snapshot(self._panel)
        self.markup_label.setText(_markup_text(snapshot))
        self.review_label.setText(_review_text(snapshot))
        self.promotion_label.setText(_promotion_text(snapshot))
        self.setVisible(_gui_automation_surface_enabled(self._panel))
        return snapshot

    def prepare_promotion_patch_from_panel(self) -> dict[str, Any]:
        try:
            preparer = getattr(
                self._panel,
                "prepare_gui_automation_markup_promotion_patch",
                None,
            ) or getattr(
                self._panel,
                "prepare_gui_automation_cv_markup_promotion_patch",
                None,
            )
            patch = (
                preparer()
                if callable(preparer)
                else prepare_gui_automation_cv_markup_promotion_patch(self._panel)
            )
            self.refresh_from_panel()
            return patch
        except Exception as exc:
            _show_gui_automation_workspace_error(
                self,
                QCoreApplication.translate(
                    "GuiAutomationCvWorkspace",
                    "Prepare GUI Automation promotion patch failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}

    def apply_promotion_patch_from_panel(self) -> dict[str, Any]:
        try:
            applier = getattr(
                self._panel,
                "apply_gui_automation_markup_promotion_patch",
                None,
            ) or getattr(
                self._panel,
                "apply_gui_automation_cv_markup_promotion_patch",
                None,
            )
            result = (
                applier()
                if callable(applier)
                else apply_gui_automation_cv_markup_promotion_patch(self._panel)
            )
            self.refresh_from_panel()
            return result
        except Exception as exc:
            _show_gui_automation_workspace_error(
                self,
                QCoreApplication.translate(
                    "GuiAutomationCvWorkspace",
                    "Apply GUI Automation promotion patch failed",
                ),
                exc,
            )
            self.refresh_from_panel()
            return {}


def install_gui_automation_cv_workspace(panel: object, layout: QVBoxLayout) -> None:
    workspace = GuiAutomationCvWorkspace(
        panel,
        getattr(panel, "cv_left_column_widget", None),
    )
    workspace.setVisible(_gui_automation_surface_enabled(panel))
    setattr(panel, "gui_automation_cv_workspace", workspace)
    if not callable(getattr(panel, "prepare_gui_automation_markup_promotion_patch", None)):
        setattr(
            panel,
            "prepare_gui_automation_markup_promotion_patch",
            lambda: prepare_gui_automation_cv_markup_promotion_patch(panel),
        )
    if not callable(getattr(panel, "apply_gui_automation_markup_promotion_patch", None)):
        setattr(
            panel,
            "apply_gui_automation_markup_promotion_patch",
            lambda: apply_gui_automation_cv_markup_promotion_patch(panel),
        )
    layout.addWidget(workspace)


def refresh_gui_automation_cv_workspace(panel: object) -> None:
    workspace = getattr(panel, "gui_automation_cv_workspace", None)
    if workspace is None:
        return
    refresh = getattr(workspace, "refresh_from_panel", None)
    if callable(refresh):
        refresh()


def gui_automation_workspace_snapshot(panel: object) -> dict[str, Any]:
    markup_refs = _current_gui_automation_markup_refs(panel)
    review = _accepted_gui_automation_review_for_snapshot(panel)
    promotion = (
        getattr(panel, "gui_automation_cv_markup_promotion_patch", None)
        or getattr(panel, "gui_automation_cv_markup_promotion_result", None)
    )
    return {
        "markup": _markup_summary(markup_refs),
        "review": _review_summary(review),
        "promotion_patch": _promotion_summary(
            promotion,
            canvas=_promotion_preview_canvas(panel),
        ),
    }


def _promotion_binding(panel: object) -> str:
    canvas = _promotion_preview_canvas(panel)
    window = getattr(panel, "mw", None) or getattr(panel, "main_window", None) or panel
    registry = getattr(window, "undo_context_registry", None)
    context = [
        id(panel), id(canvas),
        getattr(getattr(canvas, "data_manager", None), "current_project_id", None),
        getattr(registry, "project_generation", getattr(canvas, "_project_generation", None)),
        str(getattr(panel, "gui_automation_cv_store_root", "")),
        getattr(panel, "gui_automation_cv_session_id", None),
        getattr(panel, "gui_automation_cv_markup_refs_ref", None),
        _to_mapping(getattr(panel, "gui_automation_cv_markup_refs", None)),
        _to_mapping(getattr(panel, "gui_automation_cv_review_decision", None)),
        _to_mapping(getattr(panel, "gui_automation_cv_review_draft", None)),
    ]
    return hashlib.sha256(json.dumps(context, sort_keys=True, allow_nan=False).encode()).hexdigest()


def gui_automation_cv_promotion_draft_state(panel: object) -> dict[str, Any]:
    return {
        "binding": _promotion_binding(panel),
        "revision": getattr(panel, "gui_automation_cv_promotion_revision", 0),
        "patch": deepcopy(getattr(panel, "gui_automation_cv_markup_promotion_patch", None)),
        "outcome": deepcopy(getattr(panel, "gui_automation_cv_markup_promotion_patch_outcome", None)),
    }


class PromotionDraftWriteError(RuntimeError):
    """The workspace could not confirm the complete promotion draft."""


def _write_promotion_state(panel: object, state: Mapping[str, Any]) -> None:
    panel.gui_automation_cv_markup_promotion_patch = deepcopy(state["patch"])
    panel.gui_automation_cv_markup_promotion_patch_outcome = deepcopy(state["outcome"])
    panel.gui_automation_cv_promotion_revision = state["revision"]


def set_gui_automation_cv_promotion_draft(
    panel: object, *, patch: Mapping[str, Any] | None, outcome: Mapping[str, Any] | None,
    expected_current: Mapping[str, Any], expected_context_revision: str | None = None,
) -> None:
    """Publish the draft and its provider receipt together, without editing Canvas."""
    before = gui_automation_cv_promotion_draft_state(panel)
    if json.dumps(before, sort_keys=True) != json.dumps(expected_current, sort_keys=True):
        raise ValueError("GUI automation promotion context or draft changed.")
    if expected_context_revision is not None:
        payload = (outcome or {}).get("payload", {})
        if not expected_context_revision or payload.get("context_revision") != expected_context_revision:
            raise ValueError("GUI automation promotion revision changed.")
    after = {**before, "patch": patch, "outcome": outcome, "revision": before["revision"] + 1}
    try:
        _write_promotion_state(panel, after)
        refresh_gui_automation_cv_workspace(panel)
        observed = gui_automation_cv_promotion_draft_state(panel)
        if json.dumps(observed, sort_keys=True) != json.dumps(after, sort_keys=True):
            raise PromotionDraftWriteError("GUI automation draft state mismatch.")
    except Exception:
        _write_promotion_state(panel, before)
        try:
            refresh_gui_automation_cv_workspace(panel)
        except Exception:
            logger.exception("GUI automation draft rollback refresh failed")
        raise


def prepare_gui_automation_cv_markup_promotion_patch(panel: object) -> dict[str, Any]:
    markup_refs = _current_gui_automation_markup_refs(panel)
    if not markup_refs:
        raise ValueError(
            "GUI automation markup_refs package is required before preparing "
            "promotion patch."
        )
    review = _accepted_gui_automation_review_for_promotion(panel)
    candidate_id = str(review.get("markup_candidate_id") or "").strip()
    if not candidate_id:
        raise ValueError(
            "GUI automation promotion requires review markup_candidate_id."
        )
    target_ref = _promotion_target_ref(candidate_id)
    before = gui_automation_cv_promotion_draft_state(panel)
    outcome = GuiAutomationCvAgentProvider().preview(
        CVModeAgentCommand(
            kind="cv.gui_automation.prepare_markup_promotion_patch",
            payload={
                "markup_refs": markup_refs,
                "review_decision": review,
                "markup_candidate_id": candidate_id,
                "target_ref": target_ref,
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
                or "GUI automation agent did not return a promotion patch."
            )
        )
    _attach_persisted_markup_refs_to_patch(panel, patch)
    receipt = _agent_outcome_payload(outcome)
    receipt["payload"]["promotion_patch"] = patch
    set_gui_automation_cv_promotion_draft(
        panel, patch=patch, outcome=receipt, expected_current=before)
    return deepcopy(panel.gui_automation_cv_markup_promotion_patch)


def apply_gui_automation_cv_markup_promotion_patch(panel: object) -> dict[str, Any]:
    from screen_selector.cv.candidate_to_markup import (
        apply_candidate_to_markup_batch,
    )

    patch = _to_mapping(getattr(panel, "gui_automation_cv_markup_promotion_patch", None))
    if not patch:
        raise ValueError(
            "GUI automation markup promotion patch is required before applying."
        )
    review = _accepted_gui_automation_review_for_promotion(panel)
    _validate_gui_automation_promotion_patch_for_apply(panel, dict(patch), review)
    canvas = _canvas_controller_for_promotion(panel)
    apply_plan = apply_candidate_to_markup_batch(
        (patch,),
        canvas=canvas,
        operation_label="GUI automation promotion",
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
    setattr(panel, "gui_automation_cv_markup_promotion_result", result)
    setattr(panel, "gui_automation_cv_markup_promotion_patch", None)
    panel.gui_automation_cv_markup_promotion_patch_outcome = None
    panel.gui_automation_cv_promotion_revision = getattr(panel, "gui_automation_cv_promotion_revision", 0) + 1
    refresh_gui_automation_cv_workspace(panel)
    return result


def _gui_automation_surface_enabled(panel: object) -> bool:
    from screen_selector.cv.image_mode_policy import domain_workspace_visible
    mode = cv_app_mode_for_panel(panel, context="GuiAutomationCvWorkspace")
    return mode is not None and domain_workspace_visible(mode, AppMode.GUI_AUTOMATION)


def _current_gui_automation_markup_refs(panel: object) -> dict[str, Any]:
    markup_refs = (
        getattr(panel, "gui_automation_cv_markup_refs", None)
        or getattr(panel, "gui_automation_markup_refs", None)
    )
    payload = _to_mapping(markup_refs)
    if payload:
        return payload
    package = getattr(panel, "gui_automation_cv_markup_ref_package", None) or getattr(
        panel,
        "gui_automation_markup_ref_package",
        None,
    )
    payload = _to_mapping(package)
    if payload:
        return payload
    persisted = _load_persisted_gui_automation_markup_state(panel)
    if persisted:
        return _to_mapping(persisted.get("markup_refs"))
    return {}


def _accepted_gui_automation_review_for_snapshot(panel: object) -> dict[str, Any]:
    try:
        return _accepted_gui_automation_review_for_promotion(panel)
    except ValueError:
        return _to_mapping(
            getattr(panel, "gui_automation_cv_review_draft", None)
            or getattr(panel, "gui_automation_review_draft", None)
        )


def _accepted_gui_automation_review_for_promotion(panel: object) -> dict[str, Any]:
    review = _to_mapping(
        getattr(panel, "gui_automation_cv_review_decision", None)
        or getattr(panel, "gui_automation_review_decision", None)
    )
    if not review:
        review = _to_mapping(
            getattr(panel, "gui_automation_cv_review_draft", None)
            or getattr(panel, "gui_automation_review_draft", None)
        )
    if not review:
        persisted = _load_persisted_gui_automation_markup_state(panel)
        review = _to_mapping(persisted.get("review")) if persisted else {}
    if not review:
        raise ValueError(
            "GUI automation accepted review decision is required for promotion."
        )
    if str(review.get("decision") or "").strip().lower() != "accepted":
        raise ValueError(
            "GUI automation promotion requires an accepted review decision."
        )
    return dict(review)


def _validate_gui_automation_promotion_patch_for_apply(
    panel: object,
    patch: dict[str, Any],
    review: dict[str, Any],
) -> None:
    candidate_id = str(patch.get("markup_candidate_id") or "").strip()
    target_kind = str(patch.get("target_kind") or "").strip()
    target_ref = str(patch.get("target_ref") or "").strip()
    markup_refs_ref = str(patch.get("markup_refs_ref") or "").strip()
    operation = require_single_canonical_markup_operation(
        patch, operation_label="GUI automation promotion"
    )
    provider = GuiAutomationCvAgentProvider()
    snapshot = provider.build_snapshot(
        markup_refs=_current_gui_automation_markup_refs(panel),
        review=review,
    )
    outcome = provider.apply(
        CVModeAgentCommand(
            kind="cv.gui_automation.prepare_markup_promotion_patch",
            expected_context_revision=str(snapshot.get("context_revision") or ""),
            payload={
                "markup_refs": _current_gui_automation_markup_refs(panel),
                "review_decision": review,
                "markup_candidate_id": candidate_id,
                "target_ref": target_ref,
                "name": str(operation["payload"].get("name") or ""),
                "markup_refs_ref": markup_refs_ref,
            },
        )
    )
    if str(outcome.status or "") == "applied" and not outcome.diagnostics:
        expected = dict(dict(outcome.payload or {}).get("promotion_patch") or {})
        if str(expected.get("markup_candidate_id") or "") != candidate_id:
            raise ValueError(
                "GUI automation promotion patch markup_candidate_id is stale."
            )
        if str(expected.get("target_kind") or "") != target_kind:
            raise ValueError("GUI automation promotion patch target_kind is stale.")
        if str(expected.get("target_ref") or "") != target_ref:
            raise ValueError("GUI automation promotion patch target_ref is stale.")
        # Agent drafts may omit the package link; a stated one must be current.
        if markup_refs_ref:
            _attach_persisted_markup_refs_to_patch(panel, expected)
        require_draft_of_current_candidate(patch, expected, label="GUI automation")
        return
    diagnostics = list(outcome.diagnostics or ())
    diagnostic = diagnostics[0] if diagnostics else {}
    code = str(
        diagnostic.get("code")
        or "agent.cv.gui_automation.markup_promotion_invalid"
    )
    message = str(
        diagnostic.get("message")
        or "GUI automation promotion patch failed validation."
    )
    raise ValueError(f"{code}: {message}")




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
    raise ValueError(
        "CanvasController is required for GUI Automation promotion apply."
    )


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
    return f"gui_automation_{_safe_run_component(markup_candidate_id)}"


def _load_persisted_gui_automation_markup_state(panel: object) -> dict[str, Any]:
    store = mode_markup_store_for_panel(
        panel,
        type_catalog_id="gui_automation",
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
    setattr(panel, "gui_automation_cv_markup_refs", state["markup_refs"])
    if state["markup_refs_ref"]:
        setattr(panel, "gui_automation_cv_markup_refs_ref", state["markup_refs_ref"])
    if review is not None:
        setattr(panel, "gui_automation_cv_review_decision", state["review"])
    return state


def _attach_persisted_markup_refs_to_patch(
    panel: object,
    patch: dict[str, Any],
) -> None:
    markup_refs_ref = str(
        getattr(panel, "gui_automation_cv_markup_refs_ref", None)
        or getattr(panel, "gui_automation_markup_refs_ref", None)
        or ""
    ).strip()
    if not markup_refs_ref:
        return
    patch["markup_refs_ref"] = markup_refs_ref
    operation = require_single_canonical_markup_operation(
        patch,
        operation_label="GUI automation promotion",
    )
    target = operation["payload"]
    properties = target.setdefault("properties", {})
    if not isinstance(properties, dict):
        raise ValueError(
            "GUI automation promotion patch target properties must be an object."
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
        "payload": dict(getattr(outcome, "payload", {}) or {}),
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


def _show_gui_automation_workspace_error(
    parent: QWidget | None,
    title: str,
    exc: Exception,
) -> None:
    logger.exception("%s: %s", title, exc)
    notifications.warning(
        parent,
        title,
        QCoreApplication.translate(
            "GuiAutomationCvWorkspace",
            "{title}: {error}",
        ).format(title=title, error=str(exc)),
    )
