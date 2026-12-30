"""Bound element queries and reviewed bulk commands for application front doors.

No LLM, speech, widgets or transport lives here. Call on the Selector owner thread.
Query references address the complete result, even when its display is paginated.
"""

from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from contextlib import contextmanager
from dataclasses import dataclass, replace
import hashlib
import json
import logging
import math
from typing import Any, Mapping
import uuid
import weakref

from jsonschema import Draft202012Validator, ValidationError

from screen_selector.selector.application.authoring.availability import canvas_source_affinity
from screen_selector.selector.domain.models import ElementType
from screen_selector.selector.domain.selection_subject import SelectionSubject, SelectionSubjectKind
from .canvas_object_inventory import (
    ElementCommandError, INSPECT_OBJECTS_SCHEMA, capture_manager, object_facts, object_page,
    resolve_object, resolve_objects,
)
from screen_selector.selector.persistence.serializers import (
    screen_element_data, image_primitive_feature_to_dict, edge_data,
)
from screph_process.messages import QT_TRANSLATE_NOOP

logger = logging.getLogger(__name__)

ANNOTATION_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["subject_id", "text", "expected_revision"],
    "properties": {
        "subject_id": {"type": "string", "minLength": 1, "maxLength": 160},
        "text": {"type": "string", "maxLength": 32000},
        "expected_revision": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
    },
}


METRICS = ("width", "height", "diagonal", "area", "x1", "y1", "x2", "y2")
QUERY_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "conditions": {
            "type": "array", "maxItems": 16,
            "items": {
                "type": "object", "additionalProperties": False,
                "properties": {
                    "metric": {"enum": list(METRICS)},
                    "operator": {"enum": ["lt", "lte", "eq", "gte", "gt"]},
                    "value": {"type": "number"},
                },
                "required": ["metric", "operator", "value"],
            },
        },
        "element_ids": {"type": "array", "minItems": 1, "maxItems": 5000,
                        "uniqueItems": True, "items": {"type": "string", "minLength": 1}},
        "element_type": {"enum": [item.value for item in ElementType]},
        "name_contains": {"type": "string", "minLength": 1, "maxLength": 160},
        "visible": {"type": "boolean"},
        "locked": {"type": "boolean"},
        "selected_only": {"type": "boolean"},
    },
}


# Revisions shared by the readers of one ``unchanged_canvas`` scope, by Canvas.
_SHARED_REVISIONS: dict[int, "_Revision"] | None = None
# Inside ``read_only_turn`` a turn check compares the project's identity only.
_READ_ONLY_TURN = False
# The revision part that restates every object; the others identify the project.
_OBJECTS_PART = "objects"
# Per Canvas: (kind, ID) -> (saved fields, digest) of the last restatement.
_OBJECT_DIGESTS: "weakref.WeakKeyDictionary[object, dict]" = weakref.WeakKeyDictionary()


@contextmanager
def unchanged_canvas():
    """Hash the Canvas once while the caller only reads it.

    The revision restates the whole project, so it costs the project size. A
    turn asks every adapter for the same revision back to back; inside this
    scope they share one. The caller guarantees it changes nothing in between.
    """
    global _SHARED_REVISIONS
    outermost = _SHARED_REVISIONS is None
    if outermost:
        _SHARED_REVISIONS = {}
    try:
        yield
    finally:
        if outermost:
            _SHARED_REVISIONS = None


@contextmanager
def read_only_turn():
    """Turn checks of a call that changes nothing compare the project identity.

    The identity is the history position, project path, source frame, hidden
    and locked objects and markup catalog: everything but the restatement of
    every object, which costs the project size on the GUI thread. A history
    step, an undo or another frame still stops the turn. Every preparation and
    application, and every revision a read hands out, still compares the whole
    content, so a change made outside the history is refused before it is
    overwritten.
    """
    global _READ_ONLY_TURN
    outermost = not _READ_ONLY_TURN
    _READ_ONLY_TURN = True
    try:
        yield
    finally:
        if outermost:
            _READ_ONLY_TURN = False


def _part_digests(payload: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    # Each part is serialized once; the digests combine the part digests.
    return tuple((key, hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                 allow_nan=False, separators=(",", ":")).encode()).hexdigest())
                 for key, value in sorted(payload.items()))


