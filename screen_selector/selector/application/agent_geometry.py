"""Reviewed geometry commands using the Selector frame transaction owner."""

from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, replace
import math
import uuid
from typing import Any, Mapping

from jsonschema import Draft202012Validator, ValidationError

from visual_authoring import GeometryBounds
from screen_selector.cv.deferred_binding import element_binding
from screen_selector.selector.application.authoring.availability import canvas_source_affinity
from screen_selector.selector.application.authoring.geometry_transaction import FrameGeometryTransaction
from screen_selector.selector.application.canvas_object_inventory import resolve_references
from screen_selector.selector.application.element_commands import ElementCommandError
from screen_selector.selector.domain.geometry import GeometryKind, GeometryV1
from screen_selector.selector.domain.models import ElementType
from screen_selector.selector.domain.selection_subject import SelectionSubject
from screph_process.messages import QT_TRANSLATE_NOOP


REF_SCHEMA = {"type": "object", "additionalProperties": False,
              "properties": {"object_kind": {"enum": ["element", "feature"]},
                             "id": {"type": "string", "minLength": 1}},
              "required": ["object_kind", "id"]}
REFS_SCHEMA = {"type": "array", "minItems": 1, "maxItems": 100,
               "uniqueItems": True, "items": REF_SCHEMA}
ELEMENT_REFS_SCHEMA = {**REFS_SCHEMA, "items": {
    **REF_SCHEMA, "properties": {**REF_SCHEMA["properties"], "object_kind": {"const": "element"}},
}}
REVISION_SCHEMA = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
NUMBER_SCHEMA = {"type": "integer"}
BBOX_SCHEMA = {"type": "object", "additionalProperties": False,
               "properties": {key: NUMBER_SCHEMA for key in ("x", "y", "w", "h")},
               "required": ["x", "y", "w", "h"]}
GEOMETRY_SCHEMAS = {
    "move": {"targets": REFS_SCHEMA, "dx": NUMBER_SCHEMA, "dy": NUMBER_SCHEMA,
             "include_contents": {"type": "boolean"}},
    "set_bbox": {"target": REF_SCHEMA, "bbox": BBOX_SCHEMA},
    "set_shape": {"targets": ELEMENT_REFS_SCHEMA, "shape": {"enum": ["rect", "ellipse"]}},
    "align": {"targets": REFS_SCHEMA, "anchor": REF_SCHEMA,
              "edge": {"enum": ["left", "right", "top", "bottom", "center_x", "center_y"]}},
    "distribute": {"targets": REFS_SCHEMA, "axis": {"enum": ["x", "y"]}},
}
for _operation, _fields in GEOMETRY_SCHEMAS.items():
    GEOMETRY_SCHEMAS[_operation] = {
        "type": "object", "additionalProperties": False,
        "properties": {"expected_revision": REVISION_SCHEMA, **_fields},
        "required": ["expected_revision", *_fields] if _operation != "move"
                    else ["expected_revision", "targets", "dx", "dy"],
    }


@dataclass(frozen=True)
class GeometryChange:
    key: str
    name: str
    before: GeometryV1
    after: GeometryV1


@dataclass(frozen=True)
class GeometryReview:
    """Local source-space outlines for a prepared transaction. Never part of the tool payload."""

    frame_ref: str
    source_size: tuple[int, int]
    changes: tuple[GeometryChange, ...]


@dataclass(frozen=True)
class _Plan:
    operation: str
    arguments: dict[str, Any]
    revision: object
    identities: tuple[tuple[str, str, object], ...]
    geometries: dict[tuple[str, str], object]
    preview: dict[str, Any]
    review: GeometryReview


class _VerifiedDocument:
    def __init__(self, document, expected):
        self.document = document
        self.expected = expected

    def __getattr__(self, name):
        return getattr(self.document, name)

    def mutate_geometry(self, operation, *, element_ids, feature_ids, label):
        def verified():
            result = operation()
            for (kind, identity), geometry in self.expected.items():
                item = (self.elements if kind == "element" else self.features)[identity]
                actual = item.geometry_v1 if kind == "element" else item.geometry.geometry_v1
                if (not _same_shape(actual, geometry) or actual.coordinate_space != geometry.coordinate_space
                        or actual.source_revision != geometry.source_revision):
                    raise ElementCommandError("postcondition_failed", "Selector returned different geometry.")
            return result
        return self.document.mutate_geometry(verified, element_ids=element_ids,
                                             feature_ids=feature_ids, label=label)


