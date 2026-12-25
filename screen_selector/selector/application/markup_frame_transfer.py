"""Reviewed moves of authored markup between frames of the timeline.

Two operations share one plan and one apply:

* ``transfer`` moves chosen elements and features (by default with their
  descendants and owned features) onto the frame shown on Canvas;
* ``replace`` moves the whole markup of another frame onto the shown image:
  the markup stays as authored and the image under it changes.

Both keep object IDs, relations and CV bindings and shift geometry by a
whole-pixel offset. The target is always the image shown on Canvas, because
only a published Canvas source carries the exact identity an object is bound
to. The plan lists every consequence before anything changes; cases that
would silently break markup are refused with a code. The apply step is the
shared ``apply_markup_transfer``: one project-history entry, one Undo.
"""

from __future__ import annotations

from collections import Counter, OrderedDict
from copy import deepcopy
from dataclasses import dataclass
import json
import logging
from typing import Any, Mapping
import uuid

from jsonschema import Draft202012Validator, ValidationError
from PySide6.QtCore import QCoreApplication

from screen_selector.cv.deferred_binding import PROPERTY_KEY as BINDING_KEY
from screen_selector.cv.reference_assets import PREFIX as REFERENCE_PREFIX
from screen_selector.selector.application.agent_geometry import REF_SCHEMA, REVISION_SCHEMA
from screen_selector.selector.application.authoring.frame_scope import parse_source_frame_ref
from screen_selector.selector.application.authoring.subtree import element_subtree_ids
from screen_selector.selector.application.canvas_object_inventory import capture_manager, resolve_references
from screen_selector.selector.application.element_commands import ElementCommandError
from screen_selector.selector.application.image_edit_markup_transfer import (
    CV_INTENT_REBOUND,
    FRAME_TRANSFER_PROPERTY,
    MarkupTransferPlan,
    OffsetMap,
    _object_token,
    apply_markup_transfer,
    comparable_token,
    plan_markup_transfer,
    rebind_cv_binding,
)
from screen_selector.selector.domain.image_edit_markup import (
    MarkupTransferDecision,
    Placement,
    Resolution,
    resolve,
)
from screen_selector.selector.domain.image_source import CanvasImageSource
from screen_selector.selector.domain.selection_subject import SelectionSubject

logger = logging.getLogger(__name__)

MAX_OBJECTS = 2000
PREVIEW_OBJECTS = 200
PREVIEW_ROWS = 50
REFERENCE_CHECKS = 100

_OFFSET = {"type": "integer", "minimum": -32768, "maximum": 32768}
_POLICY = {
    "dx": _OFFSET,
    "dy": _OFFSET,
    "partial": {"enum": ["clip", "fit", "keep", "delete"]},
    "outside": {"enum": ["fit", "keep", "delete"]},
    "min_visible_percent": {"type": "integer", "minimum": 0, "maximum": 100},
    "allow_family_split": {"type": "boolean"},
}
TRANSFER_SCHEMAS = {
    "transfer": {
        "type": "object", "additionalProperties": False,
        "required": ["expected_revision", "targets"],
        "properties": {
            "expected_revision": REVISION_SCHEMA,
            "targets": {"type": "array", "minItems": 1, "maxItems": 500,
                        "uniqueItems": True, "items": REF_SCHEMA},
            "include_descendants": {"type": "boolean"},
            **_POLICY,
        },
    },
    "replace": {
        "type": "object", "additionalProperties": False,
        "required": ["expected_revision", "from_frame_index"],
        "properties": {
            "expected_revision": REVISION_SCHEMA,
            "from_frame_index": {"type": "integer", "minimum": 0},
            **_POLICY,
        },
    },
}


class MarkupTransferError(ElementCommandError):
    """A refusal with the objects that caused it, for the caller's review."""

    def __init__(self, code: str, message: str, details: Mapping[str, Any] | None = None) -> None:
        super().__init__(code, message)
        self.details = dict(details or {})


@dataclass(frozen=True)
class _Draft:
    plan: MarkupTransferPlan
    decision: MarkupTransferDecision
    identities: tuple[tuple[str, str, object], ...]
    preview: dict[str, Any]
    moving: tuple[tuple[str, str], ...]
    deleting: tuple[tuple[str, str], ...]
    from_key: str