def _objects_digest(canvas, maps) -> str:
    """Digest of every object's saved fields, reusing unchanged objects' digests.

    Restating a large project costs most in JSON and hashing. An object whose
    fields equal those of the previous restatement of this Canvas keeps its
    digest; any changed field gives it a new one. The fields are kept as a deep
    copy: they hold the object's own lists and dicts, which change in place.
    """
    previous = _OBJECT_DIGESTS.get(canvas) or {}
    current = {}
    lines = []
    for kind, (items, serialize) in enumerate(maps):
        for identity in sorted(items):
            fields = serialize(items[identity])
            key = (kind, identity)
            known = previous.get(key)
            if known is None or known[0] != fields:
                known = (deepcopy(fields), hashlib.sha256(json.dumps(
                    fields, sort_keys=True, ensure_ascii=False, allow_nan=False,
                    separators=(",", ":")).encode()).hexdigest())
            current[key] = known
            lines.append(json.dumps([kind, identity, known[1]]))
    _OBJECT_DIGESTS[canvas] = current
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def _state_digest(parts) -> str:
    return hashlib.sha256("\n".join(f"{key}:{value}" for key, value in parts).encode()).hexdigest()


@dataclass(frozen=True)
class _Revision:
    digest: str
    owners: tuple[weakref.ReferenceType, ...]
    source_revision: int
    shown_frame: str  # whose pixels are on Canvas; the project is the same whatever the person looks at
    state_parts: tuple[tuple[str, str], ...]

    def matches(self, other: "_Revision") -> bool:
        return self.digest == other.digest and self.same_owners(other)

    def same_owners(self, other: "_Revision") -> bool:
        return len(self.owners) == len(other.owners) and all(
            left() is not None and left() is right()
            for left, right in zip(self.owners, other.owners)
        )


@dataclass(frozen=True)
class _Query:
    ids: tuple[str, ...]
    revision: _Revision
    rows: tuple[dict[str, Any], ...]
    filters: dict[str, Any]


@dataclass(frozen=True)
class _Prepared:
    query_ref: str
    query: _Query
    operation: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class SourceFrameTransition:
    """Opaque, single-use permission for one Capture preview publication."""

    token: str
    owner: weakref.ReferenceType


@dataclass(frozen=True)
class _SourceFrameTarget:
    revision: _Revision
    manager: weakref.ReferenceType
    generation: int
    preview: dict[str, Any]