class AgentGeometryService:
    """Prepare pure geometry plans; commit each through one owner transaction."""

    CACHE_LIMIT = 32

    def __init__(self, canvas, element_commands):
        self.canvas = canvas
        self.element_commands = element_commands
        self._prepared: OrderedDict[str, _Plan] = OrderedDict()
        self._applying = False

    def prepare(self, operation: str, arguments: Mapping[str, Any]):
        arguments = self._validate(operation, arguments)
        revision = self._revision(arguments["expected_revision"])
        refs = self._refs(operation, arguments)
        refs = self._expand_contents(refs, operation, arguments)
        before = self._geometries(refs)
        try:
            after = self._plan(operation, arguments, before)
        except ElementCommandError:
            raise
        except (TypeError, ValueError, OverflowError) as exc:
            raise ElementCommandError("invalid_geometry", "The requested geometry is invalid.") from exc
        if all(_same_shape(after[key], before[key]) for key in before):
            raise ElementCommandError("no_change", "The requested geometry is unchanged.")
        for (kind, _), geometry in after.items():
            self._validate_geometry(geometry)
            if kind == "element" and any(not value.is_integer() for value in geometry.bounds.as_tuple()):
                raise ElementCommandError("invalid_geometry", "Element bounds must use whole source pixels.")
        identities = tuple((kind, identity, self._item(kind, identity)) for kind, identity in refs)
        preview = {"operation": operation, "units": "source_image_pixels",
                   "changes": [{"object_kind": kind, "id": identity,
                                "before": before[(kind, identity)].bounds.to_bbox_payload(),
                                "after": after[(kind, identity)].bounds.to_bbox_payload()}
                               for kind, identity in refs if not _same_shape(after[(kind, identity)], before[(kind, identity)])],
                   "count": sum(not _same_shape(after[key], before[key]) for key in before),
                   "undo_available": True, "requires_confirmation": True,
                   "derived_results_policy": "mark_stale"}
        if operation == "set_shape":
            for change in preview["changes"]:
                key = ("element", change["id"])
                change.update(before_shape=before[key].kind.value, after_shape=after[key].kind.value)
        token = uuid.uuid4().hex
        source = self.canvas.image_source
        review = GeometryReview(source.frame_ref, (source.width, source.height), tuple(
            GeometryChange(f"{kind}:{identity}", str(item.name or identity),
                           before[kind, identity], after[kind, identity])
            for kind, identity, item in identities
            if not _same_shape(after[kind, identity], before[kind, identity])))
        self._prepared[token] = _Plan(operation, arguments, revision, identities, after, preview, review)
        while len(self._prepared) > self.CACHE_LIMIT:
            self._prepared.popitem(last=False)
        return token, deepcopy(preview)

    def review(self, token: str, operation: str) -> GeometryReview | None:
        """Return the exact plan still awaiting a decision, without preparing or consuming it."""
        plan = self._prepared.get(token)
        return plan.review if plan is not None and plan.operation == operation else None

    def apply(self, token: str, operation: str, arguments: Mapping[str, Any]):
        if self._applying:
            raise ElementCommandError("busy", "A geometry command is already applying.")
        plan = self._prepared.pop(token, None)
        if plan is None:
            raise ElementCommandError("preview_expired", "Create a new geometry preview.")
        if plan.operation != operation or plan.arguments != self._validate(operation, arguments):
            raise ElementCommandError("preview_mismatch", "The action differs from its preview.")
        self._revision(plan.arguments["expected_revision"], plan.revision)
        if any(self._item(kind, identity) is not item for kind, identity, item in plan.identities):
            raise ElementCommandError("stale_query", "An object was replaced after preview.")
        refs = tuple((kind, identity) for kind, identity, _ in plan.identities)
        before = self._geometries(refs)
        if self._plan(operation, plan.arguments, before) != plan.geometries:
            raise ElementCommandError("stale_query", "The geometry plan changed after preview.")
        self._applying = True
        session = None
        try:
            if not self.canvas.finalize_pending_geometry_edit(trigger="agent_geometry"):
                raise ElementCommandError("owner_rejected", "A pending geometry edit was rejected.")
            document = _VerifiedDocument(self.canvas.frame_document, plan.geometries)
            session = FrameGeometryTransaction(
                document, (0, 0),
                tuple(identity for kind, identity in refs if kind == "element"),
                tuple(identity for kind, identity in refs if kind == "feature"),
            )
            if not session.current() or not session.allowed():
                raise ElementCommandError("owner_rejected", "Selector no longer allows the geometry edit.")
            session.apply_geometries(plan.geometries)
            if not session.finish(label=QT_TRANSLATE_NOOP(
                "HistoryEntry",
                "Изменить геометрию объектов",
            ), reason="agent_geometry",
                                  approved_geometries=plan.geometries):
                raise ElementCommandError("owner_rejected", "Selector rejected the geometry edit.")
            return {"operation": operation, "changes": deepcopy(plan.preview["changes"]),
                    "count": plan.preview["count"], "undo_available": True}
        except Exception:
            if session is not None:
                session.cancel()
            raise
        finally:
            self._applying = False
            self.canvas.update_view()

    def discard(self, token: str):
        self._prepared.pop(token, None)

    def _revision(self, expected: str, captured=None):
        revision = self.element_commands.capture_turn_revision()
        if revision.digest != expected or (captured is not None and not captured.matches(revision)):
            raise ElementCommandError("stale_query", "Canvas changed. Inspect objects again.")
        return revision

    def _validate(self, operation, arguments):
        schema = GEOMETRY_SCHEMAS.get(operation)
        if schema is None:
            raise ElementCommandError("unsupported_operation", "Unsupported geometry operation.")
        try:
            Draft202012Validator(schema).validate(arguments)
            import json
            json.dumps(arguments, allow_nan=False)
        except (ValidationError, TypeError, ValueError) as exc:
            raise ElementCommandError("invalid_arguments", "Geometry arguments must be finite and match the schema.") from exc
        arguments = deepcopy(dict(arguments))
        for name in ("target", "anchor"):
            if name in arguments:
                arguments[name], = resolve_references(self.canvas, [arguments[name]])
        if "targets" in arguments:
            arguments["targets"] = resolve_references(self.canvas, arguments["targets"])
        return arguments

    def _refs(self, operation, arguments):
        values = [arguments["target"]] if operation == "set_bbox" else arguments["targets"]
        refs = tuple((value["object_kind"], value["id"]) for value in values)
        if len(refs) != len(set(refs)):
            raise ElementCommandError("invalid_arguments", "Targets must be unique.")
        if operation == "align" and tuple((arguments["anchor"]["object_kind"], arguments["anchor"]["id"])) not in refs:
            raise ElementCommandError("invalid_arguments", "Anchor must be one of the targets.")
        if operation == "align" and len(refs) < 2 or operation == "distribute" and len(refs) < 3:
            raise ElementCommandError("invalid_arguments", "More targets are required.")
        return refs

    def _expand_contents(self, refs, operation, arguments):
        if operation != "move" or not arguments.get("include_contents", False):
            return refs
        elements = {identity for kind, identity in refs if kind == "element"}
        service = self.canvas.selection_area_service
        for identity in tuple(elements):
            item = self.canvas.elements_cache.get(identity)
            if item is None:
                continue
            if item.element_type == ElementType.SELECTION_AREA:
                elements.update(service._descendant_element_ids(identity))
        features = {identity for kind, identity in refs if kind == "feature"}
        features.update(str(item.id) for item in self.canvas.features_cache.values()
                        if str(item.owner_element_id) in elements)
        expanded = tuple([*( ("element", i) for i in sorted(elements)),
                          *( ("feature", i) for i in sorted(features))])
        if len(expanded) > 100:
            raise ElementCommandError("too_many_targets", "A command may edit at most 100 objects, including contents.")
        return expanded

    def _item(self, kind, identity):
        return (self.canvas.elements_cache if kind == "element" else self.canvas.features_cache).get(identity)

    def _geometries(self, refs):
        subjects = tuple(SelectionSubject.element(i) if kind == "element" else SelectionSubject.feature(i)
                         for kind, i in refs)
        if self.canvas.frame_document.availability(subjects) is not None:
            raise ElementCommandError("owner_rejected", "An object is missing, locked, or belongs to another source.")
        if self.canvas._project_mutation_gateway() is None:
            raise ElementCommandError("history_unavailable", "Project history is unavailable.")
        result = {}
        for kind, identity in refs:
            item = self._item(kind, identity)
            geometry = item.geometry_v1 if kind == "element" else item.geometry.geometry_v1
            if canvas_source_affinity(self.canvas, item) != "current":
                raise ElementCommandError("geometry_source_stale", "Geometry belongs to another source image.")
            self._validate_geometry(geometry)
            result[(kind, identity)] = geometry
        return result

    def _validate_geometry(self, geometry):
        source = self.canvas.image_source
        if source is None or source.width < 1 or source.height < 1:
            raise ElementCommandError("source_unavailable", "The source image is unavailable.")
        bounds = geometry.bounds
        values = bounds.as_tuple()
        if (not all(math.isfinite(value) for value in values) or bounds.width < 1 or bounds.height < 1
                or bounds.left < 0 or bounds.top < 0 or bounds.right > source.width or bounds.bottom > source.height
                or geometry.source_size not in (None, (source.width, source.height))):
            raise ElementCommandError("invalid_geometry", "Geometry must fit the current source image and be at least one pixel in each dimension.")

    def _plan(self, operation, arguments, before):
        result = dict(before)
        if operation == "move":
            return {key: _translated(geometry, arguments["dx"], arguments["dy"])
                    for key, geometry in before.items()}
        if operation == "set_bbox":
            key = (arguments["target"]["object_kind"], arguments["target"]["id"])
            bbox = arguments["bbox"]
            bounds = GeometryBounds.from_xywh(bbox["x"], bbox["y"], bbox["w"], bbox["h"])
            result[key] = before[key] if before[key].bounds == bounds else before[key].transformed_to_bounds(bounds)
            return result
        if operation == "set_shape":
            shape = GeometryKind(arguments["shape"])
            for key, geometry in before.items():
                if geometry.kind not in (GeometryKind.RECT, GeometryKind.ELLIPSE):
                    raise ElementCommandError("unsupported_shape", "Only rectangles and ellipses can change shape.")
                if geometry.kind != shape:
                    _check_shape_binding(self._item(*key))
                    result[key] = replace(geometry, kind=shape)
            return result
        if operation == "align":
            anchor_key = (arguments["anchor"]["object_kind"], arguments["anchor"]["id"])
            anchor = before[anchor_key].bounds
            for key, geometry in before.items():
                if key == anchor_key:
                    continue
                b = geometry.bounds
                edge = arguments["edge"]
                dx = (anchor.left - b.left if edge == "left" else
                      anchor.right - b.right if edge == "right" else
                      anchor.center[0] - b.center[0] if edge == "center_x" else 0)
                dy = (anchor.top - b.top if edge == "top" else
                      anchor.bottom - b.bottom if edge == "bottom" else
                      anchor.center[1] - b.center[1] if edge == "center_y" else 0)
                result[key] = _translated(geometry, dx, dy)
            return result
        axis = arguments["axis"]
        horizontal = axis == "x"
        ordered = sorted(before, key=lambda key: (before[key].bounds.left if horizontal else before[key].bounds.top, key))
        first, last = before[ordered[0]].bounds, before[ordered[-1]].bounds
        start = first.left if horizontal else first.top
        end = last.right if horizontal else last.bottom
        sizes = [before[key].bounds.width if horizontal else before[key].bounds.height for key in ordered]
        gap = (end - start - sum(sizes)) / (len(ordered) - 1)
        if gap < 0:
            raise ElementCommandError("invalid_geometry", "Objects overlap too much to distribute with nonnegative gaps.")
        for key, size in zip(ordered, sizes):
            b = before[key].bounds
            result[key] = _translated(before[key], start - b.left if horizontal else 0,
                                      0 if horizontal else start - b.top)
            start += size + gap
        return result


