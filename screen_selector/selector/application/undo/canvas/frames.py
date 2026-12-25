"""One bounded history transition for mixed element/feature frame edits."""

from dataclasses import dataclass

from screen_selector.selector.application.undo.canvas.elements import (
    _capture_element_states,
    _restore_element_states,
)
from screen_selector.selector.application.undo.canvas.features import (
    _capture_feature_states,
    _restore_feature_states,
    _publish_feature_state_change,
)
from screen_selector.selector.application.undo.canvas.support import (
    _preparation_canvas, _source_remap_snapshots,
)
from ..project_command import (
    CommandMetadata,
    ProjectCommand,
    SubjectRef,
    TransitionDirection,
    TransitionPreparationError,
)
from ..snapshot_values import snapshot_values_equal


@dataclass(frozen=True)
class FrameMutationSnapshot:
    """Authored state of exactly the existing subjects declared by a command."""

    elements: dict
    features: dict

    @classmethod
    def capture(cls, document, element_ids, feature_ids):
        return cls(
            _capture_element_states(document, element_ids),
            _capture_feature_states(document, feature_ids),
        )

    def restore(self, document):
        # Both kinds are restored before the first observer is notified.
        _restore_feature_states(document, self.features)
        if self.elements:
            _restore_element_states(document, self.elements)
        if self.features:
            _publish_feature_state_change(document)


class CanvasFrameGeometryCommand(ProjectCommand):
    """Keep mixed geometry and its dependent authored state in one undo entry."""

    def __init__(self, document, *, before, after, label, generation):
        if (
            before.elements.keys() != after.elements.keys()
            or before.features.keys() != after.features.keys()
        ):
            raise ValueError("Frame mutation participants changed during the command")
        subjects = tuple(
            SubjectRef(kind, key)
            for kind, values in (
                ("element", before.elements),
                ("feature", before.features),
            )
            for key in sorted(values)
        )
        if not subjects:
            raise ValueError("Frame mutation requires existing subjects")
        super().__init__(
            CommandMetadata(
                label=label,
                project_generation=generation,
                affected_subjects=subjects,
                estimated_bytes=len(repr((before, after)).encode("utf-8", "replace")),
            )
        )
        self._controller = document
        self._before = before
        self._after = after
        self._skip_first_redo = True
        self._rollback_state = None

    def _prepare_source_remap(self, remap_subject):
        def subjects(state):
            return tuple(item.element for item in state.elements.values()) + tuple(
                item.feature for item in state.features.values()
            )
        return _source_remap_snapshots(self, remap_subject, {
            "_before": subjects, "_after": subjects,
        })

    def _prepare_transition(self, direction):
        expected = (
            self._after
            if direction is TransitionDirection.UNDO or self._skip_first_redo
            else self._before
        )
        target = self._after if direction is TransitionDirection.REDO else self._before
        projected = _preparation_canvas(self)
        current = FrameMutationSnapshot.capture(
            projected, expected.elements, expected.features
        )
        if not snapshot_values_equal(current, expected):
            raise TransitionPreparationError(
                "Canvas frames changed outside project history"
            )
        projected.stage_elements(target.elements)
        projected.stage_features(target.features)
        self._rollback_state = current

    def _apply_prepared_transition(self, direction, prepared_payload):
        if direction is TransitionDirection.REDO and self._skip_first_redo:
            self._skip_first_redo = False
        else:
            target = (
                self._after if direction is TransitionDirection.REDO else self._before
            )
            target.restore(self._controller)
        self._rollback_state = None

    def _rollback_failed_transition(self, direction, error):
        if self._rollback_state is not None:
            self._rollback_state.restore(self._controller)
        self._rollback_state = None
