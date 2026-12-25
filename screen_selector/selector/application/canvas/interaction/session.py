"""Own active-pane transitions and one in-flight Canvas gesture."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import logging
from typing import Callable

from PySide6.QtCore import QObject, Signal

from screen_selector.selector.domain.canvas_diagnostics import CanvasIssueCode

logger = logging.getLogger(__name__)


class CanvasInteractionSwitchState(StrEnum):
    IDLE = "idle"
    FINALIZING = "finalizing"
    BLOCKED = "blocked"


class CanvasGestureKind(StrEnum):
    POINTER = "pointer"
    REGION_DRAFT = "region_draft"
    MAGNETIC_LASSO = "magnetic_lasso"
    PROFILE = "profile"
    POINT_PROMPT = "point_prompt"
    RELATION = "relation"


@dataclass(frozen=True, slots=True)
class CanvasGestureLease:
    lease_id: int
    pane_id: str
    kind: CanvasGestureKind
    persistent: bool = False


class CanvasInteractionSession(QObject):
    """Single owner of workspace activation and gesture lifecycle state.

    The active-view binding validates/binds projection context.  The event
    router translates Qt events.  This session is the only component allowed to
    install the workspace activation guard or decide whether an in-flight
    gesture may move to another pane.
    """

    state_changed = Signal(object)
    interaction_rejected = Signal(str, str)

    def __init__(
        self,
        *,
        canvas_controller,
        workspace,
        active_view_binding,
        image_analysis_provider: Callable[[], object | None] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._controller = canvas_controller
        self._workspace = workspace
        self._binding = active_view_binding
        self._image_analysis_provider = image_analysis_provider or (lambda: None)
        self._gesture_lease: CanvasGestureLease | None = None
        self._next_lease_id = 1
        self._switch_state = CanvasInteractionSwitchState.IDLE

        guard_setter = getattr(workspace, "set_activation_guard", None)
        if not callable(guard_setter):
            raise TypeError("Canvas workspace must expose set_activation_guard().")
        guard_setter(self.guard_activation, owner=self)

        pane_detached = getattr(workspace, "pane_detached", None)
        if pane_detached is None:
            pane_detached = getattr(workspace, "pane_removed", None)
        if pane_detached is not None:
            pane_detached.connect(self.handle_pane_removed)
        active_changed = getattr(active_view_binding, "active_view_changed", None)
        if active_changed is not None:
            active_changed.connect(lambda _context: self._emit_state())

    @property
    def active_pane_id(self) -> str:
        return self._binding.active_pane_id

    @property
    def gesture_owner_pane_id(self) -> str | None:
        lease = self._gesture_lease
        return lease.pane_id if lease is not None else None

    @property
    def gesture_lease(self) -> CanvasGestureLease | None:
        return self._gesture_lease

    @property
    def interaction_revision(self) -> int:
        return self._binding.interaction_revision

    @property
    def switch_state(self) -> str:
        return self._switch_state.value

    def can_activate(self, pane) -> bool:
        return bool(self._binding.can_activate(pane))

    def guard_activation(self, pane) -> bool:
        """Workspace guard: validate the pane and finalize another owner."""

        if not self.can_activate(pane):
            self.interaction_rejected.emit(
                str(getattr(pane, "pane_id", "") or ""),
                CanvasIssueCode.WORKSPACE_ACTIVATION_REJECTED.value,
            )
            return False
        owner = self.gesture_owner_pane_id
        pane_id = str(getattr(pane, "pane_id", "") or "")
        if owner is None or owner == pane_id:
            return True
        return self.finalize_for_switch(reason="workspace_active_pane_changed")

    def activate(self, pane_or_id, *, reason: str) -> bool:
        pane = (
            self._workspace.pane(pane_or_id)
            if isinstance(pane_or_id, str)
            else pane_or_id
        )
        if pane is None:
            self.interaction_rejected.emit(
                str(pane_or_id or ""),
                CanvasIssueCode.WORKSPACE_PANE_MISSING.value,
            )
            return False
        pane_id = str(getattr(pane, "pane_id", "") or "")
        if not self.can_activate(pane):
            self.interaction_rejected.emit(
                pane_id,
                CanvasIssueCode.WORKSPACE_ACTIVATION_REJECTED.value,
            )
            return False
        owner = self.gesture_owner_pane_id
        if owner is not None and owner != pane_id:
            if not self.finalize_for_switch(reason=reason):
                self.interaction_rejected.emit(
                    pane_id,
                    CanvasIssueCode.GESTURE_FINALIZE_REJECTED.value,
                )
                return False
        return bool(self._binding.activate(pane, reason=reason))

    def acquire_gesture(
        self,
        pane_id: str,
        *,
        kind: CanvasGestureKind | str = CanvasGestureKind.POINTER,
    ) -> CanvasGestureLease | None:
        normalized = str(pane_id or "")
        if normalized != self.active_pane_id:
            self.interaction_rejected.emit(normalized, "pane_not_active")
            return None
        resolved_kind = CanvasGestureKind(kind)
        owner = self.gesture_owner_pane_id
        if owner not in (None, normalized):
            self.interaction_rejected.emit(normalized, "gesture_owned_by_other_pane")
            return None
        current = self._gesture_lease
        if current is not None:
            if (
                resolved_kind is CanvasGestureKind.PROFILE
                and current.kind is not CanvasGestureKind.PROFILE
            ):
                self.interaction_rejected.emit(normalized, "gesture_kind_conflict")
                return None
            return current
        if owner is None:
            self._gesture_lease = CanvasGestureLease(
                lease_id=self._next_lease_id,
                pane_id=normalized,
                kind=resolved_kind,
                persistent=resolved_kind is not CanvasGestureKind.POINTER,
            )
            self._next_lease_id += 1
            self._switch_state = CanvasInteractionSwitchState.IDLE
            self._emit_state()
        return self._gesture_lease

    def begin_gesture(self, pane_id: str) -> bool:
        """Compatibility wrapper for callers that only need pointer ownership."""

        return self.acquire_gesture(pane_id) is not None

    def promote_gesture(
        self,
        pane_id: str,
        kind: CanvasGestureKind | str,
    ) -> bool:
        normalized = str(pane_id or "")
        current = self._gesture_lease
        if (
            current is None
            or current.pane_id != normalized
            or self._switch_state is CanvasInteractionSwitchState.FINALIZING
        ):
            return False
        resolved_kind = CanvasGestureKind(kind)
        self._gesture_lease = CanvasGestureLease(
            current.lease_id,
            current.pane_id,
            resolved_kind,
            True,
        )
        self._emit_state()
        return True

    def complete_gesture_if_idle(self, pane_id: str) -> bool:
        normalized = str(pane_id or "")
        current = self._gesture_lease
        if current is None or current.pane_id != normalized:
            return False
        if current.persistent:
            return False
        self._clear_gesture_owner()
        return True

    def finish_gesture(
        self,
        pane_id: str,
        *,
        kind: CanvasGestureKind | str | None = None,
    ) -> bool:
        normalized = str(pane_id or "")
        current = self._gesture_lease
        if current is None or current.pane_id != normalized:
            return False
        if kind is not None and current.kind is not CanvasGestureKind(kind):
            return False
        if self._switch_state is CanvasInteractionSwitchState.FINALIZING:
            return False
        self._clear_gesture_owner()
        return True

    def cancel_active_gesture(self, *, reason: str) -> bool:
        if self._gesture_lease is None:
            return True
        return self.finalize_for_switch(reason=reason)

    def handle_focus_lost(self, pane_id: str) -> None:
        # The geometry confirmation owns this focus transfer. Cancelling here
        # invalidates the very transaction the dialog is asking to commit.
        # Source/pane changes still go through their separate finalizers.
        if bool(getattr(self._controller, "_finalizing_geometry_edit", False)):
            return
        if self.gesture_owner_pane_id == str(pane_id or ""):
            self.finalize_for_switch(reason="canvas_focus_lost")

    def handle_pane_removed(self, pane_id: str) -> None:
        if self.gesture_owner_pane_id == str(pane_id or ""):
            self.finalize_for_switch(reason="canvas_pane_removed")

    def finalize_for_switch(self, *, reason: str) -> bool:
        if self._gesture_lease is None:
            return True
        self._switch_state = CanvasInteractionSwitchState.FINALIZING
        self._emit_state()
        cancel_profile = getattr(
            self._image_analysis(),
            "cancel_profile_gesture",
            None,
        )
        try:
            if callable(cancel_profile):
                cancel_profile()
        except Exception:
            logger.exception(
                "Canvas profile cancellation failed during interaction finalize: "
                "pane=%s kind=%s reason=%s",
                self.gesture_owner_pane_id,
                getattr(self._gesture_lease, "kind", ""),
                reason,
            )
            self._switch_state = CanvasInteractionSwitchState.BLOCKED
            self._emit_state()
            return False
        finalizer = getattr(
            self._controller,
            "finalize_interaction_for_view_switch",
            None,
        )
        try:
            success = bool(callable(finalizer) and finalizer(trigger=reason))
        except Exception:
            logger.exception(
                "Canvas interaction finalizer failed: pane=%s kind=%s reason=%s",
                self.gesture_owner_pane_id,
                getattr(self._gesture_lease, "kind", ""),
                reason,
            )
            success = False
        if not success:
            self._switch_state = CanvasInteractionSwitchState.BLOCKED
            self._emit_state()
            return False
        self._clear_gesture_owner()
        return True

    def gesture_pending(self) -> bool:
        return self._gesture_lease is not None

    def state(self) -> dict[str, object]:
        return {
            "active_pane_id": self.active_pane_id,
            "gesture_owner_pane_id": self.gesture_owner_pane_id,
            "gesture_kind": (
                self._gesture_lease.kind.value if self._gesture_lease else ""
            ),
            "gesture_lease_id": (
                self._gesture_lease.lease_id if self._gesture_lease else 0
            ),
            "interaction_revision": self.interaction_revision,
            "switch_state": self.switch_state,
        }

    def _clear_gesture_owner(self) -> None:
        self._gesture_lease = None
        self._switch_state = CanvasInteractionSwitchState.IDLE
        self._emit_state()

    def _image_analysis(self):
        try:
            return self._image_analysis_provider()
        except Exception:
            logger.exception("Canvas interaction image-analysis provider failed")
            return None

    def _emit_state(self) -> None:
        self.state_changed.emit(self.state())
