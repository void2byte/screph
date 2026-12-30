"""Canvas history: gateway."""

from __future__ import annotations

from copy import deepcopy
from collections.abc import Mapping
from screen_selector.selector.application.agent_region_review import note_changes
from screen_selector.selector.application.change_author import AuthorKind, current_author
from screen_selector.selector.application.geometry_edit_session import (
    ElementGeometrySnapshot,
)
from ..canvas_project_state import (
    capture_canvas_project_state,
    restore_canvas_project_state,
)
from ..snapshot_values import snapshot_values_equal
from .checkpoints import CanvasProjectCheckpointBoundary, CanvasProjectSnapshotCommand
from .elements import (
    CanvasElementCreationCommand,
    CanvasElementDeletionCommand,
    CanvasElementStateCommand,
    _CanvasSelectionState,
    _capture_element_presence,
    _capture_element_states,
    _capture_selection_state,
    _element_hierarchy_signature,
    _remove_element_presence,
    _restore_deleted_element_transition,
    _restore_element_states,
    _restore_selection_state,
)
from .features import (
    CanvasFeaturePresenceCommand,
    CanvasFeatureStateCommand,
    _CanvasFeatureState,
    _capture_feature_aggregate_state,
    _capture_feature_state,
    _capture_feature_states,
    _capture_owned_feature_states,
    _restore_feature_aggregate_state,
    _restore_feature_state,
)
from .geometry import (
    CanvasElementGeometryCommand,
    _restore_geometry,
    _validated_geometry_map,
)
from .membership import (
    SelectionAreaMembershipDeltaBoundary,
    SelectionAreaMembershipProjectCommand,
    _SelectionAreaMembershipState,
    _capture_selection_area_membership_state,
    _restore_selection_area_membership_state,
)
from .objects import (
    CanvasLayerStateCommand,
    CanvasMappingItemCommand,
    CanvasObjectFlagCommand,
    _capture_mapping_item_state,
    _capture_object_flag_state,
    _restore_layer_state,
    _restore_mapping_item_state,
    _restore_object_flag_state,
)
from .support import _values_equal


