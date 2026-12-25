"""Transactional boundary for multi-step Canvas workspace mutations."""

from __future__ import annotations

from dataclasses import dataclass
import logging

from screen_selector.selector.domain.canvas_diagnostics import (
    CanvasIssue,
    CanvasIssueCategory,
    CanvasIssueCode,
    CanvasOperationFailure,
    CanvasOperationRejected,
    CanvasOperationResult,
    canvas_issue,
)

logger = logging.getLogger(__name__)


class CanvasWorkspaceRollbackError(RuntimeError):
    """The workspace could not be restored to its pre-transaction state."""


class CanvasWorkspaceMutationRejected(CanvasOperationRejected):
    """An expected workspace guard/capacity rejection before commit."""

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str = "canvas_workspace_mutation_rejected",
        context: dict[str, object] | None = None,
        issue: CanvasIssue | None = None,
    ) -> None:
        super().__init__(
            issue
            or CanvasIssue(
                code=str(code or "canvas_workspace_mutation_rejected"),
                message=str(message or code),
                category=CanvasIssueCategory.USER_REJECTION,
                context=context or {},
            )
        )


@dataclass(frozen=True, slots=True)
class CanvasWorkspaceMutationSnapshot:
    layout: str
    active_pane_id: str
    pane_ids: tuple[str, ...]
    assignments: tuple[tuple[str, str], ...]