class ElementCommandService:
    """Selector-owned query/preview/apply port with bounded, single-use plans."""

    MAX_RESULTS = 5000
    MAX_PROJECT_OBJECTS = 20000
    DISPLAY_LIMIT = 50
    CACHE_LIMIT = 32

    def __init__(self, canvas: object) -> None:
        self.canvas = canvas
        self._queries: OrderedDict[str, _Query] = OrderedDict()
        self._prepared: OrderedDict[str, _Prepared] = OrderedDict()
        self._applying = False
        self._source_transitions: OrderedDict[str, _SourceFrameTarget] = OrderedDict()

    def query(self, filters: Mapping[str, Any]) -> dict[str, Any]:
        filters = deepcopy(dict(filters))
        _validate(filters, QUERY_SCHEMA)
        # Validate the project before returning even an empty search result.
        revision = self._revision(())
        elements = self.canvas.elements_cache
        requested = None
        if "element_ids" in filters:
            requested = set(resolve_objects(self.canvas, "element", filters["element_ids"]))
            filters["element_ids"] = sorted(requested)
        selected = {subject.id for subject in self.canvas.selection_set
                    if subject.kind == SelectionSubjectKind.ELEMENT}
        active = self.canvas.selection_subject
        if not selected and active.kind == SelectionSubjectKind.ELEMENT:
            selected.add(active.id)
        rows = []
        for identity in sorted(elements):
            if requested is not None and identity not in requested:
                continue
            row = self._row(elements[identity])
            if not _matches(row, filters, selected):
                continue
            rows.append(row)
            if len(rows) > self.MAX_RESULTS:
                raise ElementCommandError(
                    "query_too_large", "More than 5000 elements match. Refine the query; no partial set was prepared.")
        ids = tuple(row["id"] for row in rows)
        # Keep object identity as well as revision: ID reuse cannot redirect apply.
        revision = replace(revision, owners=revision.owners + tuple(weakref.ref(elements[i]) for i in ids))
        token = uuid.uuid4().hex
        self._remember(self._queries, token, _Query(ids, revision, tuple(rows), filters))
        return {
            "query_ref": token, "total_count": len(rows), "displayed_count": min(len(rows), self.DISPLAY_LIMIT),
            "truncated": len(rows) > self.DISPLAY_LIMIT, "units": "source_image_pixels",
            "next_offset": self.DISPLAY_LIMIT if len(rows) > self.DISPLAY_LIMIT else None,
            "elements": self._shown(rows[:self.DISPLAY_LIMIT]),
            "statistics": {metric: {"min": min(row[metric] for row in rows),
                                    "max": max(row[metric] for row in rows)}
                           for metric in ("width", "height", "diagonal", "area")} if rows else {},
        }

    def read_query_page(self, query_ref: str, offset: int = 0) -> dict[str, Any]:
        if type(offset) is not int or offset < 0:
            raise ElementCommandError("invalid_arguments", "Page offset must be a non-negative integer.")
        query = self._queries.get(query_ref)
        if query is None:
            raise ElementCommandError("query_expired", "Run the element search again.")
        self._check_revision(query)
        end = min(offset + self.DISPLAY_LIMIT, len(query.rows))
        rows = self._shown(query.rows[offset:end])
        return {
            "query_ref": query_ref, "total_count": len(query.rows), "offset": offset,
            "displayed_count": len(rows), "elements": rows, "units": "source_image_pixels",
            "next_offset": end if end < len(query.rows) else None,
            "truncated": end < len(query.rows),
        }

    def inspect_objects(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        arguments = dict(arguments)
        _validate(arguments, INSPECT_OBJECTS_SCHEMA)
        offset = arguments.get("offset", 0)
        expected = arguments.get("expected_revision")
        if offset and not expected:
            raise ElementCommandError("invalid_arguments", "Further pages require the first page's revision.")
        revision = self._revision(())
        if expected is not None and expected != revision.digest:
            raise ElementCommandError("stale_query", "The project changed since the first page. Inspect again.")
        return object_page(self.canvas, object_kind=arguments.get("object_kind", "all"),
                           offset=offset, limit=self.DISPLAY_LIMIT, revision=revision.digest)

    def prepare(self, query_ref: str, operation: str, arguments: Mapping[str, Any]) -> tuple[str, dict]:
        query = self._queries.get(query_ref)
        if query is None:
            raise ElementCommandError("query_expired", "Run the element search again.")
        self._check_revision(query)
        arguments = deepcopy(dict(arguments))
        self._validate_operation(query, operation, arguments)
        preview = {
            "operation": operation, "element_ids": list(query.ids), "count": len(query.ids),
            "arguments": arguments, "elements": deepcopy(list(query.rows[:self.DISPLAY_LIMIT])),
            "display_truncated": len(query.ids) > self.DISPLAY_LIMIT,
            "filters": deepcopy(query.filters),
            "undo_available": operation != "select", "requires_confirmation": True,
        }
        if operation == "delete":
            preview["effects"] = "Delete only these elements, detach surviving children, remove owned resources and incident relations."
        elif operation == "grid":
            preview["cells"] = _grid_cells(self.canvas.elements_cache[query.ids[0]], arguments)
        token = uuid.uuid4().hex
        self._remember(self._prepared, token, _Prepared(query_ref, query, operation, arguments))
        return token, deepcopy(preview)

    def prepare_annotation(self, arguments: Mapping[str, Any]) -> tuple[str, dict]:
        arguments = self._annotation(arguments)
        query = self.query({"element_ids": [arguments["subject_id"]]})
        token, preview = self.prepare(query["query_ref"], "annotation", arguments)
        preview.update(subject_id=arguments["subject_id"],
                       previous_text=self.canvas.elements_cache[arguments["subject_id"]].description_human,
                       text=arguments["text"])
        return token, preview

    def apply_annotation(self, token: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        plan = self._prepared.get(token)
        if plan is None:
            raise ElementCommandError("preview_expired", "Create a new annotation preview before applying.")
        return self.apply(token, plan.query_ref, "annotation", self._annotation(arguments))

    def _annotation(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        arguments = dict(arguments)
        _validate(arguments, ANNOTATION_SCHEMA)
        return {**arguments, "subject_id": resolve_object(self.canvas, "element", arguments["subject_id"])}

    def apply(self, token: str, query_ref: str, operation: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        if self._applying:
            raise ElementCommandError("busy", "An element command is already applying.")
        plan = self._prepared.pop(token, None)
        if plan is None:
            raise ElementCommandError("preview_expired", "Create a new preview before applying.")
        if plan.query_ref != query_ref or plan.operation != operation or plan.arguments != dict(arguments):
            raise ElementCommandError("preview_mismatch", "The action differs from its reviewed preview.")
        self._check_revision(plan.query)
        self._validate_operation(plan.query, operation, plan.arguments)
        self._applying = True
        try:
            ids = plan.query.ids
            subjects = tuple(SelectionSubject.element(i) for i in ids)
            canvas = self.canvas
            if operation == "delete":
                if not canvas.delete_subjects(subjects):
                    raise ElementCommandError("owner_rejected", "Selector rejected the complete deletion set.")
            elif operation == "select":
                canvas.set_selection_set(subjects=subjects, anchor=subjects[0], reason="agent_command")
            elif operation == "visibility":
                canvas.set_element_visibility(ids, plan.arguments["visible"])
                if any((identity not in canvas.hidden_element_ids) != plan.arguments["visible"] for identity in ids):
                    raise ElementCommandError("owner_rejected", "Selector did not apply the requested visibility.")
            elif operation == "lock":
                canvas.set_objects_locked(SelectionSubjectKind.ELEMENT, ids, plan.arguments["locked"])
                if any(((SelectionSubjectKind.ELEMENT, identity) in canvas.locked_canvas_objects) != plan.arguments["locked"] for identity in ids):
                    raise ElementCommandError("owner_rejected", "Selector did not apply the requested locks.")
            elif operation == "rename":
                gateway = canvas._project_mutation_gateway()

                def rename() -> None:
                    for identity in ids:
                        element = canvas.elements_cache[identity]
                        element.name = _new_name(element.name, plan.arguments)
                        graph = canvas.graph_manager.graph
                        graph.nodes[identity]["label"] = element.name
                    canvas.elements_changed_signal.emit()
                    canvas.update_view()
                    canvas.data_manager.trigger_auto_save()

                gateway.run(rename, label=QT_TRANSLATE_NOOP(
                    "HistoryEntry",
                    "Переименовать элементы",
                ))
            elif operation == "annotation":
                def annotate() -> None:
                    canvas.elements_cache[ids[0]].description_human = plan.arguments["text"]
                    canvas.elements_changed_signal.emit()
                    canvas.update_view()
                    canvas.data_manager.trigger_auto_save()

                canvas._project_mutation_gateway().run(annotate, label=QT_TRANSLATE_NOOP(
                    "HistoryEntry",
                    "Изменить аннотацию элемента",
                ))
                return {"operation": operation, "subject_id": ids[0],
                        "text": canvas.elements_cache[ids[0]].description_human,
                        "revision": self._revision(()).digest, "undo_available": True}
            elif operation == "area":
                area = canvas.create_structural_area_from_subjects(subjects, padding=plan.arguments["padding"])
                if area is None:
                    raise ElementCommandError("owner_rejected", "Selector rejected selection area creation.")
                return {"operation": operation, "created_ids": [area.id], "member_ids": list(ids), "undo_available": True}
            elif operation == "grid":
                from screen_selector.selector.domain.models import Edge

                target = canvas.elements_cache[ids[0]]
                created = []
                def split():
                    for cell in _grid_cells(target, plan.arguments):
                        area = canvas.selection_area_service.create_area_from_bbox(
                            cell, name_prefix=f"{target.name or 'Region'}_part",
                            coordinate_space=target.geometry_v1.coordinate_space,
                            source_revision=target.geometry_v1.source_revision,
                            reason="agent_grid",
                        )
                        edge = canvas._relation_service().establish_hierarchy(target.id, area.id, description="Agent grid")
                        if not isinstance(edge, Edge):
                            raise ElementCommandError("hierarchy_failed", "Failed to attach a grid cell to its parent.")
                        created.append(area.id)
                canvas._project_mutation_gateway().run(split, label=QT_TRANSLATE_NOOP(
                    "HistoryEntry",
                    "Разделить область на сетку",
                ))
                canvas.elements_changed_signal.emit()
                canvas.edges_changed_signal.emit()
                canvas.update_view()
                canvas.data_manager.trigger_auto_save()
                return {"operation": operation, "created_ids": created, "parent_id": target.id, "undo_available": True}
            return {"operation": operation, "element_ids": list(ids), "count": len(ids),
                    "undo_available": operation != "select"}
        finally:
            self._applying = False

    def discard(self, token: str) -> None:
        self._prepared.pop(token, None)

    def preview_after_first_save(self, token: str, revision: _Revision, path: str) -> _Revision:
        """Move just this plan, never the reusable search or other previews."""
        plan = self._prepared.get(token)
        if plan is None:
            raise ElementCommandError("preview_expired", "Create a new preview before applying.")
        previous = plan.query.revision
        current = self._revision(plan.query.ids)
        unsaved = dict(current.state_parts)
        unsaved.update(_part_digests({"project_path": ""}))
        # A query adds the matched objects to the turn's Canvas and history owners.
        if (not path or str(self.canvas.current_project_file_path or "") != path
                or not revision.matches(replace(previous, owners=previous.owners[:2]))
                or not previous.same_owners(current) or dict(previous.state_parts) != unsaved):
            raise ElementCommandError("turn_stale", "The project changed beyond its first save.")
        self._prepared[token] = replace(plan, query=replace(plan.query, revision=current))
        return replace(current, owners=current.owners[:2])

    def capture_turn_revision(self) -> _Revision:
        return self._revision(())

    def require_turn_revision(self, revision: _Revision) -> None:
        shared = _SHARED_REVISIONS
        if _READ_ONLY_TURN and not (shared is not None and id(self.canvas) in shared):
            self._require_turn_identity(revision)
            return
        current = self._revision(())
        if not revision.matches(current):
            previous_parts = dict(revision.state_parts)
            changed = [key for key, value in current.state_parts if previous_parts.get(key) != value]
            logger.info("selector.command.turn_stale changed_fields=%s", changed)
            raise ElementCommandError("turn_stale", "The project changed while the agent was working. Start a new task.")

    def require_turn_frame(self, revision: _Revision) -> None:
        """For what works on the pixels of the shown frame. The person may leave it and come back."""
        if revision.shown_frame != self._shown_frame():
            raise ElementCommandError("frame_changed", "Another frame is shown on Canvas now.")

    def _shown_frame(self) -> str:
        canvas = self.canvas
        pixels = str(getattr(getattr(canvas, "image_context", None), "source_image_sha256", "") or "")
        return pixels or f"{canvas.geometry_source_revision_token()}@{canvas.source_revision}"

    def require_turn_project(self, revision: _Revision) -> None:
        """The turn check of a read which needs neither the markup nor the shown frame: the same project is open."""
        history = self.canvas.main_window_logic.project_undo_service
        generation, = _part_digests({"generation": history.project_generation})
        if generation not in revision.state_parts or any(
                owner() is not current for owner, current in zip(revision.owners, (self.canvas, history))):
            raise ElementCommandError("turn_stale", "Another project was opened while the agent was working. Start a new task.")

    def _require_turn_identity(self, revision: _Revision) -> None:
        """The turn check of ``read_only_turn``: identity parts and owners."""
        history = self.canvas.main_window_logic.project_undo_service
        previous_parts = dict(revision.state_parts)
        changed = [key for key, value in _part_digests(self._identity_payload(history))
                   if previous_parts.get(key) != value]
        owners = revision.owners[:2]
        moved = any(owner() is not current for owner, current in zip(owners, (self.canvas, history)))
        if changed or moved:
            logger.info("selector.command.turn_stale changed_fields=%s owners_changed=%s",
                        changed, moved)
            raise ElementCommandError("turn_stale", "The project changed while the agent was working. Start a new task.")

    def prepare_source_frame_transition(self, revision: _Revision, *, frame_index: int,
                                        timeline_id: str, timeline_revision: int) -> SourceFrameTransition:
        """Bind an applied navigation receipt to Capture's exact frame mapping.

        This is an owner port, never a model tool. It does not rewrite any
        delivered image, selection, CV receipt or persisted source provenance.
        """
        current = self._revision(())
        if not revision.matches(current):
            raise ElementCommandError("turn_stale", "The project markup changed during frame navigation.")
        manager = self._capture_manager()
        if (type(frame_index) is not int or frame_index < 0
                or manager.timeline_id != timeline_id or manager.timeline_revision != timeline_revision
                or manager.current_frame != frame_index):
            raise ElementCommandError("turn_stale", "The Capture timeline changed during frame navigation.")
        placement = manager.timeline_mapping_service().resolve_placement(frame_index)
        ref = placement.source_frame_ref
        source_ref = f"{ref.asset_id}@{ref.asset_revision_id}"
        preview = {"timeline_id": timeline_id, "timeline_revision": timeline_revision,
                   "frame_index": frame_index, "source_ref": source_ref,
                   "frame_ref": f"{source_ref}:{'' if ref.source_frame_ordinal is None else int(ref.source_frame_ordinal)}"}
        token = uuid.uuid4().hex
        self._remember(self._source_transitions, token, _SourceFrameTarget(
            revision, weakref.ref(manager), manager.external_source_generation, preview))
        return SourceFrameTransition(token, weakref.ref(self))

    def prepare_pending_source_frame_transition(self, revision: _Revision, *, timeline_id: str,
                                                timeline_revision: int) -> SourceFrameTransition | None:
        """Bind an applied timeline edit to the frame Capture is still publishing on Canvas.

        An edit of the timeline (clips added, removed, reordered) commits
        synchronously and may leave another frame under the playhead; its pixels
        reach Canvas later. Returns None when no publication is pending: the
        edit left the shown frame as it is. Owner port, never a model tool.
        """
        bridge = getattr(self.canvas.main_window_logic, "capture_bridge", None)
        pending = getattr(bridge, "pending_frame_publication", None)
        frame_index = pending() if callable(pending) else None
        if frame_index is None:
            return None
        return self.prepare_source_frame_transition(
            revision, frame_index=frame_index, timeline_id=timeline_id, timeline_revision=timeline_revision)

    def discard_source_frame_transition(self, transition: SourceFrameTransition) -> None:
        if transition.owner() is self:
            self._source_transitions.pop(transition.token, None)

    def consume_source_frame_transition(self, transition: SourceFrameTransition) -> _Revision | None:
        """Return the exact new revision, or None while the old preview is shown."""
        target = self._source_transitions.get(transition.token) if transition.owner() is self else None
        if target is None:
            raise ElementCommandError("turn_stale", "The frame transition is expired or already consumed.")
        try:
            current = self._revision(())
            manager = self._capture_manager()
            if (not target.revision.matches(current) or manager is not target.manager()
                    or manager.external_source_generation != target.generation
                    or manager.timeline_id != target.preview["timeline_id"]
                    or manager.timeline_revision != target.preview["timeline_revision"]
                    or manager.current_frame != target.preview["frame_index"]
                    or current.source_revision not in {target.revision.source_revision,
                                                       target.revision.source_revision + 1}):
                raise ElementCommandError("turn_stale", "The project or Capture source changed during frame navigation.")
            source = self.canvas.image_source
            displayed = dict(getattr(getattr(source, "context", None), "metadata", {}).get(
                "preview_timeline_context", {}))
            ready = (displayed == target.preview and source is not None
                     and source.source_ref == target.preview["source_ref"]
                     and source.frame_ref == target.preview["frame_ref"])
            if not ready:
                if current.source_revision == target.revision.source_revision:
                    return None
                raise ElementCommandError("turn_stale", "A different source preview was published.")
        except Exception:
            self._source_transitions.pop(transition.token, None)
            raise
        self._source_transitions.pop(transition.token, None)
        return current

    def _capture_manager(self):
        manager = capture_manager(self.canvas)
        if manager is None:
            raise ElementCommandError("turn_stale", "The Capture owner is unavailable.")
        return manager

    def _validate_operation(self, query: _Query, operation: str, arguments: dict) -> None:
        schemas = {
            "delete": {}, "select": {},
            "visibility": {"visible": {"type": "boolean"}},
            "lock": {"locked": {"type": "boolean"}},
            "rename": {"mode": {"enum": ["replace", "prefix", "suffix"]},
                       "text": {"type": "string", "minLength": 1, "maxLength": 160}},
            "annotation": ANNOTATION_SCHEMA["properties"],
            "area": {"padding": {"type": "integer", "minimum": 0, "maximum": 10000}},
            "grid": {"rows": {"type": "integer", "minimum": 1, "maximum": 100},
                     "columns": {"type": "integer", "minimum": 1, "maximum": 100}},
        }
        if operation not in schemas:
            raise ElementCommandError("unsupported_operation", "Unsupported element operation.")
        properties = schemas[operation]
        _validate(arguments, {"type": "object", "additionalProperties": False,
                              "properties": properties, "required": list(properties)})
        if not query.ids:
            raise ElementCommandError("empty_query", "No elements matched; there is nothing to change.")
        if operation != "select" and self.canvas._project_mutation_gateway() is None:
            raise ElementCommandError("history_unavailable", "Project history is unavailable.")
        if operation == "annotation":
            if query.ids != (arguments["subject_id"],):
                raise ElementCommandError("missing_subject", "Choose exactly the annotation's element.")
            if arguments["expected_revision"] != query.revision.digest:
                raise ElementCommandError("stale_query", "Inspect the current project before changing its annotation.")
            if not self.canvas.require_objects_unlocked(
                [(SelectionSubjectKind.ELEMENT, query.ids[0])], operation="annotation"
            ):
                raise ElementCommandError("objects_locked", "Unlock the element before changing its annotation.")
        if operation == "delete":
            plan = self.canvas.subject_delete_plan(tuple(SelectionSubject.element(i) for i in query.ids))
            if not plan.can_apply:
                raise ElementCommandError("delete_blocked", "Deletion is blocked by missing, locked or grouped objects.")
        if operation == "rename":
            if not self.canvas.require_objects_unlocked(
                [(SelectionSubjectKind.ELEMENT, i) for i in query.ids], operation="rename"):
                raise ElementCommandError("objects_locked", "Unlock the elements before renaming them.")
            for identity in query.ids:
                _new_name(self.canvas.elements_cache[identity].name, arguments)
        if operation in {"area", "grid"}:
            if not self.canvas.require_objects_unlocked(
                [(SelectionSubjectKind.ELEMENT, i) for i in query.ids], operation="create_area"):
                raise ElementCommandError("objects_locked", "Unlock the elements before creating areas.")
            if self.canvas.selection_area_service is None:
                raise ElementCommandError("area_owner_unavailable", "Selection Area service is unavailable.")
            # Query uses geometry in the active source; never reinterpret a stale frame.
            for identity in query.ids:
                if canvas_source_affinity(self.canvas, self.canvas.elements_cache[identity]) != "current":
                    raise ElementCommandError("geometry_source_stale", "An element belongs to another source frame.")
        if operation == "grid":
            if len(query.ids) != 1:
                raise ElementCommandError("single_region_required", "Choose exactly one region for a grid.")
            if arguments["rows"] * arguments["columns"] > 100:
                raise ElementCommandError("grid_too_large", "A grid supports at most 100 cells.")
            _grid_cells(self.canvas.elements_cache[query.ids[0]], arguments)

    def _check_revision(self, query: _Query) -> None:
        if not query.revision.matches(self._revision(query.ids)):
            raise ElementCommandError("stale_query", "The project changed since the search. Search and preview again.")

    def _revision(self, ids: tuple[str, ...]) -> _Revision:
        canvas = self.canvas
        shared = _SHARED_REVISIONS
        if shared is not None and not ids and id(canvas) in shared:
            return shared[id(canvas)]
        history = canvas.main_window_logic.project_undo_service
        payload = self._identity_payload(history)
        # The saved fields without the checks of saving: the checks do not
        # change them and cost most of a restatement of a large project.
        maps = ((canvas.elements_cache, screen_element_data),
                (canvas.features_cache, image_primitive_feature_to_dict), (canvas.edges_map, edge_data))
        if sum(len(items) for items, _ in maps) > self.MAX_PROJECT_OBJECTS:
            raise ElementCommandError("project_too_large", "Element command snapshots support at most 20000 objects.")
        if any(i not in canvas.elements_cache for i in ids):
            raise ElementCommandError("stale_query", "Queried elements no longer exist.")
        parts = tuple(sorted(_part_digests(payload) + ((_OBJECTS_PART, _objects_digest(canvas, maps)),)))
        digest = _state_digest(parts)
        revision = _Revision(digest, (weakref.ref(canvas), weakref.ref(history)) +
                             tuple(weakref.ref(canvas.elements_cache[i]) for i in ids),
                             canvas.source_revision, self._shown_frame(), parts)
        if shared is not None and not ids:
            shared[id(canvas)] = revision
        return revision

    def _identity_payload(self, history) -> dict[str, Any]:
        """Every revision part but the restatement of the objects."""
        from screen_selector.cv.markup_types import active_markup_type_catalog_for_owner

        canvas = self.canvas
        source_token = canvas.geometry_source_revision_token()
        if (not source_token or type(canvas.source_revision) is not int or canvas.source_revision < 0
                or type(history.project_generation) is not int or history.project_generation < 0):
            raise ElementCommandError("source_unavailable", "The Selector source identity is unavailable.")
        return {
            "generation": history.project_generation, "entry": history.current_entry_id(),
            "project_path": str(canvas.current_project_file_path or ""),
            "hidden": sorted(canvas.hidden_element_ids),
            "hidden_features": sorted(canvas.hidden_feature_ids),
            "hidden_edges": sorted(canvas.hidden_edge_ids),
            "locked": sorted((kind.value, identity) for kind, identity in canvas.locked_canvas_objects),
            "markup_catalog": active_markup_type_catalog_for_owner(canvas.main_window_logic).to_dict(),
        }

    def _row(self, element: object) -> dict[str, Any]:
        width, height = element.width, element.height
        values = (width, height, element.x1, element.y1, element.x2, element.y2)
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in values) or min(width, height) <= 0:
            raise ElementCommandError("invalid_geometry", "An element has invalid geometry; repair it before querying.")
        return {"id": element.id, "name": element.name, "element_type": element.element_type.value,
                "width": width, "height": height, "diagonal": math.hypot(width, height), "area": width * height,
                "x1": element.x1, "y1": element.y1, "x2": element.x2, "y2": element.y2,
                "visible": element.id not in self.canvas.hidden_element_ids,
                "locked": (SelectionSubjectKind.ELEMENT, element.id) in self.canvas.locked_canvas_objects,
                "parent_id": element.parent_id or ""}

    def _shown(self, rows) -> list[dict[str, Any]]:
        """Rows given out: the searched fields with the key, description and frame."""
        facts = object_facts(self.canvas, [("element", self.canvas.elements_cache[row["id"]]) for row in rows])
        return [{**row, **fact} for row, fact in zip(rows, facts)]

    def _remember(self, cache: OrderedDict, key: str, value: Any) -> None:
        cache[key] = value
        while len(cache) > self.CACHE_LIMIT:
            cache.popitem(last=False)


def _validate(payload: dict, schema: dict) -> None:
    try:
        json.dumps(payload, allow_nan=False)
        Draft202012Validator(schema).validate(payload)
    except (ValueError, TypeError) as exc:
        raise ElementCommandError("invalid_arguments", "Arguments must contain finite JSON values.") from exc
    except ValidationError as exc:
        raise ElementCommandError("invalid_arguments", exc.message) from exc


def _matches(row: dict, filters: dict, selected: set[str]) -> bool:
    for key in ("element_type", "visible", "locked"):
        if key in filters and row[key] != filters[key]:
            return False
    if filters.get("selected_only") and row["id"] not in selected:
        return False
    if "name_contains" in filters and filters["name_contains"].casefold() not in row["name"].casefold():
        return False
    for condition in filters.get("conditions", ()):
        left, right = row[condition["metric"]], condition["value"]
        passed = {"lt": left < right, "lte": left <= right, "eq": left == right,
                  "gte": left >= right, "gt": left > right}[condition["operator"]]
        if not passed:
            return False
    return True


def _new_name(old: str, arguments: dict) -> str:
    text = arguments["text"]
    mode = arguments["mode"]
    value = text if mode == "replace" else text + old if mode == "prefix" else old + text
    if not value.strip() or len(value) > 160:
        raise ElementCommandError("invalid_name", "Each resulting element name must contain 1–160 characters.")
    return value


def _grid_cells(element, arguments):
    rows, columns = arguments["rows"], arguments["columns"]
    if rows > element.height or columns > element.width:
        raise ElementCommandError("grid_too_dense", "Each grid cell must be at least one source pixel wide and high.")
    xs = [element.x1 + element.width * i // columns for i in range(columns + 1)]
    ys = [element.y1 + element.height * i // rows for i in range(rows + 1)]
    return [{"x1": xs[column], "y1": ys[row], "x2": xs[column + 1], "y2": ys[row + 1]}
            for row in range(rows) for column in range(columns)]