class CanvasProjectMutationGateway:
    """Record a completed safe mutation as one reversible project command."""

    def __init__(self, controller, service) -> None:
        self._controller = controller
        self._service = service
        self._checkpoint_owner_token = object()
        self._selection_area_membership_owner_token = object()

    def begin_checkpoint(self) -> CanvasProjectCheckpointBoundary:
        """Capture every mandatory bulk participant before any mutation."""

        return CanvasProjectCheckpointBoundary(
            owner_token=self._checkpoint_owner_token,
            before=capture_canvas_project_state(self._controller),
        )

    def begin_selection_area_membership(
        self,
        preview,
    ) -> SelectionAreaMembershipDeltaBoundary:
        """Capture only hierarchy/owner participants named by a frozen plan."""

        element_changes = tuple(getattr(preview, "element_changes", ()) or ())
        feature_changes = tuple(getattr(preview, "feature_changes", ()) or ())
        hierarchy_child_ids = tuple(
            sorted(
                {
                    str(change[0] or "").strip()
                    for change in element_changes
                    if len(change) == 3 and str(change[0] or "").strip()
                }
            )
        )
        element_ids = set(hierarchy_child_ids)
        for change in element_changes:
            if len(change) != 3:
                raise ValueError("selection-area element change is invalid")
            element_ids.update(
                str(value or "").strip()
                for value in change[1:]
                if str(value or "").strip()
            )
        feature_ids = tuple(
            sorted(
                {
                    str(change[0] or "").strip()
                    for change in feature_changes
                    if len(change) == 3 and str(change[0] or "").strip()
                }
            )
        )
        if not hierarchy_child_ids and not feature_ids:
            raise ValueError("selection-area membership plan has no changes")
        before = _capture_selection_area_membership_state(
            self._controller,
            element_ids=tuple(sorted(element_ids)),
            hierarchy_child_ids=hierarchy_child_ids,
            feature_ids=feature_ids,
        )
        return SelectionAreaMembershipDeltaBoundary(
            owner_token=self._selection_area_membership_owner_token,
            before=before,
        )

    def record_selection_area_membership_applied(
        self,
        boundary: SelectionAreaMembershipDeltaBoundary,
        *,
        label: str,
    ) -> bool:
        """Record an applied membership plan as a bounded typed delta."""

        before = self._selection_area_membership_before(boundary)
        try:
            after = _capture_selection_area_membership_state(
                self._controller,
                element_ids=before.element_ids,
                hierarchy_child_ids=before.hierarchy_child_ids,
                feature_ids=before.feature_ids,
            )
        except Exception:
            _restore_selection_area_membership_state(self._controller, before)
            raise
        if _values_equal(before, after):
            return False
        command = SelectionAreaMembershipProjectCommand(
            self._controller,
            before=before,
            after=after,
            label=label,
            generation=self._service.project_generation,
            already_applied=True,
        )
        try:
            result = self._service.execute(command)
        except Exception:
            _restore_selection_area_membership_state(self._controller, before)
            raise
        if not result.ok:
            _restore_selection_area_membership_state(self._controller, before)
            raise RuntimeError(
                result.message or "project membership history command failed"
            )
        return True

    def rollback_selection_area_membership(
        self,
        boundary: SelectionAreaMembershipDeltaBoundary,
    ) -> None:
        _restore_selection_area_membership_state(
            self._controller,
            self._selection_area_membership_before(boundary),
        )

    def _selection_area_membership_before(
        self,
        boundary: SelectionAreaMembershipDeltaBoundary,
    ) -> _SelectionAreaMembershipState:
        if not isinstance(boundary, SelectionAreaMembershipDeltaBoundary):
            raise TypeError("selection-area membership boundary is invalid")
        if boundary.owner_token is not self._selection_area_membership_owner_token:
            raise ValueError(
                "selection-area membership boundary belongs to another gateway"
            )
        return boundary.before

    def record_checkpoint_applied(
        self,
        boundary: CanvasProjectCheckpointBoundary,
        *,
        label: str,
    ) -> bool:
        """Capture and record the after-state, rolling back capture failure."""

        before = self._checkpoint_before(boundary)
        try:
            after = capture_canvas_project_state(self._controller)
        except Exception:
            restore_canvas_project_state(self._controller, before)
            raise
        return bool(self.record_applied(before, after, label=label))

    def rollback_checkpoint(
        self,
        boundary: CanvasProjectCheckpointBoundary,
    ) -> None:
        restore_canvas_project_state(
            self._controller,
            self._checkpoint_before(boundary),
        )

    def _checkpoint_before(
        self,
        boundary: CanvasProjectCheckpointBoundary,
    ) -> dict[str, object]:
        if not isinstance(boundary, CanvasProjectCheckpointBoundary):
            raise TypeError("Canvas project checkpoint boundary is invalid.")
        if boundary.owner_token is not self._checkpoint_owner_token:
            raise ValueError(
                "Canvas project checkpoint belongs to a different gateway."
            )
        return boundary.before

    def run(self, operation, *, label: str):
        before = capture_canvas_project_state(self._controller)
        try:
            operation_result = operation()
            self._note_changes(before["elements"], before["features"])
            after = capture_canvas_project_state(self._controller)
        except Exception:
            # A legacy mutator may perform several writes before reporting an
            # error.  Snapshot capture can fail after the mutation too; in
            # either case restore the exact pre-command state before
            # propagating the failure so no untracked edit survives.
            restore_canvas_project_state(self._controller, before)
            raise
        if self._states_equal(before, after):
            return operation_result if operation_result is not None else False
        command = self._checkpoint_command(before, after, label)
        try:
            result = self._service.execute(command)
        except Exception:
            restore_canvas_project_state(self._controller, before)
            raise
        if not result.ok:
            restore_canvas_project_state(self._controller, before)
            raise RuntimeError(result.message or "project history command failed")
        return True if operation_result is None else operation_result

    def run_frame_mutation(
        self, operation, *, element_ids=(), feature_ids=(), label: str
    ):
        """Commit one existing-frame operation without traversing the document."""
        from .frames import CanvasFrameGeometryCommand, FrameMutationSnapshot

        before = FrameMutationSnapshot.capture(
            self._controller, element_ids, feature_ids
        )
        try:
            result = operation()
            self._note_changes(before.elements, before.features, only=True)
            after = FrameMutationSnapshot.capture(
                self._controller, element_ids, feature_ids
            )
            if snapshot_values_equal(before, after):
                return result if result is not None else False
            command = CanvasFrameGeometryCommand(
                self._controller,
                before=before,
                after=after,
                label=label,
                generation=self._service.project_generation,
            )
            recorded = self._service.execute(command)
            if not recorded.ok:
                raise RuntimeError(recorded.message or "Frame history command failed")
        except Exception:
            before.restore(self._controller)
            raise
        return True if result is None else result

    def record_applied(self, before: dict, after: dict, *, label: str):
        """Record a mutation that was already applied (e.g. a completed drag)."""
        if self._states_equal(before, after):
            return False
        self._note_changes(before["elements"], before["features"])
        self._note_changes(before["elements"], before["features"], now=after)
        command = self._checkpoint_command(before, after, label)
        try:
            result = self._service.execute(command)
        except Exception:
            restore_canvas_project_state(self._controller, before)
            raise
        if not result.ok:
            restore_canvas_project_state(self._controller, before)
            raise RuntimeError(result.message or "project history command failed")
        return True

    def _note_changes(self, elements: Mapping, features: Mapping, *, now: Mapping | None = None,
                      only: bool = False) -> None:
        """For the review of what agents change, inside the same step of the history.

        ``elements`` and ``features`` are the states before it. ``only``: nothing else has changed; otherwise it is
        the whole project, where an edit by a person speaks of no single object. ``now``: the captured state after it.
        """

        author = current_author()
        if author.kind is AuthorKind.PROGRAM or author.kind is AuthorKind.PERSON and not only:
            return
        moved = frozenset()
        for kind, before in (("element", elements), ("feature", features)):
            present = getattr(self._controller, f"{kind}s_cache", {}) if now is None else now[f"{kind}s"]
            if only:
                present = {key: present[key] for key in before if key in present}
            moved = note_changes(
                author, kind, {key: getattr(state, kind, state) for key, state in before.items()}, present,
                moved_along=moved)

    def _note_creation(self, kind: str, key: str) -> None:
        present = getattr(self._controller, f"{kind}s_cache", {})
        if key in present:
            note_changes(current_author(), kind, {}, {key: present[key]})

    def _checkpoint_command(self, before: dict, after: dict, label: str):
        generation = self._service.project_generation
        stack = self._service.stack
        index = stack.index()
        # Only the applied side of the cursor survives a new edit. A macro ends
        # in its last child, which may itself be a macro.
        previous = stack.command(index - 1) if index else None
        while previous is not None and previous.childCount():
            previous = previous.child(previous.childCount() - 1)
        return CanvasProjectSnapshotCommand(
            self._controller,
            before=before,
            after=after,
            label=label,
            generation=generation,
            already_applied=True,
            previous=previous if isinstance(previous, CanvasProjectSnapshotCommand) else None,
        )

    def record_geometry_applied(
        self,
        before: Mapping[str, ElementGeometrySnapshot],
        after: Mapping[str, ElementGeometrySnapshot],
        *,
        label: str,
    ) -> bool:
        """Record an already committed geometry edit as a bounded typed delta."""

        before_map = _validated_geometry_map(before)
        after_map = _validated_geometry_map(after)
        if before_map == after_map:
            return False
        command = CanvasElementGeometryCommand(
            self._controller,
            before=before_map,
            after=after_map,
            label=label,
            generation=self._service.project_generation,
            already_applied=True,
        )
        result = self._service.execute(command)
        if not result.ok:
            _restore_geometry(self._controller, before_map)
            raise RuntimeError(
                result.message or "project geometry history command failed"
            )
        return True

    def run_element_creation(self, element, operation, *, label: str):
        """Run one creation without copying unrelated project participants."""

        selection_before = _capture_selection_state(self._controller)
        original_id = str(getattr(element, "id", "") or "")
        if (
            original_id
            and _capture_element_presence(
                self._controller,
                original_id,
                allow_missing=True,
            )
            is not None
        ):
            raise ValueError(f"Canvas element already exists: {original_id}")
        try:
            operation_result = operation()
            element_id = str(
                operation_result or getattr(element, "id", "") or ""
            ).strip()
            self._note_creation("element", element_id)
            created = _capture_element_presence(
                self._controller,
                element_id,
                allow_missing=False,
            )
        except Exception:
            element_id = str(getattr(element, "id", "") or "").strip()
            elements = getattr(self._controller, "elements_cache", {})
            if element_id and elements.get(element_id) is element:
                _remove_element_presence(self._controller, element_id)
                _restore_selection_state(self._controller, selection_before)
                setattr(element, "id", original_id)
            raise
        command = CanvasElementCreationCommand(
            self._controller,
            created=created,
            selection_before=selection_before,
            selection_after=_capture_selection_state(self._controller),
            label=label,
            generation=self._service.project_generation,
            already_applied=True,
        )
        result = self._service.execute(command)
        if not result.ok:
            _remove_element_presence(self._controller, created.element_id)
            _restore_selection_state(self._controller, selection_before)
            setattr(element, "id", original_id)
            raise RuntimeError(
                result.message or "project element history command failed"
            )
        return operation_result

    def begin_element_creation(self) -> _CanvasSelectionState:
        """Capture only the small participant state needed before UI creation."""

        return _capture_selection_state(self._controller)

    def record_element_creation_applied(
        self,
        element,
        selection_before: _CanvasSelectionState,
        *,
        label: str,
    ) -> bool:
        """Record an element already created by the interactive tool flow."""

        if not isinstance(selection_before, _CanvasSelectionState):
            raise TypeError("element creation boundary is invalid")
        element_id = str(getattr(element, "id", "") or "").strip()
        self._note_creation("element", element_id)
        created = _capture_element_presence(
            self._controller,
            element_id,
            allow_missing=False,
        )
        command = CanvasElementCreationCommand(
            self._controller,
            created=created,
            selection_before=selection_before,
            selection_after=_capture_selection_state(self._controller),
            label=label,
            generation=self._service.project_generation,
            already_applied=True,
        )
        result = self._service.execute(command)
        if not result.ok:
            _remove_element_presence(self._controller, element_id)
            _restore_selection_state(self._controller, selection_before)
            raise RuntimeError(
                result.message or "project element history command failed"
            )
        return True

    def run_element_deletion(self, element_id: str, operation, *, label: str):
        """Delete one element without copying unrelated project participants."""

        normalized = str(element_id or "").strip()
        deleted = _capture_element_presence(
            self._controller,
            normalized,
            allow_missing=False,
        )
        selection_before = _capture_selection_state(self._controller)
        features_before = _capture_owned_feature_states(
            self._controller,
            normalized,
        )
        try:
            operation_result = operation()
            if (
                _capture_element_presence(
                    self._controller,
                    normalized,
                    allow_missing=True,
                )
                is not None
            ):
                raise RuntimeError(
                    f"Canvas element deletion did not remove {normalized!r}"
                )
            features_after = _capture_feature_states(
                self._controller,
                features_before,
            )
            command = CanvasElementDeletionCommand(
                self._controller,
                deleted=deleted,
                selection_before=selection_before,
                selection_after=_capture_selection_state(self._controller),
                features_before=tuple(features_before.values()),
                features_after=tuple(features_after.values()),
                label=label,
                generation=self._service.project_generation,
                already_applied=True,
            )
            result = self._service.execute(command)
        except Exception:
            _restore_deleted_element_transition(
                self._controller,
                deleted,
                features_before,
                selection_before,
            )
            raise
        if not result.ok:
            _restore_deleted_element_transition(
                self._controller,
                deleted,
                features_before,
                selection_before,
            )
            raise RuntimeError(
                result.message or "project element history command failed"
            )
        return True if operation_result is None else operation_result

    def run_element_mutation(self, element_ids, operation, *, label: str):
        """Run edits of existing elements without copying unrelated graph state."""

        normalized_ids = tuple(
            sorted({str(item or "").strip() for item in element_ids or ()} - {""})
        )
        if not normalized_ids:
            return operation()
        before = _capture_element_states(
            self._controller,
            {item: None for item in normalized_ids},
        )
        try:
            operation_result = operation()
            self._note_changes(before, {}, only=True)
            after = _capture_element_states(self._controller, before)
            changed_hierarchy = tuple(
                item
                for item in normalized_ids
                if _element_hierarchy_signature(before[item])
                != _element_hierarchy_signature(after[item])
            )
            if changed_hierarchy:
                raise RuntimeError(
                    "element hierarchy edits require an aggregate checkpoint: "
                    + ", ".join(changed_hierarchy)
                )
        except Exception:
            _restore_element_states(self._controller, before)
            raise
        if _values_equal(before, after):
            return operation_result if operation_result is not None else False
        command = CanvasElementStateCommand(
            self._controller,
            before=before,
            after=after,
            label=label,
            generation=self._service.project_generation,
            already_applied=True,
        )
        try:
            result = self._service.execute(command)
        except Exception:
            _restore_element_states(self._controller, before)
            raise
        if not result.ok:
            _restore_element_states(self._controller, before)
            raise RuntimeError(
                result.message or "project element-state history command failed"
            )
        return True if operation_result is None else operation_result

    def capture_feature_state(self, feature_id: str) -> _CanvasFeatureState:
        return _capture_feature_state(self._controller, feature_id)

    def run_feature_mutation(self, feature_id: str, operation, *, label: str):
        """Run an edit of one existing feature without a project checkpoint."""

        before = _capture_feature_state(self._controller, feature_id)
        try:
            operation_result = operation()
            after = _capture_feature_state(self._controller, feature_id)
        except Exception:
            _restore_feature_state(self._controller, before)
            raise
        if _values_equal(before, after):
            return operation_result if operation_result is not None else False
        try:
            self.record_feature_state_applied(before, after, label=label)
        except Exception:
            _restore_feature_state(self._controller, before)
            raise
        return True if operation_result is None else operation_result

    def run_feature_presence_mutation(
        self,
        feature_id: str,
        operation,
        *,
        label: str,
    ):
        """Run one feature create/delete with only its bounded aggregate."""

        normalized = str(feature_id or "").strip()
        if not normalized:
            raise ValueError("feature lifecycle boundary requires an id")
        before = _capture_feature_aggregate_state(self._controller, normalized)
        try:
            operation_result = operation()
            if before.feature is None:
                self._note_creation("feature", normalized)
            after = _capture_feature_aggregate_state(self._controller, normalized)
            if _values_equal(before, after):
                return operation_result if operation_result is not None else False
            command = CanvasFeaturePresenceCommand(
                self._controller,
                before=before,
                after=after,
                label=label,
                generation=self._service.project_generation,
                already_applied=True,
            )
            result = self._service.execute(command)
        except Exception:
            _restore_feature_aggregate_state(self._controller, before)
            raise
        if not result.ok:
            _restore_feature_aggregate_state(self._controller, before)
            raise RuntimeError(
                result.message or "project feature lifecycle history command failed"
            )
        return True if operation_result is None else operation_result

    def run_object_flag_mutation(
        self,
        attribute: str,
        members,
        operation,
        *,
        label: str,
    ):
        """Run a visibility/lock change without copying canonical objects."""

        before = _capture_object_flag_state(
            self._controller,
            attribute,
            members,
        )
        try:
            operation_result = operation()
            after = _capture_object_flag_state(
                self._controller,
                attribute,
                before.members,
            )
        except Exception:
            _restore_object_flag_state(self._controller, before)
            raise
        if _values_equal(before, after):
            return operation_result if operation_result is not None else False
        command = CanvasObjectFlagCommand(
            self._controller,
            before=before,
            after=after,
            label=label,
            generation=self._service.project_generation,
            already_applied=True,
        )
        try:
            result = self._service.execute(command)
        except Exception:
            _restore_object_flag_state(self._controller, before)
            raise
        if not result.ok:
            _restore_object_flag_state(self._controller, before)
            raise RuntimeError(
                result.message or "project Canvas object-state history command failed"
            )
        return True if operation_result is None else operation_result

    def run_mapping_item_mutation(
        self,
        attribute: str,
        item_id: str,
        operation,
        *,
        label: str,
    ):
        """Run one feature-match or markup-group edit as a bounded delta."""

        before = _capture_mapping_item_state(
            self._controller,
            attribute,
            item_id,
        )
        try:
            operation_result = operation()
            after = _capture_mapping_item_state(
                self._controller,
                attribute,
                item_id,
            )
        except Exception:
            _restore_mapping_item_state(self._controller, before)
            raise
        if _values_equal(before, after):
            return operation_result if operation_result is not None else False
        command = CanvasMappingItemCommand(
            self._controller,
            before=before,
            after=after,
            label=label,
            generation=self._service.project_generation,
            already_applied=True,
        )
        try:
            result = self._service.execute(command)
        except Exception:
            _restore_mapping_item_state(self._controller, before)
            raise
        if not result.ok:
            _restore_mapping_item_state(self._controller, before)
            raise RuntimeError(
                result.message or "project Canvas mapping history command failed"
            )
        return True if operation_result is None else operation_result

    def record_feature_state_applied(
        self,
        before: _CanvasFeatureState,
        after: _CanvasFeatureState,
        *,
        label: str,
    ) -> bool:
        if not isinstance(before, _CanvasFeatureState) or not isinstance(
            after,
            _CanvasFeatureState,
        ):
            raise TypeError("feature state boundary is invalid")
        if _values_equal(before, after):
            return False
        for state in (self._controller.features_cache.get(before.feature_id), after.feature):
            if state is not None:
                key = before.feature_id
                note_changes(current_author(), "feature", {key: before.feature}, {key: state})
        command = CanvasFeatureStateCommand(
            self._controller,
            before=before,
            after=after,
            label=label,
            generation=self._service.project_generation,
            already_applied=True,
        )
        result = self._service.execute(command)
        if not result.ok:
            _restore_feature_state(self._controller, before)
            raise RuntimeError(
                result.message or "project feature history command failed"
            )
        return True

    def record_layer_state_applied(
        self,
        before: Mapping,
        after: Mapping,
        *,
        label: str,
    ) -> bool:
        before_state = deepcopy(dict(before or {}))
        after_state = deepcopy(dict(after or {}))
        if _values_equal(before_state, after_state):
            return False
        command = CanvasLayerStateCommand(
            self._controller,
            before=before_state,
            after=after_state,
            label=label,
            generation=self._service.project_generation,
            already_applied=True,
        )
        result = self._service.execute(command)
        if not result.ok:
            _restore_layer_state(self._controller, before_state)
            raise RuntimeError(result.message or "project layer history command failed")
        return True

    @staticmethod
    def _states_equal(before: dict, after: dict) -> bool:
        return snapshot_values_equal(before, after)