class CanvasWorkspaceTransaction:
    """Plan/commit/rollback wrapper for workspace plus presentation registry."""

    def __init__(
        self,
        *,
        workspace,
        presentation_controller,
        operation: str,
    ) -> None:
        self._workspace = workspace
        self._controller = presentation_controller
        self._operation = str(operation or "canvas_workspace_mutation")
        self._snapshot = self._capture()
        self._registered_presentation_ids: list[str] = []
        self._updated_presentation_specs: dict[str, object] = {}
        self._material_snapshots: dict[str, object | None] = {}
        self._layout_mutation_attempted = False
        self._committed = False
        self._rolled_back = False
        self._workspace_atomic_token = ""
        self._controller_signals_blocked = False
        self._controller_previous_signal_state = False
        self._entered = False

    @property
    def snapshot(self) -> CanvasWorkspaceMutationSnapshot:
        return self._snapshot

    def __enter__(self) -> "CanvasWorkspaceTransaction":
        if self._entered:
            raise RuntimeError("Canvas workspace transaction cannot be re-entered.")
        self._entered = True
        self._snapshot = self._capture()
        begin = getattr(self._workspace, "begin_atomic_update", None)
        commit_atomic = getattr(self._workspace, "commit_atomic_update", None)
        rollback_atomic = getattr(
            self._workspace,
            "rollback_atomic_update",
            None,
        )
        atomic_methods = (begin, commit_atomic, rollback_atomic)
        if not any(callable(method) for method in atomic_methods):
            return self
        if not all(callable(method) for method in atomic_methods):
            raise RuntimeError(
                "Canvas workspace exposes an incomplete atomic update API."
            )
        self._workspace_atomic_token = str(begin(self._operation) or "")
        if not self._workspace_atomic_token:
            raise RuntimeError("Canvas workspace did not start its atomic update.")
        blocker = getattr(self._controller, "blockSignals", None)
        if callable(blocker):
            try:
                self._controller_previous_signal_state = bool(blocker(True))
                self._controller_signals_blocked = True
            except Exception:
                rollback = getattr(self._workspace, "rollback_atomic_update", None)
                if callable(rollback):
                    rollback(
                        self._workspace_atomic_token,
                        assignments_before=self._snapshot.assignments,
                        assignments_after=self._current_assignments(),
                    )
                self._workspace_atomic_token = ""
                raise
        return self

    def __exit__(self, exc_type, exc, _traceback) -> bool:
        if self._committed:
            return False
        try:
            self.rollback()
        except Exception as rollback_error:
            if exc is not None:
                raise CanvasWorkspaceRollbackError(
                    f"{self._operation} failed and rollback was incomplete: {exc}"
                ) from rollback_error
            raise
        return False

    def set_layout(self, layout: str) -> None:
        self._layout_mutation_attempted = True
        outcome = self._workspace.set_layout(layout)
        self._require_accepted(
            outcome,
            canvas_issue(
                CanvasIssueCode.WORKSPACE_LAYOUT_REJECTED,
                f"Canvas workspace rejected layout {str(layout)!r}.",
                CanvasIssueCategory.USER_REJECTION,
                operation=self._operation,
                layout=str(layout),
            ),
        )
        if str(getattr(self._workspace, "layout_mode", "")) != str(layout):
            raise RuntimeError(
                f"Canvas workspace did not apply layout {str(layout)!r}."
            )

    def retain_panes(self, pane_ids: object) -> None:
        """Make an explicit destructive pane-collection change."""

        self._layout_mutation_attempted = True
        retainer = getattr(self._workspace, "retain_panes", None)
        if not callable(retainer):
            # Legacy embedded hosts still collapse through set_layout().  The
            # production workspace exposes the explicit collection contract.
            return
        outcome = retainer(pane_ids)
        self._require_accepted(
            outcome,
            canvas_issue(
                CanvasIssueCode.WORKSPACE_LAYOUT_REJECTED,
                "Canvas workspace rejected the explicit pane collection.",
                CanvasIssueCategory.USER_REJECTION,
                operation=self._operation,
                pane_ids=tuple(pane_ids),
            ),
        )

    def restore_pane_collection(self, pane_ids: object) -> None:
        """Restore stable pane identities/order when the workspace supports it."""

        restorer = getattr(self._workspace, "restore_pane_collection", None)
        if not callable(restorer):
            return
        self._layout_mutation_attempted = True
        outcome = restorer(pane_ids)
        self._require_accepted(
            outcome,
            canvas_issue(
                CanvasIssueCode.WORKSPACE_LAYOUT_REJECTED,
                "Canvas workspace rejected the saved pane collection.",
                CanvasIssueCategory.STALE_INPUT,
                operation=self._operation,
                pane_ids=tuple(pane_ids),
            ),
        )

    def register(self, spec):
        return self._register_with(self._controller.register, spec)

    def restore_descriptor(self, spec):
        restorer = getattr(self._controller, "restore_descriptor", None)
        if not callable(restorer):
            raise RuntimeError(
                "Canvas presentation controller cannot restore descriptors."
            )
        return self._register_with(restorer, spec)

    def update(self, spec):
        presentation_id = str(getattr(spec, "presentation_id", "") or "")
        if not presentation_id:
            raise RuntimeError("Canvas presentation update requires identity.")
        getter = getattr(self._controller, "spec", None)
        updater = getattr(self._controller, "update", None)
        if not callable(getter) or not callable(updater):
            raise RuntimeError(
                "Canvas presentation controller cannot update descriptors."
            )
        previous = getter(presentation_id)
        if previous is None:
            raise RuntimeError(
                f"Canvas presentation is unavailable for update: {presentation_id!r}."
            )
        self._updated_presentation_specs.setdefault(presentation_id, previous)
        updated = updater(spec)
        updated_id = str(getattr(updated, "presentation_id", "") or presentation_id)
        if updated_id != presentation_id:
            raise RuntimeError(
                "Canvas presentation update returned a different identity."
            )
        return updated

    def register_artifact_material(
        self,
        artifact_ref: str,
        material,
        *,
        retention=None,
        owner: str = "canvas.comparison",
    ):
        normalized = str(artifact_ref or "").strip()
        if not normalized:
            raise RuntimeError("Canvas material registration requires identity.")
        getter = getattr(self._controller, "artifact_material_record", None)
        registrar = getattr(self._controller, "register_artifact_material", None)
        if not callable(getter) or not callable(registrar):
            raise RuntimeError(
                "Canvas presentation controller cannot transact materials."
            )
        if normalized not in self._material_snapshots:
            self._material_snapshots[normalized] = getter(normalized)
        return registrar(
            normalized,
            material,
            retention=retention,
            owner=owner,
        )

    def _register_with(self, registrar, spec):
        presentation_id = str(getattr(spec, "presentation_id", "") or "")
        if not presentation_id:
            raise RuntimeError("Canvas presentation registration requires identity.")
        try:
            registered = registrar(spec)
        except Exception:
            spec_getter = getattr(self._controller, "spec", None)
            if (
                callable(spec_getter)
                and spec_getter(presentation_id) is not None
                and presentation_id not in self._registered_presentation_ids
            ):
                self._registered_presentation_ids.append(presentation_id)
            raise
        registered_id = str(
            getattr(registered, "presentation_id", "") or presentation_id
        )
        if registered_id != presentation_id:
            self._registered_presentation_ids.append(presentation_id)
            raise RuntimeError(
                "Canvas presentation registration returned a different identity."
            )
        self._registered_presentation_ids.append(presentation_id)
        return registered

    def assign(self, pane_id: str, presentation_id: str) -> None:
        outcome = self._controller.assign(pane_id, presentation_id)
        self._require_accepted(
            outcome,
            canvas_issue(
                CanvasIssueCode.PRESENTATION_ASSIGNMENT_REJECTED,
                "Canvas workspace transaction failed to assign presentation "
                f"{presentation_id!r} to pane {pane_id!r}.",
                CanvasIssueCategory.USER_REJECTION,
                operation=self._operation,
                pane_id=str(pane_id),
                presentation_id=str(presentation_id),
            ),
        )

    def activate(self, pane_id: str) -> None:
        if not pane_id:
            return
        outcome = self._workspace.activate_pane(pane_id)
        self._require_accepted(
            outcome,
            canvas_issue(
                CanvasIssueCode.WORKSPACE_ACTIVATION_REJECTED,
                f"Canvas workspace transaction could not activate pane {pane_id!r}.",
                CanvasIssueCategory.USER_REJECTION,
                operation=self._operation,
                pane_id=str(pane_id),
            ),
        )

    def commit(self) -> None:
        if self._rolled_back:
            raise RuntimeError("Cannot commit a rolled-back Canvas transaction.")
        if self._committed:
            return
        assignments_after = self._current_assignments()
        self._restore_controller_signals()
        committer = getattr(self._workspace, "commit_atomic_update", None)
        if self._workspace_atomic_token and callable(committer):
            committer(
                self._workspace_atomic_token,
                assignments_before=self._snapshot.assignments,
                assignments_after=assignments_after,
                registered_presentation_ids=tuple(self._registered_presentation_ids),
                updated_presentation_ids=tuple(self._updated_presentation_specs),
                material_refs=tuple(self._material_snapshots),
            )
            self._workspace_atomic_token = ""
        self._committed = True
        logger.info(
            "Canvas workspace transaction committed: operation=%s layout=%s "
            "active_pane=%s registered=%s updated=%s materials=%s",
            self._operation,
            getattr(self._workspace, "layout_mode", ""),
            getattr(self._workspace.active_pane(), "pane_id", ""),
            tuple(self._registered_presentation_ids),
            tuple(self._updated_presentation_specs),
            tuple(self._material_snapshots),
        )

    def rollback(self) -> None:
        if self._committed or self._rolled_back:
            return
        errors: list[str]
        try:
            errors = self._restore_snapshot()
        except Exception:
            logger.exception(
                "Canvas workspace transaction rollback crashed: operation=%s",
                self._operation,
            )
            errors = ["restore_snapshot:unexpected_error"]

        try:
            self._restore_controller_signals()
        except Exception:
            logger.exception(
                "Canvas transaction rollback could not restore controller signals: "
                "operation=%s",
                self._operation,
            )
            errors.append("restore_controller_signals")

        rollback_atomic = getattr(
            self._workspace,
            "rollback_atomic_update",
            None,
        )
        if self._workspace_atomic_token and callable(rollback_atomic):
            try:
                rollback_atomic(
                    self._workspace_atomic_token,
                    assignments_before=self._snapshot.assignments,
                    assignments_after=self._current_assignments(),
                    rollback_errors=tuple(errors),
                )
            except Exception:
                logger.exception(
                    "Canvas transaction could not finalize workspace rollback: "
                    "operation=%s",
                    self._operation,
                )
                errors.append("finalize_workspace_rollback")
            finally:
                self._workspace_atomic_token = ""

        self._rolled_back = True
        if errors:
            logger.critical(
                "Canvas workspace transaction rollback incomplete: "
                "operation=%s errors=%s",
                self._operation,
                tuple(errors),
            )
            raise CanvasWorkspaceRollbackError(
                f"Canvas workspace rollback incomplete: {', '.join(errors)}"
            )
        logger.warning(
            "Canvas workspace transaction rolled back: operation=%s layout=%s "
            "active_pane=%s",
            self._operation,
            self._snapshot.layout,
            self._snapshot.active_pane_id,
        )

    def _restore_snapshot(self) -> list[str]:
        errors: list[str] = []

        remover = getattr(
            self._controller,
            "remove_registered_presentation_for_rollback",
            None,
        )
        if not callable(remover):
            remover = getattr(self._controller, "remove", None)
        for presentation_id in reversed(self._registered_presentation_ids):
            try:
                if not callable(remover) or self._is_rejected(remover(presentation_id)):
                    errors.append(f"remove_presentation:{presentation_id}")
            except Exception:
                logger.exception(
                    "Canvas transaction rollback could not remove presentation: "
                    "operation=%s presentation=%s",
                    self._operation,
                    presentation_id,
                )
                errors.append(f"remove_presentation:{presentation_id}")

        updater = getattr(self._controller, "update", None)
        for presentation_id, previous in reversed(
            tuple(self._updated_presentation_specs.items())
        ):
            try:
                if not callable(updater):
                    errors.append(f"restore_presentation:{presentation_id}")
                    continue
                updater(previous)
            except Exception:
                logger.exception(
                    "Canvas transaction rollback could not restore presentation: "
                    "operation=%s presentation=%s",
                    self._operation,
                    presentation_id,
                )
                errors.append(f"restore_presentation:{presentation_id}")

        registrar = getattr(self._controller, "register_artifact_material", None)
        discarder = getattr(self._controller, "discard_artifact_material", None)
        for artifact_ref, previous in reversed(tuple(self._material_snapshots.items())):
            try:
                if previous is None:
                    if not callable(discarder):
                        errors.append(f"discard_material:{artifact_ref}")
                    else:
                        discarder(artifact_ref)
                    continue
                if not callable(registrar):
                    errors.append(f"restore_material:{artifact_ref}")
                    continue
                registrar(
                    artifact_ref,
                    previous.material,
                    retention=previous.retention,
                    owner=previous.owner,
                )
            except Exception:
                logger.exception(
                    "Canvas transaction rollback could not restore material: "
                    "operation=%s artifact=%s",
                    self._operation,
                    artifact_ref,
                )
                errors.append(f"restore_material:{artifact_ref}")

        current_pane_ids = tuple(str(pane.pane_id) for pane in self._workspace.panes())
        layout_changed = bool(
            str(getattr(self._workspace, "layout_mode", "")) != self._snapshot.layout
            or current_pane_ids != self._snapshot.pane_ids
        )
        if self._layout_mutation_attempted and layout_changed:
            try:
                restore_collection = getattr(
                    self._workspace,
                    "restore_pane_collection",
                    None,
                )
                if callable(restore_collection):
                    collection_outcome = restore_collection(self._snapshot.pane_ids)
                    if self._is_rejected(collection_outcome):
                        errors.append("restore_pane_collection")
                outcome = self._workspace.set_layout(self._snapshot.layout)
                if self._is_rejected(outcome):
                    errors.append(f"restore_layout:{self._snapshot.layout}")
            except Exception:
                logger.exception(
                    "Canvas transaction rollback could not restore layout: "
                    "operation=%s layout=%s",
                    self._operation,
                    self._snapshot.layout,
                )
                errors.append(f"restore_layout:{self._snapshot.layout}")

        for pane_id, presentation_id in self._snapshot.assignments:
            if not presentation_id or self._workspace.pane(pane_id) is None:
                continue
            assignment_getter = getattr(self._controller, "assignment", None)
            if (
                callable(assignment_getter)
                and str(assignment_getter(pane_id) or "") == presentation_id
            ):
                continue
            try:
                outcome = self._controller.assign(pane_id, presentation_id)
                if self._is_rejected(outcome):
                    errors.append(f"restore_assignment:{pane_id}:{presentation_id}")
            except Exception:
                logger.exception(
                    "Canvas transaction rollback could not restore assignment: "
                    "operation=%s pane=%s presentation=%s",
                    self._operation,
                    pane_id,
                    presentation_id,
                )
                errors.append(f"restore_assignment:{pane_id}:{presentation_id}")

        active = self._snapshot.active_pane_id
        try:
            current_active = self._workspace.active_pane()
            current_active_id = str(getattr(current_active, "pane_id", "") or "")
            if (
                active
                and current_active_id != active
                and self._is_rejected(self._workspace.activate_pane(active))
            ):
                errors.append(f"restore_active_pane:{active}")
        except Exception:
            logger.exception(
                "Canvas transaction rollback could not restore active pane: "
                "operation=%s pane=%s",
                self._operation,
                active,
            )
            errors.append(f"restore_active_pane:{active}")

        errors.extend(self._rollback_postcondition_errors())
        return errors

    def _rollback_postcondition_errors(self) -> list[str]:
        """Verify rollback effects instead of trusting collaborator return values."""

        errors: list[str] = []
        current_layout = str(getattr(self._workspace, "layout_mode", "") or "")
        if current_layout != self._snapshot.layout:
            errors.append(f"postcondition_layout:{current_layout}")

        current_pane_ids = tuple(str(pane.pane_id) for pane in self._workspace.panes())
        if current_pane_ids != self._snapshot.pane_ids:
            errors.append("postcondition_panes")

        current_active = self._workspace.active_pane()
        current_active_id = str(getattr(current_active, "pane_id", "") or "")
        if current_active_id != self._snapshot.active_pane_id:
            errors.append(f"postcondition_active_pane:{current_active_id}")

        if self._current_assignments() != self._snapshot.assignments:
            errors.append("postcondition_assignments")

        spec_getter = getattr(self._controller, "spec", None)
        if callable(spec_getter):
            for presentation_id in self._registered_presentation_ids:
                if spec_getter(presentation_id) is not None:
                    errors.append(
                        f"postcondition_remove_presentation:{presentation_id}"
                    )
            for presentation_id, previous in self._updated_presentation_specs.items():
                if spec_getter(presentation_id) != previous:
                    errors.append(
                        f"postcondition_restore_presentation:{presentation_id}"
                    )

        material_getter = getattr(
            self._controller,
            "artifact_material_record",
            None,
        )
        if callable(material_getter):
            for artifact_ref, previous in self._material_snapshots.items():
                current = material_getter(artifact_ref)
                if not self._material_records_match(current, previous):
                    errors.append(f"postcondition_restore_material:{artifact_ref}")
        return errors

    @staticmethod
    def _material_records_match(current, previous) -> bool:
        if current is None or previous is None:
            return current is previous
        return bool(
            getattr(current, "material", None) is getattr(previous, "material", None)
            and getattr(current, "retention", None)
            == getattr(previous, "retention", None)
            and str(getattr(current, "owner", ""))
            == str(getattr(previous, "owner", ""))
        )

    def _restore_controller_signals(self) -> None:
        if not self._controller_signals_blocked:
            return
        blocker = getattr(self._controller, "blockSignals", None)
        if callable(blocker):
            blocker(self._controller_previous_signal_state)
        self._controller_signals_blocked = False

    def _current_assignments(self) -> tuple[tuple[str, str], ...]:
        assignment_getter = getattr(self._controller, "assignment", None)
        return tuple(
            (
                str(pane.pane_id),
                (
                    str(assignment_getter(pane.pane_id) or "")
                    if callable(assignment_getter)
                    else ""
                ),
            )
            for pane in self._workspace.panes()
        )

    def _capture(self) -> CanvasWorkspaceMutationSnapshot:
        active = self._workspace.active_pane()
        return CanvasWorkspaceMutationSnapshot(
            layout=str(getattr(self._workspace, "layout_mode", "") or ""),
            active_pane_id=str(getattr(active, "pane_id", "") or ""),
            pane_ids=tuple(str(pane.pane_id) for pane in self._workspace.panes()),
            assignments=self._current_assignments(),
        )

    @staticmethod
    def _is_rejected(outcome) -> bool:
        if isinstance(outcome, CanvasOperationResult):
            return not outcome.ok
        return outcome is False

    @classmethod
    def _require_accepted(
        cls,
        outcome,
        fallback_issue: CanvasIssue,
    ) -> None:
        if isinstance(outcome, CanvasOperationResult):
            if outcome.ok:
                return
            issue = outcome.primary_issue or fallback_issue
            if issue.category in {
                CanvasIssueCategory.USER_REJECTION,
                CanvasIssueCategory.STALE_INPUT,
                CanvasIssueCategory.MISSING_CAPABILITY,
            }:
                raise CanvasWorkspaceMutationRejected(issue=issue)
            raise CanvasOperationFailure(issue)
        if outcome is False:
            raise CanvasWorkspaceMutationRejected(issue=fallback_issue)
