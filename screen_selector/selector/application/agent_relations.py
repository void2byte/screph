"""Reviewed, one-use Canvas relation commands for application front doors."""

from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Mapping
import uuid

from jsonschema import Draft202012Validator

from screen_selector.selector.domain.models import Edge, EdgeEndpoint, EdgeType
from screen_selector.selector.domain.relation_types import RELATION_TYPE_SPECS
from screen_selector.selector.domain.selection_area import is_structural_selection_area
from screen_selector.selector.domain.selection_subject import SelectionSubject, SelectionSubjectKind
from screen_selector.selector.application.authoring.availability import FrameEditBlock

from .canvas_object_inventory import resolve_object
from .element_commands import ElementCommandError, ElementCommandService
from screph_process.messages import translate


_ID = {"type": "string", "minLength": 1, "maxLength": 160}
_REVISION = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
_ENDPOINT = {"type": "object", "additionalProperties": False,
             "properties": {"kind": {"enum": ["element", "feature"]}, "id": _ID},
             "required": ["kind", "id"]}
RELATION_SCHEMAS = {
    "create_relation": {"type": "object", "additionalProperties": False,
        "properties": {"expected_revision": _REVISION, "source": _ENDPOINT,
                       "target": _ENDPOINT, "relation_type": {"enum": ["association", "hierarchy"]}},
        "required": ["expected_revision", "source", "target", "relation_type"]},
    "remove_relation": {"type": "object", "additionalProperties": False,
        "properties": {"expected_revision": _REVISION, "edge_id": _ID},
        "required": ["expected_revision", "edge_id"]},
    "assign_feature_owner": {"type": "object", "additionalProperties": False,
        "properties": {"expected_revision": _REVISION, "feature_id": _ID, "area_id": _ID},
        "required": ["expected_revision", "feature_id", "area_id"]},
}


@dataclass(frozen=True)
class _Prepared:
    operation: str
    arguments: dict[str, Any]
    edge_id: str = ""
    detached_edge_ids: tuple[str, ...] = ()


