"""Transactional, sectioned restore of parsed Canvas workspace local state."""

from __future__ import annotations

from dataclasses import dataclass
import logging

from screen_selector.selector.application.canvas.workspace.transaction import (
    CanvasWorkspaceMutationRejected,
    CanvasWorkspaceRollbackError,
    CanvasWorkspaceTransaction,
)
from screen_selector.selector.domain.canvas_diagnostics import (
    CanvasIssue,
    CanvasIssueCategory,
    CanvasOperationFailure,
    CanvasOperationRejected,
    CanvasOperationResult,
)
from screen_selector.selector.domain.canvas_presentation import (
    CanvasPresentationSpec,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CanvasWorkspaceRestoreSummary:
    layout: str
    active_pane_id: str
    active_restored: bool
    restored_presentations: tuple[str, ...]
    restored_splitters: int = 0


class CanvasWorkspaceStateRestorer:
    """Apply validated state while preserving a usable core on any failure."""

    def __init__(
        self,
        *,
        workspace,
        presentation_controller,
        evidence_widget=None,
        navigator_controller=None,
    ) -> None:
        self._workspace = workspace
        self._presentations = presentation_controller
        self._evidence = evidence_widget
        self._navigator = navigator_controller

    def restore(self, state) -> CanvasOperationResult[CanvasWorkspaceRestoreSummary]:
        issues: list[CanvasIssue] = []
        restored_presentations: list[str] = []
        active_restored = False
        try:
            with CanvasWorkspaceTransaction(
                workspace=self._workspace,
                presentation_controller=self._presentations,
                operation="restore_canvas_workspace_state",
            ) as transaction:
                transaction.restore_pane_collection(
                    getattr(state, "pane_order", ("primary",))
                )
                transaction.set_layout(state.layout)
                for descriptor in state.presentation_descriptors:
                    spec = CanvasPresentationSpec.from_dict(descriptor)
                    if self._presentations.spec(spec.presentation_id) is None:
                        transaction.restore_descriptor(spec)
                        restored_presentations.append(spec.presentation_id)
                for pane_id, presentation_id in state.assignments.items():
                    if self._workspace.pane(pane_id) is None:
                        issues.append(
                            self._issue(
                                "canvas_restore_assignment_pane_missing",
                                "Saved Canvas assignment targets a missing pane.",
                                CanvasIssueCategory.STALE_INPUT,
                                pane_id=pane_id,
                                presentation_id=presentation_id,
                            )
                        )
                        continue
                    transaction.assign(pane_id, presentation_id)
                if self._workspace.pane(state.active_pane_id) is None:
                    issues.append(
                        self._issue(
                            "canvas_restore_active_pane_missing",
                            "Saved active Canvas pane is not present in the layout.",
                            CanvasIssueCategory.STALE_INPUT,
                            pane_id=state.active_pane_id,
                        )
                    )
                else:
                    transaction.activate(state.active_pane_id)
                    active_restored = True
                transaction.commit()
        except CanvasWorkspaceMutationRejected as exc:
            issue = CanvasIssue(
                exc.issue.code,
                exc.issue.message,
                exc.issue.category,
                {
                    **dict(exc.issue.context),
                    **self._diagnostic_context(
                        "restore_canvas_workspace_state",
                        schema_version=getattr(state, "schema_version", 0),
                        layout=getattr(state, "layout", ""),
                    ),
                },
            )
            logger.warning(
                "Canvas workspace restore rejected: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue, issues=tuple(issues))
        except CanvasWorkspaceRollbackError as exc:
            issue = self._issue(
                "canvas_restore_rollback_failed",
                str(exc) or "Canvas workspace restore rollback was incomplete.",
                CanvasIssueCategory.INVARIANT_VIOLATION,
                schema_version=getattr(state, "schema_version", 0),
                layout=getattr(state, "layout", ""),
                pane_id=getattr(state, "active_pane_id", ""),
            )
            logger.exception(
                "Canvas workspace restore failed: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue, issues=tuple(issues))
        except CanvasOperationFailure as exc:
            logger.error(
                "Canvas workspace restore failed: code=%s context=%s",
                exc.issue.code,
                dict(exc.issue.context),
            )
            return CanvasOperationResult.failure(
                exc.issue,
                issues=tuple(issues),
            )
        except Exception as exc:
            issue = self._issue(
                "canvas_restore_core_failed",
                str(exc) or "Canvas workspace core restore failed.",
                CanvasIssueCategory.RECOVERABLE_RUNTIME,
                schema_version=getattr(state, "schema_version", 0),
                layout=getattr(state, "layout", ""),
                pane_id=getattr(state, "active_pane_id", ""),
            )
            logger.exception(
                "Canvas workspace restore failed: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )
            return CanvasOperationResult.failure(issue, issues=tuple(issues))

        self._apply_section(
            issues,
            "canvas_restore_display_modes_failed",
            lambda: self._restore_display_modes(state.display_modes),
        )
        self._apply_section(
            issues,
            "canvas_restore_linked_state_failed",
            lambda: self._restore_linked(state.linked),
        )
        self._apply_section(
            issues,
            "canvas_restore_crop_source_failed",
            lambda: self._restore_crop_sources(state),
        )
        self._apply_section(
            issues,
            "canvas_restore_labels_failed",
            lambda: self._restore_labels(state.labels),
        )
        restored_splitters = self._apply_splitter_section(issues, state)
        self._apply_section(
            issues,
            "canvas_restore_evidence_failed",
            lambda: self._restore_evidence(state.evidence_tab),
        )
        self._apply_section(
            issues,
            "canvas_restore_navigator_failed",
            lambda: self._restore_navigator(state),
        )
        active = self._workspace.active_pane()
        summary = CanvasWorkspaceRestoreSummary(
            layout=str(self._workspace.layout_mode),
            active_pane_id=str(getattr(active, "pane_id", "") or ""),
            active_restored=active_restored,
            restored_presentations=tuple(restored_presentations),
            restored_splitters=restored_splitters,
        )
        logger.info(
            "Canvas workspace restore completed: layout=%s active_pane=%s "
            "issues=%s splitters=%s",
            summary.layout,
            summary.active_pane_id,
            tuple(issue.code for issue in issues),
            summary.restored_splitters,
        )
        return CanvasOperationResult.success(summary, issues=tuple(issues))

    def _restore_display_modes(self, display_modes) -> None:
        for pane_id, display_mode in display_modes.items():
            pane = self._require_pane(pane_id)
            pane.set_presentation_display_mode(display_mode)

    def _restore_linked(self, linked) -> None:
        for pane_id, value in linked.items():
            self._require_pane(pane_id)
            self._require_result(self._workspace.set_pane_linked(pane_id, bool(value)))

    def _restore_crop_sources(self, state) -> None:
        if state.crop_source_modes:
            for pane_id, mode in state.crop_source_modes.items():
                self._require_pane(pane_id)
                self._require_result(
                    self._workspace.set_crop_source_mode_for(pane_id, mode)
                )
            return
        self._require_result(
            self._workspace.set_crop_source_mode(state.crop_source_mode)
        )

    def _restore_labels(self, labels) -> None:
        for pane_id, label in labels.items():
            pane = self._require_pane(pane_id)
            pane.title_label.setText(str(label))

    def _apply_splitter_section(self, issues: list[CanvasIssue], state) -> int:
        restored = 0

        def apply() -> None:
            nonlocal restored
            restore_splitters = getattr(
                self._workspace,
                "restore_splitter_size_state",
                None,
            )
            if state.splitter_sizes_by_path:
                if not callable(restore_splitters):
                    raise RuntimeError("Canvas splitter restore capability is missing.")
                restored = int(
                    restore_splitters(dict(state.splitter_sizes_by_path)) or 0
                )
                return
            if not state.splitter_sizes:
                return
            splitters = self._workspace.splitters()
            if not splitters or len(state.splitter_sizes) != splitters[0].count():
                raise ValueError("Saved Canvas root splitter geometry is stale.")
            splitters[0].setSizes(list(state.splitter_sizes))
            restored = 1

        self._apply_section(
            issues,
            "canvas_restore_splitters_failed",
            apply,
        )
        return restored

    def _restore_evidence(self, evidence_tab: str) -> None:
        if self._evidence is None:
            return
        self._evidence.tabs.setCurrentIndex(
            {"summary": 0, "diagnostics": 1, "provenance": 2}.get(
                str(evidence_tab or ""),
                0,
            )
        )

    def _restore_navigator(self, state) -> None:
        if self._navigator is None:
            return
        self._navigator.set_navigator_size(
            state.navigator_width,
            state.navigator_height,
        )
        self._navigator.set_enabled(state.navigator_enabled)

    def _require_pane(self, pane_id: str):
        pane = self._workspace.pane(pane_id)
        if pane is None:
            raise KeyError(f"Canvas pane {pane_id!r} is unavailable.")
        return pane

    def _apply_section(
        self,
        issues: list[CanvasIssue],
        code: str,
        operation,
    ) -> None:
        try:
            operation()
        except CanvasOperationRejected as exc:
            issues.append(exc.issue)
            logger.warning(
                "Canvas workspace restore section rejected: code=%s context=%s",
                exc.issue.code,
                dict(exc.issue.context),
            )
        except Exception as exc:
            issue = self._issue(
                code,
                str(exc) or code,
                CanvasIssueCategory.RECOVERABLE_RUNTIME,
            )
            issues.append(issue)
            logger.exception(
                "Canvas workspace restore section failed: code=%s context=%s",
                issue.code,
                dict(issue.context),
            )

    def _issue(self, code, message, category, **context) -> CanvasIssue:
        return CanvasIssue(
            code=code,
            message=message,
            category=category,
            context={
                **self._diagnostic_context("restore_canvas_workspace_state"),
                **context,
            },
        )

    def _diagnostic_context(
        self,
        operation: str,
        **context,
    ) -> dict[str, object]:
        builder = getattr(self._presentations, "diagnostic_context", None)
        base = (
            builder(operation) if callable(builder) else {"operation": str(operation)}
        )
        active = self._workspace.active_pane()
        return {
            **base,
            "workspace_revision": int(
                getattr(self._workspace, "workspace_commit_revision", 0) or 0
            ),
            "active_pane_id": str(getattr(active, "pane_id", "") or ""),
            **context,
        }

    @staticmethod
    def _require_result(outcome) -> None:
        if isinstance(outcome, CanvasOperationResult) and not outcome.ok:
            raise CanvasOperationRejected(outcome.primary_issue)