def _check_shape_binding(element):
    """Allow only full-image circular probes with shape-independent preprocessing."""
    binding = element_binding(element)
    if binding is None:
        return
    if (binding["cv_mode"] == "gui_automation" and binding["full_image"]
            and not any(binding[key] for key in ("graph", "presentation_id", "presentation_recipe_hash"))):
        if (binding["mode"] == "GUI-Circular-Progress" and binding["ui_mode"] == "single_method"
                and not binding["pipeline"]):
            return
        if binding["mode"] == "Pipeline" and binding["ui_mode"] == "pipeline_linear":
            steps = binding["pipeline"].get("steps", [])
            if steps and all(isinstance(step, dict) and step.get("enabled") is True for step in steps):
                types = [step.get("type") for step in steps]
                if types[-1] == "gui_circular_progress" and all(
                        kind in ("image_lighting", "preprocess_gaussian_blur") for kind in types[:-1]):
                    return
    raise ElementCommandError("shape_binding_conflict", "The saved CV operation may depend on the frame shape.")


def _translated(geometry, dx, dy):
    return geometry if dx == 0 and dy == 0 else geometry.translated(dx, dy)


def _same_shape(left, right):
    return (left.kind == right.kind and left.bounds == right.bounds
            and left.points == right.points and left.closed == right.closed)