class CanvasRelationCommandService:
    """Use Selector owners for validation, mutation, history and redraw."""

    CACHE_LIMIT = 32

    def __init__(self, canvas: object, *, element_commands: ElementCommandService) -> None:
        self.canvas = canvas
        self.element_commands = element_commands
        self._prepared: OrderedDict[str, _Prepared] = OrderedDict()
        self._applying = False

    def describe(self) -> dict[str, Any]:
        self.element_commands.capture_turn_revision()
        return {"relation_types": [
            {"type": spec.edge_type.value,
             "endpoint_pairs": [{"source": source.value, "target": target.value}
                                for source, target in sorted(spec.endpoint_pairs,
                                                             key=lambda pair: (pair[0].value, pair[1].value))],
             "reparents_child": spec.edge_type is EdgeType.HIERARCHY}
            for spec in RELATION_TYPE_SPECS if spec.manual_tool],
            "cross_frame": "Element-to-element associations address the whole project.",
            "feature_owner": "A feature can be assigned to a structural Selection Area.",
            "revision_source": "canvas.inspect_objects"}

    def prepare(self, operation: str, arguments: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
        clean = self._validate(operation, arguments)
        self._require_revision(clean["expected_revision"])
        if self.canvas._project_mutation_gateway() is None:
            raise ElementCommandError("history_unavailable", "Canvas project history is unavailable.")
        effects, edge_id, details = self._preflight(operation, clean)
        token = uuid.uuid4().hex
        self._prepared[token] = _Prepared(operation, deepcopy(clean), edge_id,
                                          tuple(details.get("detached_edge_ids") or ()))
        self._prepared.move_to_end(token)
        while len(self._prepared) > self.CACHE_LIMIT:
            self._prepared.popitem(last=False)
        return token, {"operation": operation, "arguments": deepcopy(clean),
                       "effects": effects, "new_edge_id": edge_id or None,
                       **details,
                       "requires_confirmation": True, "undo_available": True}

    def apply(self, token: str, operation: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        if self._applying:
            raise ElementCommandError("busy", "Another relation command is applying.")
        plan = self._prepared.pop(token, None)
        if plan is None:
            raise ElementCommandError("preview_expired", "Prepare the relation action again.")
        clean = self._validate(operation, arguments)
        if plan.operation != operation or plan.arguments != clean:
            raise ElementCommandError("preview_mismatch", "Relation action differs from its reviewed preview.")
        self._require_revision(clean["expected_revision"])
        self._preflight(operation, clean, edge_id=plan.edge_id)
        gateway = self.canvas._project_mutation_gateway()
        if gateway is None:
            raise ElementCommandError("history_unavailable", "Canvas project history is unavailable.")
        self._applying = True
        try:
            result = gateway.run(lambda: self._mutate(operation, clean, plan.edge_id,
                                                      plan.detached_edge_ids),
                                 label={"create_relation": translate(
                                     "SelectorMessages",
                                     "Создать связь Canvas",
                                 ),
                                        "remove_relation": translate(
                                            "SelectorMessages",
                                            "Удалить связь Canvas",
                                        ),
                                        "assign_feature_owner": translate(
                                            "SelectorMessages",
                                            "Назначить владельца признака",
                                        )}[operation])
            return result
        finally:
            self._applying = False

    def discard(self, token: str) -> None:
        self._prepared.pop(token, None)

    def _validate(self, operation: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        schema = RELATION_SCHEMAS.get(operation)
        if schema is None:
            raise ElementCommandError("unsupported_operation", "Unsupported Canvas relation action.")
        clean = deepcopy(dict(arguments))
        errors = tuple(Draft202012Validator(schema).iter_errors(clean))
        if errors:
            raise ElementCommandError("invalid_arguments", errors[0].message)
        for name in ("source", "target"):
            if name in clean:
                clean[name]["id"] = resolve_object(self.canvas, clean[name]["kind"], clean[name]["id"])
        for name, kind in (("edge_id", "edge"), ("feature_id", "feature"), ("area_id", "element")):
            if name in clean:
                clean[name] = resolve_object(self.canvas, kind, clean[name])
        return clean

    def _require_revision(self, expected: str) -> None:
        if self.element_commands.capture_turn_revision().digest != expected:
            raise ElementCommandError("stale_query", "Canvas changed since object inspection.")

    def _require_frame_subjects(self, *endpoints: EdgeEndpoint, source_bound: bool = True) -> None:
        subjects = tuple(SelectionSubject(SelectionSubjectKind(endpoint.kind.value), endpoint.id)
                         for endpoint in endpoints)
        block = self.canvas.frame_document.availability(subjects, geometry=False, source_bound=source_bound)
        if block is FrameEditBlock.SOURCE:
            raise ElementCommandError("geometry_source_stale", "An endpoint belongs to another source frame.")
        if block is FrameEditBlock.LOCKED:
            raise ElementCommandError("objects_locked", "An endpoint or its Canvas layer is locked.")
        if block is FrameEditBlock.MISSING:
            raise ElementCommandError("missing_subject", "A Canvas endpoint is missing.")
        if block is not None:
            raise ElementCommandError("owner_rejected", f"Canvas frame endpoint unavailable: {block.value}.")

    def _preflight(self, operation: str, arguments: dict[str, Any], *, edge_id: str = "") -> tuple[list[str], str, dict[str, Any]]:
        if operation == "create_relation":
            relation = self.canvas._relation_service()
            if relation is None:
                raise ElementCommandError("owner_rejected", "Relation service is unavailable.")
            source = EdgeEndpoint(**arguments["source"])
            target = EdgeEndpoint(**arguments["target"])
            kind = EdgeType(arguments["relation_type"])
            project_link = kind is EdgeType.ASSOCIATION and source.kind.value == target.kind.value == "element"
            self._require_frame_subjects(source, target, source_bound=not project_link)
            planned_id = edge_id or uuid.uuid4().hex
            result = relation.preflight_create_edge(source, target, edge_type=kind,
                                                    edge_id=planned_id,
                                                    expected_revision=relation.revision)
            if not result.ok:
                raise ElementCommandError(result.code, f"Relation preflight rejected: {result.code}.")
            effects = [translate(
                "SelectorMessages",
                "Создать связь {value}: {value2}:{id} → {value3}:{id2}.",
            ).format(
                value=kind.value,
                value2=source.kind.value,
                id=source.id,
                value3=target.kind.value,
                id2=target.id,
            )]
            if result.detach_edge_ids:
                effects.append(translate("SelectorMessages", "Отвязать прежние связи иерархии: ") + ", ".join(result.detach_edge_ids))
            return effects, planned_id, {"detached_edge_ids": list(result.detach_edge_ids),
                                         "source": deepcopy(arguments["source"]),
                                         "target": deepcopy(arguments["target"]),
                                         "relation_type": kind.value}
        if operation == "remove_relation":
            edge = self.canvas.edges_map[arguments["edge_id"]]
            if edge.edge_type not in (EdgeType.ASSOCIATION, EdgeType.HIERARCHY):
                raise ElementCommandError("unsupported_object", "This Canvas relation is not editable.")
            relation = self.canvas._relation_service()
            if relation is None or not relation._feature_relation_mutation_allowed(edge, "remove_edge"):
                raise ElementCommandError("owner_rejected", "Relation removal is disabled in this mode.")
            refs = [("edge", edge.id)]
            if edge.edge_type is EdgeType.HIERARCHY:
                refs.extend((edge.source.ref, edge.target.ref))
            if not self.canvas.require_objects_unlocked(refs, operation="agent_remove_relation"):
                raise ElementCommandError("objects_locked", "Relation or endpoint is locked.")
            return [translate(
                "SelectorMessages",
                "Удалить связь {value} ({id}).",
            ).format(value=edge.edge_type.value, id=edge.id)], "", {
                "before_relation": {"id": edge.id, "type": edge.edge_type.value,
                    "source": {"kind": edge.source.kind.value, "id": edge.source.id},
                    "target": {"kind": edge.target.kind.value, "id": edge.target.id}},
                "after_relation": None,
            }
        feature = self.canvas.features_cache[arguments["feature_id"]]
        area_id = arguments["area_id"]
        area_service = getattr(self.canvas, "selection_area_service", None)
        if area_service is None or not is_structural_selection_area(self.canvas.elements_cache[area_id]):
            raise ElementCommandError("unsupported_object", "The owner must be a structural Selection Area.")
        if not area_service._feature_manual_owner_enabled("agent_assign_feature_owner"):
            raise ElementCommandError("owner_rejected", "Feature owner assignment is disabled in this mode.")
        old_owner = str(getattr(feature, "owner_element_id", "") or "")
        frame_endpoints = [EdgeEndpoint.feature(feature.id), EdgeEndpoint.element(area_id)]
        if old_owner:
            frame_endpoints.append(EdgeEndpoint.element(old_owner))
        self._require_frame_subjects(*frame_endpoints)
        refs = [("feature", feature.id), ("element", area_id)]
        if old_owner:
            refs.append(("element", old_owner))
        if not self.canvas.require_objects_unlocked(refs, operation="agent_assign_feature_owner"):
            raise ElementCommandError("objects_locked", "Feature or owner is locked.")
        if old_owner == area_id:
            raise ElementCommandError("already_exists", "Feature already belongs to that area.")
        return [translate(
            "SelectorMessages",
            "Назначить признаку {id} владельца {area_id}.",
        ).format(id=feature.id, area_id=area_id),
                translate(
                    "SelectorMessages",
                    "Отвязать прежнего владельца {old_owner}.",
                ).format(old_owner=old_owner) if old_owner else translate(
                    "SelectorMessages",
                    "Прежнего владельца нет.",
                )], "", {
                    "before_owner_id": old_owner or None, "after_owner_id": area_id,
                    "feature_id": feature.id,
                }

    def _mutate(self, operation: str, arguments: dict[str, Any], edge_id: str,
                detached_edge_ids: tuple[str, ...]) -> dict[str, Any]:
        if operation == "create_relation":
            source = arguments["source"]
            target = arguments["target"]
            created = self.canvas._create_subject_relation_without_history(
                SelectionSubject(SelectionSubjectKind(source["kind"]), source["id"]),
                SelectionSubject(SelectionSubjectKind(target["kind"]), target["id"]),
                edge_type=EdgeType(arguments["relation_type"]), edge_id=edge_id,
            )
            expected_source = EdgeEndpoint(**source)
            expected_target = EdgeEndpoint(**target)
            expected_type = EdgeType(arguments["relation_type"])
            if (not isinstance(created, Edge) or created.id != edge_id
                    or self.canvas.edges_map.get(edge_id) is not created
                    or created.source != expected_source or created.target != expected_target
                    or created.edge_type is not expected_type):
                raise ElementCommandError("owner_rejected", "Selector did not create the reviewed relation.")
            if expected_type is EdgeType.HIERARCHY:
                parent = self.canvas.elements_cache.get(source["id"])
                child = self.canvas.elements_cache.get(target["id"])
                if (child is None or parent is None
                        or str(child.parent_id or "") != parent.id
                        or child.id not in parent.children_ids
                        or any(identity in self.canvas.edges_map for identity in detached_edge_ids)):
                    raise ElementCommandError("owner_rejected", "Selector did not apply the reviewed hierarchy change.")
            return {"operation": operation, "edge_id": created.id, "undo_available": True}
        if operation == "remove_relation":
            removed = self.canvas._relation_service().remove_edge(arguments["edge_id"])
            if not isinstance(removed, Edge) or arguments["edge_id"] in self.canvas.edges_map:
                raise ElementCommandError("owner_rejected", "Selector did not remove the reviewed relation.")
            if removed.edge_type is EdgeType.HIERARCHY:
                parent = self.canvas.elements_cache.get(removed.source.id)
                child = self.canvas.elements_cache.get(removed.target.id)
                if (parent is None or child is None
                        or str(child.parent_id or "") == parent.id
                        or child.id in parent.children_ids):
                    raise ElementCommandError("owner_rejected", "Selector did not detach the hierarchy child.")
            self.canvas.edge_controller._notify_edges_changed()
            if removed.edge_type is EdgeType.HIERARCHY:
                self.canvas.elements_changed_signal.emit()
            return {"operation": operation, "edge_id": removed.id, "undo_available": True}
        feature_id = arguments["feature_id"]
        area_id = arguments["area_id"]
        attached = self.canvas.selection_area_service.attach_to_area(
            area_id=area_id, subject_id=feature_id, subject_kind="feature",
            reason="agent_reviewed", dataset_model=False,
        )
        feature = self.canvas.features_cache.get(feature_id)
        if not attached or str(getattr(feature, "owner_element_id", "") or "") != area_id:
            raise ElementCommandError("owner_rejected", "Selector did not assign the reviewed feature owner.")
        self.canvas.feature_controller.context._notify_changed()
        self.canvas.update_view()
        return {"operation": operation, "feature_id": feature_id,
                "owner_element_id": area_id, "undo_available": True}