@dataclass(frozen=True)
class _Prepared:
    operation: str
    arguments: dict[str, Any]
    revision: object
    draft: _Draft


def _frame_ref(item) -> str:
    return str((getattr(item, "properties", None) or {}).get("geometry_source_frame_ref") or "")


def _frame_key(item) -> str:
    """Image an object is bound to: its timeline frame, else its image token."""
    frame_ref = _frame_ref(item)
    return frame_ref if frame_ref else "image:" + _object_token(item)


def _key(subject: SelectionSubject) -> tuple[str, str]:
    return subject.kind.value, subject.id


def _bbox(geometry) -> dict:
    return geometry.bounds.to_bbox_payload()


def _item_geometry(kind: str, item):
    if kind == "element":
        return item.geometry_v1
    return item.geometry.geometry_v1 if item.geometry is not None else None


def _reference_uris(value, found=None) -> list[str]:
    """Reference images named anywhere in a binding (method, pipeline, graph)."""
    found = [] if found is None else found
    if isinstance(value, str):
        if value.startswith(REFERENCE_PREFIX) and value not in found:
            found.append(value)
    elif isinstance(value, Mapping):
        for item in value.values():
            _reference_uris(item, found)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reference_uris(item, found)
    return found


class MarkupFrameTransferService:
    """Selector-owned plan/apply port for moves of markup between frames."""

    CACHE_LIMIT = 16

    def __init__(self, canvas, element_commands) -> None:
        self.canvas = canvas
        self.element_commands = element_commands
        self._prepared: OrderedDict[str, _Prepared] = OrderedDict()
        self._applying = False

    # -- public port -------------------------------------------------------------------

    def prepare(self, operation: str, arguments: Mapping[str, Any]) -> tuple[str, dict]:
        arguments = deepcopy(dict(arguments))
        self._validate(operation, arguments)
        revision = self._revision(arguments["expected_revision"])
        arguments = self._named(arguments)
        draft = self._build(operation, arguments)
        token = uuid.uuid4().hex
        self._prepared[token] = _Prepared(operation, arguments, revision, draft)
        while len(self._prepared) > self.CACHE_LIMIT:
            self._prepared.popitem(last=False)
        return token, deepcopy(draft.preview)

    def apply(self, token: str, operation: str, arguments: Mapping[str, Any]) -> dict:
        if self._applying:
            raise ElementCommandError("busy", "A markup transfer is already applying.")
        prepared = self._prepared.pop(token, None)
        if prepared is None:
            raise ElementCommandError("preview_expired", "Create a new markup transfer preview.")
        if prepared.operation != operation or prepared.arguments != self._named(arguments):
            raise ElementCommandError("preview_mismatch", "The action differs from its preview.")
        canvas = self.canvas
        self._applying = True
        try:
            # A pending pointer edit is committed first: it may change the
            # very objects of the plan, which the revision check then reports.
            if not canvas.finalize_pending_geometry_edit(trigger="markup_transfer"):
                raise ElementCommandError("owner_rejected", "A pending geometry edit was rejected.")
            self._revision(prepared.arguments["expected_revision"], prepared.revision)
            if any(self._item(kind, identity) is not item
                   for kind, identity, item in prepared.draft.identities):
                raise ElementCommandError("stale_query", "An object was replaced after preview.")
            draft = self._build(operation, prepared.arguments)
            if draft.plan != prepared.draft.plan or draft.decision != prepared.draft.decision:
                raise ElementCommandError("stale_query", "The transfer plan changed after preview.")
            plan = draft.plan
            element_ids = tuple(identity for kind, identity in draft.moving if kind == "element")
            feature_ids = tuple(identity for kind, identity in draft.moving if kind == "feature")
            previous_context = (canvas.build_selection_context_token(element_ids[0]).to_dict()
                                if element_ids else {})
            label = (
                QCoreApplication.translate("MarkupFrameTransfer", "Заменить изображение под разметкой")
                if operation == "replace"
                else QCoreApplication.translate("MarkupFrameTransfer", "Перенести разметку на другой кадр")
            )
            # The outer transaction owns the single history entry, so a failed
            # postcondition restores every object, relation and CV binding.
            with canvas.canonical_markup_apply_transaction(label=label):
                result = apply_markup_transfer(canvas, plan, draft.decision, label=label, strict=True)
                self._verify(draft, result)
            # The same publication as any committed geometry change: membership
            # previews and derived CV results of the moved objects become stale,
            # nothing is recomputed, autosave is requested.
            document = canvas.frame_document
            document.invalidate_geometry(element_ids, feature_ids, reason="markup_transferred")
            document.publish_geometry(element_ids, feature_ids, previous_context, None)
            remaining = self._remaining(draft.from_key, exclude=())
            return {
                "operation": operation,
                "moved": list(result.moved), "clipped": list(result.clipped),
                "fitted": list(result.fitted), "kept": list(result.kept),
                "deleted": list(result.deleted),
                "count": result.transferred,
                "from": deepcopy(draft.preview["from"]), "to": deepcopy(draft.preview["to"]),
                "offset": deepcopy(draft.preview["offset"]),
                "cv_bindings": dict(result.cv_intents),
                "source_frame": {
                    "remaining_element_ids": remaining["element_ids"][:PREVIEW_OBJECTS],
                    "remaining_feature_ids": remaining["feature_ids"][:PREVIEW_OBJECTS],
                    "remaining_count": len(remaining["element_ids"]) + len(remaining["feature_ids"]),
                    "released": not remaining["element_ids"] and not remaining["feature_ids"],
                },
                "ids_preserved": True,
                "revision": self.element_commands.capture_turn_revision().digest,
                "undo_available": True,
            }
        finally:
            self._applying = False
            canvas.update_view()

    def discard(self, token: str) -> None:
        self._prepared.pop(token, None)

    # -- checks ------------------------------------------------------------------------

    def _named(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """The arguments with every object under its short number, as the preview answers."""
        named = dict(arguments)
        if "targets" in named:
            named["targets"] = resolve_references(self.canvas, named["targets"])
        return named

    def _validate(self, operation: str, arguments: dict) -> None:
        schema = TRANSFER_SCHEMAS.get(operation)
        if schema is None:
            raise ElementCommandError("unsupported_operation", "Unsupported markup transfer operation.")
        try:
            json.dumps(arguments, allow_nan=False)
            Draft202012Validator(schema).validate(arguments)
        except (ValidationError, TypeError, ValueError) as exc:
            raise ElementCommandError(
                "invalid_arguments", "Markup transfer arguments must match the schema.") from exc

    def _revision(self, expected: str, captured=None):
        revision = self.element_commands.capture_turn_revision()
        if revision.digest != expected or (captured is not None and not captured.matches(revision)):
            raise ElementCommandError("stale_query", "Canvas changed. Inspect objects again.")
        return revision

    def _item(self, kind: str, identity: str):
        return (self.canvas.elements_cache if kind == "element" else self.canvas.features_cache).get(identity)

    def _verify(self, draft: _Draft, result) -> None:
        target = draft.plan.target_frame_ref
        transferred = set(result.moved) | set(result.clipped) | set(result.fitted)
        for kind, identity in draft.moving:
            item = self._item(kind, identity)
            if identity not in transferred or item is None or _frame_ref(item) != target:
                raise ElementCommandError("postcondition_failed", "Selector did not move every planned object.")
        for kind, identity in draft.deleting:
            if self._item(kind, identity) is not None:
                raise ElementCommandError("postcondition_failed", "Selector did not delete a planned object.")

    # -- plan --------------------------------------------------------------------------

    def _target(self) -> dict:
        source = getattr(self.canvas, "image_source", None)
        if not isinstance(source, CanvasImageSource) or source.width < 1 or source.height < 1:
            raise MarkupTransferError("source_unavailable", "There is no image on Canvas.")
        frame_ref = str(source.frame_ref or "")
        if not frame_ref:
            raise MarkupTransferError(
                "transfer_target_not_timeline_frame",
                "The shown image is not a timeline frame. Seek to the target frame first.")
        if not str(source.context.source_image_sha256 or ""):
            raise MarkupTransferError(
                "transfer_target_not_published",
                "The shown frame has no image identity yet. Retry after the frame is published.")
        preview = dict(getattr(source.context, "metadata", {}).get("preview_timeline_context", {}))
        frame_index = preview.get("frame_index") if preview.get("frame_ref") == frame_ref else None
        indices, clips = self._placements(frame_ref)
        if frame_index is None and len(indices) == 1:
            frame_index = indices[0]
        return {"frame_ref": frame_ref, "frame_index": frame_index, "frame_indices": indices,
                "clip_ids": clips, "size": [int(source.width), int(source.height)],
                "token": self.canvas.geometry_source_revision_token()}

    def _placements(self, frame_ref: str) -> tuple[list[int], list[str]]:
        manager = capture_manager(self.canvas)
        ref = parse_source_frame_ref(frame_ref)
        if manager is None or ref is None:
            return [], []
        try:
            placements = manager.timeline_mapping_service().project_source_ref(ref)
        except (AttributeError, TypeError, ValueError):
            return [], []
        return (sorted({int(item.timeline_frame_index) for item in placements}),
                sorted({str(item.clip_id) for item in placements}))

    def _frame_ref_at(self, frame_index: int) -> str:
        manager = capture_manager(self.canvas)
        if manager is None:
            raise MarkupTransferError("transfer_capture_unavailable", "The Capture timeline is unavailable.")
        try:
            count = int(manager.get_frame_count())
            if not 0 <= frame_index < count:
                raise MarkupTransferError(
                    "transfer_frame_out_of_range", "The source frame index is outside the timeline.",
                    {"frame_count": count})
            ref = manager.timeline_mapping_service().resolve_placement(frame_index).source_frame_ref
        except MarkupTransferError:
            raise
        except (AttributeError, TypeError, ValueError, LookupError) as exc:
            raise MarkupTransferError(
                "transfer_capture_unavailable", "Capture did not resolve the source frame.") from exc
        ordinal = "" if ref.source_frame_ordinal is None else int(ref.source_frame_ordinal)
        return f"{ref.asset_id}@{ref.asset_revision_id}:{ordinal}"

    def _stores(self):
        return self.canvas.elements_cache, self.canvas.features_cache

    def _remaining(self, from_key: str, *, exclude) -> dict[str, list[str]]:
        elements, features = self._stores()
        gone = set(exclude)
        return {
            "element_ids": sorted(str(key) for key, item in elements.items()
                                  if _frame_key(item) == from_key and ("element", str(key)) not in gone),
            "feature_ids": sorted(str(key) for key, item in features.items()
                                  if _frame_key(item) == from_key and ("feature", str(key)) not in gone),
        }

    def _subjects(self, operation: str, arguments: dict, target: dict):
        """Subjects to move, their common source image and what was left out."""
        elements, features = self._stores()
        if operation == "replace":
            from_ref = self._frame_ref_at(arguments["from_frame_index"])
            if from_ref == target["frame_ref"]:
                raise MarkupTransferError(
                    "transfer_same_frame", "The source frame is the frame shown on Canvas.")
            ids = self._remaining(from_ref, exclude=())
            if not ids["element_ids"] and not ids["feature_ids"]:
                raise MarkupTransferError(
                    "transfer_source_frame_empty", "The source frame has no markup.",
                    {"from_frame_ref": from_ref})
            subjects = ([SelectionSubject.element(key) for key in ids["element_ids"]]
                        + [SelectionSubject.feature(key) for key in ids["feature_ids"]])
            return subjects, from_ref, from_ref, []
        refs = list(dict.fromkeys((row["object_kind"], row["id"]) for row in arguments["targets"]))
        keys = Counter(_frame_key(self._item(kind, identity)) for kind, identity in refs)
        if len(keys) != 1:
            raise MarkupTransferError(
                "transfer_mixed_source_frames",
                "The chosen objects belong to different frames. Move one frame's objects per command.",
                {"source_frames": sorted(keys)[:PREVIEW_ROWS]})
        from_key = next(iter(keys))
        from_ref = "" if from_key.startswith("image:") else from_key
        same_image = from_key == "image:" + comparable_token(target["token"])
        if from_ref == target["frame_ref"] or same_image:
            raise MarkupTransferError(
                "transfer_same_frame",
                "The objects already belong to the shown frame. Use canvas.move_objects to shift them.")
        element_ids = [identity for kind, identity in refs if kind == "element"]
        feature_ids = [identity for kind, identity in refs if kind == "feature"]
        elsewhere = []
        if arguments.get("include_descendants", True):
            for identity in element_subtree_ids(elements, element_ids):
                item = elements.get(identity)
                if item is None or identity in element_ids:
                    continue
                if _frame_key(item) == from_key:
                    element_ids.append(identity)
                else:
                    elsewhere.append(identity)
            chosen = set(element_ids)
            for key, feature in features.items():
                if (str(feature.owner_element_id or "") in chosen and str(key) not in feature_ids
                        and _frame_key(feature) == from_key):
                    feature_ids.append(str(key))
        subjects = ([SelectionSubject.element(key) for key in element_ids]
                    + [SelectionSubject.feature(key) for key in feature_ids])
        return subjects, from_key, from_ref, elsewhere

    def _build(self, operation: str, arguments: dict) -> _Draft:
        canvas = self.canvas
        if canvas._project_mutation_gateway() is None:
            raise ElementCommandError("history_unavailable", "Project history is unavailable.")
        target = self._target()
        subjects, from_key, from_ref, elsewhere = self._subjects(operation, arguments, target)
        if len(subjects) > MAX_OBJECTS:
            raise MarkupTransferError(
                "too_many_targets", "A transfer moves at most 2000 objects, including contents.",
                {"count": len(subjects)})
        dx, dy = int(arguments.get("dx", 0)), int(arguments.get("dy", 0))
        items = [self._item(*_key(subject)) for subject in subjects]
        shas = Counter(str((item.properties or {}).get("geometry_source_sha256") or _object_token(item))
                       for item in items)
        from_sha = shas.most_common(1)[0][0] if shas else ""
        size = (target["size"][0], target["size"][1])
        plan = plan_markup_transfer(
            canvas, source_token="", from_frame_ref=from_ref, from_source_sha256=from_sha,
            subjects=subjects, mapper=OffsetMap(dx, dy, size),
            target_frame_ref=target["frame_ref"], provenance_key=FRAME_TRANSFER_PROPERTY,
            provenance={"operation": operation, "dx": dx, "dy": dy})
        try:
            decision = MarkupTransferDecision(
                partial=Resolution(arguments.get("partial", "keep")),
                outside=Resolution(arguments.get("outside", "keep")),
                min_visible_percent=int(arguments.get("min_visible_percent", 10)))
        except ValueError as exc:
            raise ElementCommandError("invalid_arguments", str(exc)) from exc

        rows, moving, deleting, staying, undecided, finals = [], [], [], [], [], {}
        for item in plan.items:
            placement = item.placement_for(decision)
            resolution = decision.resolution_for(placement)
            final = resolve(item.mapped, size, placement, resolution or Resolution.KEEP)
            if placement is Placement.INSIDE:
                action = "move"
            elif final is not None:
                action = resolution.value
            elif resolution is Resolution.DELETE:
                action = "delete"
            else:
                action = "keep"
            key = _key(item.subject)
            current = self._item(*key)
            before = None if item.point_only else _bbox(_item_geometry(key[0], current))
            if final is not None:
                finals[key] = final
            row = {"object_kind": key[0], "id": key[1], "name": item.name, "action": action,
                   "placement": placement.value, "visible_percent": round(item.visible * 100, 1),
                   "bounds_before": before,
                   "bounds_after": _bbox(final) if final is not None else _bbox(item.mapped)}
            rows.append(row)
            if placement is not Placement.INSIDE and (
                    "partial" if placement is Placement.PARTIAL else "outside") not in arguments:
                undecided.append(row)
            (moving if action in {"move", "clip", "fit"} else
             deleting if action == "delete" else staying).append(key)
        if undecided:
            raise MarkupTransferError(
                "transfer_out_of_bounds",
                "Some objects do not fit the target frame. Choose partial/outside or another offset.",
                {"target_size": target["size"], "objects": undecided[:PREVIEW_ROWS],
                 "count": len(undecided)})
        if not moving and not deleting:
            raise MarkupTransferError(
                "no_change", "Nothing would move to the target frame.",
                {"excluded": self._excluded_rows(plan)})

        consequences = self._consequences(
            plan, moving=moving, deleting=deleting, from_key=from_key, from_ref=from_ref,
            target=target, elsewhere=elsewhere, finals=finals)
        if consequences["hierarchy_splits"] and not arguments.get("allow_family_split", False):
            raise MarkupTransferError(
                "transfer_splits_family",
                "The move would leave a parent and its child on different frames. Move the whole "
                "family, or pass allow_family_split to accept it.",
                {"hierarchy_splits": consequences["hierarchy_splits"],
                 "count": consequences["hierarchy_split_count"]})

        counts = Counter(row["action"] for row in rows)
        from_indices, from_clips = self._placements(from_ref)
        geometries = (_item_geometry(subject.kind.value, item) for subject, item in zip(subjects, items))
        sizes = Counter(tuple(geometry.source_size) for geometry in geometries
                        if geometry is not None and geometry.source_size)
        preview = {
            "operation": operation, "units": "source_image_pixels",
            "from": {"frame_ref": from_ref or None, "frame_indices": from_indices,
                     "clip_ids": from_clips,
                     "size": list(sizes.most_common(1)[0][0]) if sizes else None},
            "to": {"frame_ref": target["frame_ref"], "frame_index": target["frame_index"],
                   "clip_ids": target["clip_ids"], "size": target["size"],
                   # Markup the target frame already holds: the moved objects join it.
                   "existing_objects": sum(len(ids) for ids in self._remaining(
                       target["frame_ref"], exclude=()).values())},
            "offset": {"dx": dx, "dy": dy},
            "decision": {"partial": decision.partial.value, "outside": decision.outside.value,
                         "min_visible_percent": decision.min_visible_percent},
            "counts": {**{name: counts.get(name, 0) for name in ("move", "clip", "fit", "keep", "delete")},
                       "excluded": len(plan.excluded),
                       "elements": sum(key[0] == "element" for key in moving),
                       "features": sum(key[0] == "feature" for key in moving)},
            "count": len(moving),
            "objects": rows[:PREVIEW_OBJECTS], "objects_truncated": len(rows) > PREVIEW_OBJECTS,
            "excluded": self._excluded_rows(plan),
            "consequences": consequences,
            "undo_available": True, "requires_confirmation": True,
        }
        identities = tuple((*_key(subject), self._item(*_key(subject))) for subject in subjects)
        return _Draft(plan, decision, identities, preview, tuple(moving), tuple(deleting), from_key)

    @staticmethod
    def _excluded_rows(plan: MarkupTransferPlan) -> list[dict]:
        return [{"object_kind": item.subject.kind.value, "id": item.subject.id,
                 "name": item.name, "reason": item.reason}
                for item in plan.excluded[:PREVIEW_ROWS]]

    # -- consequences ------------------------------------------------------------------

    def _consequences(self, plan, *, moving, deleting, from_key, from_ref, target, elsewhere, finals) -> dict:
        elements, features = self._stores()
        moving_set, deleting_set = set(moving), set(deleting)
        gone = moving_set | deleting_set

        def on_source(kind, identity) -> bool:
            item = self._item(kind, identity)
            return item is not None and _frame_key(item) == from_key

        splits = []
        for key, element in elements.items():
            parent = str(element.parent_id or "")
            child = ("element", str(key))
            if not parent or child in deleting_set or ("element", parent) in deleting_set:
                continue
            if not on_source(*child) or not on_source("element", parent):
                continue
            if (child in moving_set) != (("element", parent) in moving_set):
                splits.append({"relation": "hierarchy", "parent_id": parent, "child_id": child[1],
                               "moves": "child" if child in moving_set else "parent"})
        for key, feature in features.items():
            owner = str(feature.owner_element_id or "")
            child = ("feature", str(key))
            if not owner or child in deleting_set or ("element", owner) in deleting_set:
                continue
            if not on_source(*child) or not on_source("element", owner):
                continue
            if (child in moving_set) != (("element", owner) in moving_set):
                splits.append({"relation": "feature_owner", "parent_id": owner, "child_id": child[1],
                               "moves": "child" if child in moving_set else "parent"})

        cross = []
        for edge_id, edge in self.canvas.edges_map.items():
            if getattr(edge.edge_type, "value", edge.edge_type) == "hierarchy":
                continue
            ends = [(edge.source.kind.value, edge.source.id), (edge.target.kind.value, edge.target.id)]
            if ends[0] in deleting_set or ends[1] in deleting_set:
                continue
            if (ends[0] in moving_set) == (ends[1] in moving_set):
                continue
            other = ends[1] if ends[0] in moving_set else ends[0]
            if on_source(*other):
                cross.append({"edge_id": str(edge_id), "edge_type": getattr(edge.edge_type, "value", str(edge.edge_type)),
                              "stays": {"object_kind": other[0], "id": other[1]}})

        bound = [key for key in moving
                 if key[0] == "element" and BINDING_KEY in (elements[key[1]].properties or {})]
        bindings = [self._binding_row(elements[key[1]], finals.get(key), check=index < REFERENCE_CHECKS)
                    for index, key in enumerate(bound)]
        stale_assets = sorted(identity for kind, identity in moving
                              if kind == "feature" and getattr(features[identity], "asset_meta", None))
        remaining = self._remaining(from_key, exclude=gone)
        remaining_count = len(remaining["element_ids"]) + len(remaining["feature_ids"])
        from_indices, from_clips = self._placements(from_ref)
        notes = []
        if bindings:
            notes.append(
                "CV bindings keep their operation, parameters and reference images. A reference "
                "image was cut from the previous image and is not cut again: run the binding on "
                "the new frame, or set a new one with cv.set_reference_image.")
        if stale_assets:
            notes.append("Feature crops and masks show the previous image; the next Save cuts them "
                         "from the new frame.")
        if remaining_count:
            notes.append("The source frame keeps markup, so capture.remove_clips still refuses it.")
        elif set(from_clips) & set(target["clip_ids"]):
            notes.append("The source frame holds no markup now. It shares a clip with the target "
                         "frame, and capture.remove_clips removes whole clips only.")
        elif from_clips:
            notes.append("The source frame is released: capture.remove_clips accepts its clip when "
                         "no Capture records remain on it.")
        return {
            "ids_preserved": True,
            "hierarchy_splits": splits[:PREVIEW_ROWS], "hierarchy_split_count": len(splits),
            "relations_becoming_cross_frame": cross[:PREVIEW_ROWS],
            "relations_becoming_cross_frame_count": len(cross),
            "descendants_on_other_frames": sorted(elsewhere)[:PREVIEW_ROWS],
            "cv_bindings": bindings[:PREVIEW_OBJECTS], "cv_binding_count": len(bindings),
            "feature_assets_stale": stale_assets[:PREVIEW_ROWS],
            "clip_groups_to_review": self._clip_groups(moving_set, from_clips, target["clip_ids"]),
            "source_frame": {
                "frame_ref": from_ref or None, "frame_indices": from_indices, "clip_ids": from_clips,
                "remaining_element_ids": remaining["element_ids"][:PREVIEW_OBJECTS],
                "remaining_feature_ids": remaining["feature_ids"][:PREVIEW_OBJECTS],
                "remaining_count": remaining_count, "released": remaining_count == 0,
            },
            "temporal_tracks_on_source_frame": self._temporal_tracks(from_ref),
            "notes": notes,
        }

    def _binding_row(self, element, final, *, check: bool) -> dict:
        properties = deepcopy(element.properties or {})
        binding = properties.get(BINDING_KEY)
        outcome = rebind_cv_binding(
            properties,
            old_sha256=str(properties.get("geometry_source_sha256") or _object_token(element)),
            old_ref=str(properties.get("geometry_source_ref") or ""),
            old_frame_ref=_frame_ref(element),
            new_sha256=str(self.canvas.image_source.context.source_image_sha256 or ""),
            new_ref=str(self.canvas.image_source.source_ref
                        or self.canvas.image_source.context.source_image_ref or ""))
        known = isinstance(binding, dict)
        references = _reference_uris(binding) if known else []
        return {"element_id": str(element.id), "name": str(element.name or ""),
                "mode": str(binding.get("mode") or "") if known else "",
                "full_image": bool(binding.get("full_image")) if known else False,
                "binding": outcome, "result": "stale" if outcome == CV_INTENT_REBOUND else "unchanged",
                "reference_policy": "kept",
                "reference_images": [
                    self._reference_fit(uri, final) if check and final is not None
                    else {"reference": uri, "checked": False, "reason": "not_checked"}
                    for uri in references]}

    def _reference_fit(self, uri: str, final) -> dict:
        """Compare a kept reference image with the new pixels under the object.

        Only a reference of the object's own size is compared, pixel to pixel;
        a reference cut from a part of the object, or searched over the whole
        image at several scales, is reported as not checked.
        """
        row = {"reference": uri, "checked": False}
        try:
            import numpy as np
            from PySide6.QtGui import QImage
            from screen_selector.cv.reference_assets import (
                MAX_BYTES, artifact_ref, store_for_canvas, validate_reference_bytes,
            )
            from screen_selector.selector.application.qimage_array import qimage_rgba_view

            data = store_for_canvas(self.canvas).read_bytes(artifact_ref(uri), max_bytes=MAX_BYTES)
            validate_reference_bytes(uri, data)
            reference = QImage.fromData(data, "PNG")
            if reference.isNull():
                raise ValueError("cv.reference_decode_failed")
            bounds = final.bounds
            x, y = int(bounds.left), int(bounds.top)
            width, height = int(round(bounds.width)), int(round(bounds.height))
            row["reference_size"] = [int(reference.width()), int(reference.height())]
            if (reference.width(), reference.height()) != (width, height):
                return {**row, "reason": "size_differs_from_object", "object_size": [width, height]}
            crop = self.canvas.image_source.image.copy(x, y, width, height)

            def rgb(image):
                # The view borrows the image memory: copy while it is alive.
                converted = image.convertToFormat(QImage.Format.Format_RGBA8888)
                return qimage_rgba_view(converted)[..., :3].astype(np.float64)

            pixels = [rgb(reference), rgb(crop)]
            equal = bool(np.array_equal(pixels[0], pixels[1]))
            centered = [value.mean(axis=2) - value.mean() for value in pixels]
            scale = float(np.sqrt((centered[0] ** 2).sum() * (centered[1] ** 2).sum()))
            similarity = float((centered[0] * centered[1]).sum() / scale) if scale > 0 else float(equal)
            return {**row, "checked": True, "pixels_equal": equal, "similarity": round(similarity, 4)}
        except Exception as exc:  # the report is advisory; the move does not depend on it
            return {**row, "reason": str(exc)[:160] or type(exc).__name__}

    def _clip_groups(self, moving_set, from_clips, target_clips) -> list[dict]:
        manager = capture_manager(self.canvas)
        getter = getattr(manager, "get_clip_groups", None)
        if not callable(getter) or not from_clips:
            return []
        elements = self.canvas.elements_cache
        branches = set()
        for kind, identity in moving_set:
            if kind != "element":
                continue
            current, seen = identity, set()
            while current and current not in seen and current in elements:
                seen.add(current)
                branches.add(current)
                current = str(elements[current].parent_id or "")
        rows = []
        try:
            groups = list(getter())
        except (AttributeError, TypeError, ValueError):
            return []
        for group in groups:
            members = set(group.get("member_clip_ids") or ())
            if str(group.get("branch_element_id") or "") not in branches:
                continue
            if members & set(from_clips) and not members & set(target_clips):
                rows.append({"group_id": str(group.get("group_id") or ""),
                             "branch_element_id": str(group.get("branch_element_id") or ""),
                             "has_source_clip": True, "has_target_clip": False})
        return rows[:PREVIEW_ROWS]

    def _temporal_tracks(self, from_ref: str) -> int | None:
        """Temporal tracks observed on the source frame; they are not moved."""
        ref = parse_source_frame_ref(from_ref)
        path = str(getattr(self.canvas, "current_project_file_path", "") or "")
        if ref is None or not path:
            return None
        try:
            from screen_selector.selector.application.temporal_markup_service import (
                TemporalMarkupService,
            )
            tracks = TemporalMarkupService(path).snapshot().tracks
        except Exception:  # a sidecar that cannot be read is reported as unknown
            logger.info("Temporal markup was not read for a transfer plan", exc_info=True)
            return None
        return sum(
            any(observation.source_frame_ref.asset_id == ref.asset_id
                and observation.source_frame_ref.asset_revision_id == ref.asset_revision_id
                and observation.source_frame_ref.source_frame_ordinal == ref.source_frame_ordinal
                for observation in track.observations)
            for track in tracks)
