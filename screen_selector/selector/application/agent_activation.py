"""Reviewed activation of one Canvas subject through the selection owner."""

from collections import OrderedDict
from dataclasses import dataclass
import math
import uuid

from jsonschema import Draft202012Validator, ValidationError

from .authoring.availability import frame_geometry
from .canvas_object_inventory import resolve_object
from .element_commands import ElementCommandError
from ..domain.selection_subject import SelectionSubject, SelectionSubjectKind


ACTIVATE_OBJECT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["object_kind", "subject_id", "expected_revision"],
    "properties": {
        "object_kind": {"type": "string", "enum": ["element", "feature"]},
        "subject_id": {"type": "string", "minLength": 1, "maxLength": 160},
        "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
    },
}


@dataclass(frozen=True)
class _Plan:
    subject: SelectionSubject
    revision: object
    item: object
    coordinator: object


class AgentActivationService:
    """Bounded, one-use previews; active subject is separate from SelectionSet."""

    def __init__(self, canvas, element_commands):
        self.canvas = canvas
        self.element_commands = element_commands
        self._prepared = OrderedDict()
        self._applying = False

    def _validate(self, arguments):
        try:
            Draft202012Validator(ACTIVATE_OBJECT_SCHEMA).validate(arguments)
        except ValidationError as exc:
            raise ElementCommandError("invalid_arguments", "Invalid activation arguments") from exc
        revision = self.element_commands.capture_turn_revision()
        if revision.digest != arguments["expected_revision"]:
            raise ElementCommandError("stale_query", "Canvas changed; inspect objects again")
        kind = arguments["object_kind"]
        identity = resolve_object(self.canvas, kind, arguments["subject_id"])
        subject = SelectionSubject(SelectionSubjectKind(kind), identity)
        items = self.canvas.elements_cache if kind == "element" else self.canvas.features_cache
        hidden = self.canvas.hidden_element_ids if kind == "element" else self.canvas.hidden_feature_ids
        item = items[identity]
        if identity in hidden:
            raise ElementCommandError("object_hidden", "The activation target is hidden")
        if self.canvas.is_object_locked(subject.kind, identity):
            raise ElementCommandError("objects_locked", "The activation target is locked")
        blocked = self.canvas.frame_document.availability((subject,))
        if blocked is not None:
            raise ElementCommandError("owner_rejected", "The target is not available in the current source")
        geometry = frame_geometry(item)
        source = self.canvas.image_source
        if source is None or source.width < 1 or source.height < 1:
            raise ElementCommandError("source_unavailable", "The source image is unavailable")
        bounds = geometry.bounds
        if (not all(math.isfinite(value) for value in bounds.as_tuple())
                or bounds.width < 1 or bounds.height < 1
                or bounds.left < 0 or bounds.top < 0
                or bounds.right > source.width or bounds.bottom > source.height
                or geometry.source_size not in (None, (source.width, source.height))):
            raise ElementCommandError("invalid_geometry", "The target geometry does not fit the source")
        coordinator = getattr(self.canvas.main_window_logic, "selection_coordinator", None)
        if not callable(getattr(coordinator, "activate_object", None)) or coordinator.canvas is not self.canvas:
            raise ElementCommandError("owner_rejected", "The selection owner is unavailable")
        reason = coordinator.draft_activation_block_reason()
        if self._applying or reason:
            raise ElementCommandError("busy", reason or "Another activation is applying")
        return revision, item, coordinator, subject

    def prepare(self, arguments):
        revision, item, coordinator, subject = self._validate(arguments)
        token = uuid.uuid4().hex
        self._prepared[token] = _Plan(subject, revision, item, coordinator)
        while len(self._prepared) > 32:
            self._prepared.popitem(last=False)
        return token, {"object_kind": subject.kind.value,
                       "subject_id": subject.id, "draft_preserved": True,
                       "results_invalidated": True,
                       "refresh_cv_required": True, "undo_available": False}

    def apply(self, token, arguments):
        plan = self._prepared.pop(token, None)
        if plan is None:
            raise ElementCommandError("preview_expired", "Prepare activation again")
        revision, item, coordinator, subject = self._validate(arguments)
        # The preview answers with the short number, so a key may come back as a number.
        if plan.subject != subject:
            raise ElementCommandError("preview_mismatch", "Activation differs from its preview")
        if not plan.revision.matches(revision) or item is not plan.item or coordinator is not plan.coordinator:
            raise ElementCommandError("stale_query", "The activation owner or target changed")
        self._applying = True
        try:
            coordinator.activate_object(subject, preserve_cv_draft=True)
            if self.canvas.selection_subject != subject:
                raise ElementCommandError("owner_rejected", "The selection owner rejected activation")
            if not plan.revision.matches(self.element_commands.capture_turn_revision()):
                raise ElementCommandError("stale_query", "Canvas changed during activation")
        finally:
            self._applying = False
        return {"object_kind": subject.kind.value, "subject_id": subject.id,
                "draft_preserved": True, "refresh_cv_required": True,
                "results_invalidated": True,
                "undo_available": False}

    def discard(self, token):
        self._prepared.pop(token, None)
