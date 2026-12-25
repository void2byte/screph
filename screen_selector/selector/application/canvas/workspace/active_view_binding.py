"""One explicit active-view binding for the shared selector canvas controller."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from screen_selector.selector.domain.canvas_diagnostics import (
    CanvasIssueCode,
    CanvasOperationResult,
    canvas_operation_succeeded,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CanvasInteractionContext:
    pane_id: str
    view: object
    scroll_area: object
    source_revision: int
    context_revision: int
    interaction_revision: int


class CanvasActiveViewBinding(QObject):
    """Bind interaction-only dependencies without changing primary aliases."""

    active_view_changed = Signal(object)
    activation_rejected = Signal(str, str)
    dependent_failed = Signal(str, str, str)

    def __init__(
        self,
        *,
        canvas_controller,
        workspace,
        main_window=None,
        view_transform=None,
        projection_hub=None,
        presentation_controller=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._controller = canvas_controller
        self._workspace = workspace
        self._main_window = main_window
        self._view_transform = view_transform
        self._projection_hub = projection_hub or getattr(
            canvas_controller, "projection_hub", None
        )
        self._interaction_revision = 0
        self._context: CanvasInteractionContext | None = None
        self._dependent_binders: dict[
            str,
            Callable[[CanvasInteractionContext], None],
        ] = {}
        self._view_state_view = None
        self._view_state_callback = None

        workspace.active_pane_changed.connect(self._on_workspace_active_pane_changed)
        workspace.layout_changed.connect(self._on_workspace_layout_changed)
        workspace_committed = getattr(workspace, "workspace_committed", None)
        if workspace_committed is not None:
            workspace_committed.connect(self._on_workspace_committed)
        pane_status_changed = getattr(
            presentation_controller,
            "pane_status_changed",
            None,
        )
        if pane_status_changed is not None:
            pane_status_changed.connect(self._on_pane_status_changed)

        self._refresh_visible_projections()

        primary = workspace.active_pane()
        if primary is None or not self._bind(primary, reason="initial"):
            raise RuntimeError("Primary canvas pane is not interaction compatible")

    @property
    def context(self) -> CanvasInteractionContext:
        if self._context is None:
            raise RuntimeError("Canvas interaction context is unavailable")
        return self._context

    @property
    def interaction_revision(self) -> int:
        return self._interaction_revision

    @property
    def active_pane_id(self) -> str:
        return self.context.pane_id

    def can_activate(self, pane) -> bool:
        if pane is None or bool(getattr(pane, "read_only", False)):
            return False
        view = getattr(pane, "canvas_view", None)
        if view is None or bool(getattr(view, "projection_read_only", False)):
            return False
        if not callable(getattr(view, "map_widget_to_canvas", None)):
            return False
        status = getattr(pane, "presentation_status", None)
        if status is not None and any(
            bool(getattr(status, name, False))
            for name in ("stale", "canvas_read_only", "unmapped")
        ):
            return False
        checker = getattr(
            self._projection_hub,
            "pane_is_interaction_compatible",
            None,
        )
        if callable(checker):
            return bool(checker(pane.pane_id))
        source_revision = int(getattr(self._projection_hub, "source_revision", 0))
        context_revision = int(getattr(self._projection_hub, "context_revision", 0))
        projection_state = getattr(view, "projection_state", None)
        if not callable(projection_state):
            return False
        state = projection_state()
        matches = getattr(state, "matches", None)
        return bool(
            callable(matches)
            and matches(
                source_revision=source_revision,
                context_revision=context_revision,
            )
        )

    def activate(self, pane_or_id, *, reason: str) -> bool:
        pane = (
            self._workspace.pane(pane_or_id)
            if isinstance(pane_or_id, str)
            else pane_or_id
        )
        if pane is None:
            self.activation_rejected.emit(
                str(pane_or_id or ""),
                CanvasIssueCode.WORKSPACE_PANE_MISSING.value,
            )
            return False
        if not self.can_activate(pane):
            self.activation_rejected.emit(
                pane.pane_id,
                CanvasIssueCode.WORKSPACE_ACTIVATION_REJECTED.value,
            )
            return False
        if self._workspace.active_pane() is not pane:
            outcome = self._workspace.activate_pane(pane.pane_id)
            if not canvas_operation_succeeded(outcome):
                code = (
                    outcome.primary_issue.code
                    if isinstance(outcome, CanvasOperationResult)
                    and outcome.primary_issue is not None
                    else CanvasIssueCode.WORKSPACE_ACTIVATION_REJECTED.value
                )
                self.activation_rejected.emit(pane.pane_id, code)
                return False
            # active_pane_changed performs the binding synchronously.
            return self._context is not None and self._context.pane_id == pane.pane_id
        return self._bind(pane, reason=reason)

    def register_dependent(
        self,
        name: str,
        binder: Callable[[CanvasInteractionContext], None],
    ) -> None:
        """Register one explicit active-view consumer and bind it immediately."""

        normalized = str(name or "").strip()
        if not normalized:
            raise ValueError("Canvas dependent name must be non-empty")
        if not callable(binder):
            raise TypeError("Canvas dependent binder must be callable")
        existing = self._dependent_binders.get(normalized)
        if existing is not None and existing is not binder:
            raise ValueError(f"Canvas dependent is already registered: {normalized}")
        if existing is binder:
            return
        self._dependent_binders[normalized] = binder
        if self._context is None:
            return
        try:
            binder(self._context)
        except Exception:
            self._dependent_binders.pop(normalized, None)
            raise

    def unregister_dependent(self, name: str) -> bool:
        return self._dependent_binders.pop(str(name or "").strip(), None) is not None

    @property
    def dependent_names(self) -> tuple[str, ...]:
        return tuple(self._dependent_binders)

    def bind_view_state(self, view, callback) -> None:
        """Move the inspection view-state subscription to ``view`` exactly once."""

        if not callable(callback):
            raise TypeError("Canvas view-state callback must be callable")
        if self._view_state_view is view and self._view_state_callback is callback:
            callback(view.view_state())
            return
        if self._view_state_view is not None and self._view_state_callback is not None:
            try:
                self._view_state_view.view_state_changed.disconnect(
                    self._view_state_callback
                )
            except (RuntimeError, TypeError):
                pass
        view.view_state_changed.connect(callback)
        self._view_state_view = view
        self._view_state_callback = callback
        callback(view.view_state())

    def ensure_active_pane_compatible(
        self,
        *,
        reason: str = "active_pane_status_changed",
    ) -> bool:
        """Move interaction ownership to A if the active frame became unsafe."""

        active = self._workspace.active_pane()
        if active is not None and self.can_activate(active):
            return True
        fallback = self._workspace.primary_pane()
        if fallback is None or not self.can_activate(fallback):
            pane_id = str(getattr(active, "pane_id", "") or "")
            self.activation_rejected.emit(
                pane_id,
                CanvasIssueCode.WORKSPACE_ACTIVATION_REJECTED.value,
            )
            logger.error(
                "Canvas interaction owner recovery failed: active_pane=%s "
                "reason=%s primary_compatible=%s",
                pane_id,
                reason,
                self.can_activate(fallback),
            )
            return False
        if active is fallback:
            return self._bind(fallback, reason=reason)
        outcome = self._workspace.activate_pane(fallback.pane_id)
        if not canvas_operation_succeeded(outcome):
            code = (
                outcome.primary_issue.code
                if isinstance(outcome, CanvasOperationResult)
                and outcome.primary_issue is not None
                else CanvasIssueCode.WORKSPACE_ACTIVATION_REJECTED.value
            )
            self.activation_rejected.emit(
                str(getattr(active, "pane_id", "") or ""),
                code,
            )
            return False
        logger.warning(
            "Canvas interaction owner recovered to primary: previous=%s reason=%s",
            getattr(active, "pane_id", ""),
            reason,
        )
        return True

    def _on_workspace_active_pane_changed(self, pane) -> None:
        if not self._bind(pane, reason="workspace_active_pane_changed"):
            logger.error("Rejected incompatible active canvas pane %s", pane.pane_id)
            return
        focus = getattr(pane.canvas_view, "setFocus", None)
        if callable(focus):
            focus()

    def _on_workspace_layout_changed(self, _layout_mode: str) -> None:
        self._refresh_visible_projections()

    def _on_workspace_committed(self, envelope: object) -> None:
        self._refresh_visible_projections()
        active = self._workspace.active_pane()
        if active is None:
            return
        reason = str(
            getattr(envelope, "operation", "workspace_committed")
            or "workspace_committed"
        )
        if self._bind(active, reason=reason):
            return
        if not self.ensure_active_pane_compatible(
            reason=f"workspace_committed:{reason}"
        ):
            logger.error(
                "Rejected incompatible committed Canvas workspace state: "
                "operation=%s active_pane=%s",
                reason,
                active.pane_id,
            )

    def _on_pane_status_changed(self, pane_id: str, _status: object) -> None:
        active = self._workspace.active_pane()
        if active is None or active.pane_id != str(pane_id or ""):
            return
        self.ensure_active_pane_compatible(reason="presentation_status_changed")

    def _refresh_visible_projections(self) -> None:
        ensure_current = getattr(self._projection_hub, "ensure_current", None)
        if not callable(ensure_current):
            return
        for pane in self._workspace.panes():
            ensure_current(pane.pane_id)

    def _bind(self, pane, *, reason: str) -> bool:
        del reason
        if not self.can_activate(pane):
            return False
        current = self._context
        changed = current is None or current.pane_id != pane.pane_id
        if changed:
            self._interaction_revision += 1
        context = CanvasInteractionContext(
            pane_id=pane.pane_id,
            view=pane.canvas_view,
            scroll_area=pane.scroll_area,
            source_revision=int(getattr(self._projection_hub, "source_revision", 0)),
            context_revision=int(getattr(self._projection_hub, "context_revision", 0)),
            interaction_revision=self._interaction_revision,
        )
        self._context = context
        self._apply_context(context)
        if changed:
            self.active_view_changed.emit(context)
        return True

    def _apply_context(self, context: CanvasInteractionContext) -> None:
        if not self._controller.activate_interaction_view(context):
            raise RuntimeError("Canvas controller rejected interaction context")
        binder = getattr(self._view_transform, "bind_view", None)
        if callable(binder):
            binder(context.view, context.scroll_area)

        main_window = self._main_window
        if main_window is None:
            return
        main_window.active_canvas_pane_id = context.pane_id
        main_window.active_canvas_view = context.view
        main_window.active_scroll_area = context.scroll_area
        for name, binder in tuple(self._dependent_binders.items()):
            try:
                binder(context)
            except Exception:
                self.dependent_failed.emit(
                    name,
                    context.pane_id,
                    "active_view_bind_failed",
                )
                logger.exception(
                    "Canvas active-view dependent failed: dependent=%s pane_id=%s",
                    name,
                    context.pane_id,
                )
